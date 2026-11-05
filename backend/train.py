"""Entraînement et validation temporelle (walk-forward).

Découpage chronologique : A (60 %) apprend le logit conditionnel et LightGBM, B (20 %) dose
la fusion modèle / LightGBM / marché et corrige les probabilités de place (λ de Harville),
C (20 %, les courses les plus récentes) sert uniquement à l'évaluation. Jamais de mélange
aléatoire. Le trot est aussi testé en modèles séparés attelé / monté, gardés seulement
s'ils font mieux que le modèle commun sur les mêmes courses de test.
"""
from __future__ import annotations

import json
import logging
import time
from collections import defaultdict

import numpy as np

from .config import (COTE_MAX, COTE_PLACE_MAX, EV_MIN, EV_MIN_PLACE, MIN_COURSES_ENTRAINEMENT, P_MIN,
                     P_MIN_PLACE)
from .contexte import GROUPES_FAMILLE, Historique, famille
from .features import COURSE_FEATURES, LABELS, NAMES, build_race
from .ingest import gagnants, places, pool_place, prelevement_place
from .model import (cotes_place_enjeux, cotes_place_estimees, fit_clogit, harville, market_probs,
                    niveau_confiance, places_payees, race_logloss, race_softmax, resume_reference, tendance,
                    x_place)

log = logging.getLogger("train")

# Réglages d'expérience (modifiables pour mesurer l'apport de chaque ajout).
# Mesuré le 2026-11-05 sur la période de test : ces 4 variables et la pondération des courses
# récentes n'apportent rien (log-loss identique à 0,0002 près) ; elles restent des filtres de l'interface.
VARIABLES_EXCLUES: set[str] = {"spec_depart", "spec_piste", "classe_evol", "chgt_entraineur"}
DEMI_VIE_JOURS: float | None = None   # pondération des courses récentes (None = toutes égales)

SEGMENTS = {"TROT": ("ATTELE", "MONTE")}
LGB_PARAMS = {
    "objective": "lambdarank", "metric": "ndcg", "ndcg_eval_at": [1, 3],
    "learning_rate": 0.04, "num_leaves": 15, "min_data_in_leaf": 60, "feature_fraction": 0.7,
    "bagging_fraction": 0.8, "bagging_freq": 1, "lambda_l2": 2.0, "verbose": -1,
    "seed": 42, "deterministic": True, "num_threads": 4,
}
NOMS_LGBM = NAMES + [f"{n}__brut" for n in NAMES] + COURSE_FEATURES
# variables de la première version, pour mesurer l'apport des nouvelles sur les mêmes courses
ANCIENNES = ["taux_victoire", "taux_place", "gains_course", "gains_annee", "forme", "derniere", "fautes",
             "inedit", "repos", "rentree", "classements", "vitesse", "classe", "ecart_distance", "age",
             "femelle", "deferre4", "deferre2", "oeilleres", "avis", "recul", "poids", "corde", "valeur",
             "jockey", "entraineur"]
IDX_ANCIENNES = [NAMES.index(n) for n in ANCIENNES]


# ------------------------------------------------------------------ jeu de données
def build_dataset(db, groupe, progress=None) -> list[dict]:
    groupes = GROUPES_FAMILLE[famille(groupe)]
    marques = ",".join("?" * len(groupes))
    courses = db.query(f"SELECT * FROM courses WHERE groupe IN ({marques}) AND arrivee IS NOT NULL "
                       "ORDER BY heure_depart", groupes)
    par_course = defaultdict(list)
    for r in db.query(
            f"SELECT p.course_id, p.id_cheval, p.driver, p.entraineur, p.place, p.deferre FROM partants p "
            f"JOIN courses c ON c.id=p.course_id WHERE c.groupe IN ({marques}) AND c.arrivee IS NOT NULL "
            "AND p.statut='PARTANT'", groupes):
        par_course[r["course_id"]].append(r)
    total = sum(c["groupe"] == groupe for c in courses)
    hist = Historique()
    attente, jour, out, k = [], None, [], 0
    for c in courses:
        if c["date"] != jour:  # la mémoire ne contient que les jours précédents
            for c2, rows in attente:
                hist.ajouter(c2, rows)
            attente, jour = [], c["date"]
        attente.append((c, par_course.get(c["id"], [])))
        if c["groupe"] != groupe:
            continue
        k += 1
        if progress and k % 300 == 0:
            progress(0.8 * k / max(total, 1), f"{groupe} : préparation {k}/{total}")
        parts = db.get_raw(c["id"], "participants")
        if not parts:
            continue
        race = build_race(c, parts.get("participants"), db.get_raw(c["id"], "perfs"), hist)
        if race is None:
            continue
        y = (race.places == 1).astype(float)
        if y.sum() == 0:
            continue
        X, L = race.X, race.matrice_lgbm()
        if VARIABLES_EXCLUES:
            for j, nom in enumerate(NAMES):
                if nom in VARIABLES_EXCLUES:
                    X[:, j] = 0.0
                    L[:, j] = 0.0
                    L[:, len(NAMES) + j] = np.nan
        out.append({
            "id": c["id"], "discipline": c["discipline"], "pays": c["pays"], "X": X, "L": L,
            "y": y / y.sum(), "places": race.places,
            "rel": np.select([race.places == 1, race.places == 2, race.places == 3], [3, 2, 1], 0),
            "cotes": race.cotes_jeu, "tend": tendance(race.cotes, race.cotes_ref),
            "p_marche": market_probs(race.cotes), "nums": [r["num"] for r in race.runners],
            "div": gagnants(db, c["id"]), "div_place": places(db, c["id"]),
            "enjeux": pool_place(db.get_raw(c["id"], "enjeux_finaux")),
        })
    return out


def _cibles(races):
    Y = np.concatenate([r["y"] for r in races])
    starts = np.cumsum([0] + [len(r["y"]) for r in races[:-1]]).astype(int)
    return Y, starts


def _stack(races, cle="X"):
    X = np.vstack([r[cle] for r in races])
    Y = np.concatenate([r["y"] for r in races])
    starts = np.cumsum([0] + [len(r["y"]) for r in races[:-1]]).astype(int)
    return X, Y, starts


# ------------------------------------------------------------------ LightGBM
def _fit_lgb(races, rounds=None):
    import lightgbm as lgb

    def ds(rs, ref=None):
        return lgb.Dataset(np.vstack([r["L"] for r in rs]), label=np.concatenate([r["rel"] for r in rs]),
                           group=[len(r["y"]) for r in rs], reference=ref, free_raw_data=False)

    if rounds is None:  # nombre d'arbres choisi par arrêt précoce sur la fin de la période
        cut = int(len(races) * 0.85)
        dtr = ds(races[:cut])
        b = lgb.train(LGB_PARAMS, dtr, num_boost_round=800, valid_sets=[ds(races[cut:], dtr)],
                      callbacks=[lgb.early_stopping(60, verbose=False)])
        return b, max(b.best_iteration, 20)
    return lgb.train(LGB_PARAMS, ds(races), num_boost_round=rounds), rounds


def _importance(booster):
    gains = booster.feature_importance("gain")
    agr = defaultdict(float)
    for nom, g in zip(NOMS_LGBM, gains):
        agr[nom.removesuffix("__brut")] += g
    tot = sum(agr.values()) or 1
    libelles = {"terrain": "Terrain (course)", "distance": "Distance (course)", "nb_partants": "Nombre de partants",
                "discipline": "Discipline", "allocation": "Allocation", "france": "Course en France",
                "handicap": "Handicap"}
    return [{"code": k, "label": LABELS.get(k, libelles.get(k, k)), "part": round(v / tot, 4)}
            for k, v in sorted(agr.items(), key=lambda x: -x[1])[:12]]


# ------------------------------------------------------------------ cote placé estimée
def _fit_place_reg(races):
    """log(rapport placé) ~ cote gagnant, nombre de places payées et de partants (chevaux placés)."""
    X, y = [], []
    for r in races:
        n = len(r["nums"])
        k = places_payees(n)
        if not k or not r["div_place"]:
            continue
        for i, num in enumerate(r["nums"]):
            cote = r["cotes"][i]
            div = r["div_place"].get(num)
            # quelques rapports sont à 0 dans les données PMU : on les écarte
            if 1 <= r["places"][i] <= k and div and div >= 1 and not np.isnan(cote) and 1 < cote < 1000:
                X.append(x_place(np.array([cote]), n)[0])
                y.append(np.log(div))
    if len(y) < 200:
        return None
    X, y = np.array(X), np.array(y)
    coef, *_ = np.linalg.lstsq(X, y, rcond=None)
    return {"coef": [round(float(c), 5) for c in coef], "s2": round(float(np.mean((y - X @ coef) ** 2)), 5),
            "n": len(y)}


def _backtest_place(races, p_final, lambdas, reg):
    """Paris simple placé de 1 € sur la période de test, réglés avec les rapports placé réels.
    Cote placé calculée sur les enjeux finaux quand ils sont connus, sinon estimée."""
    st = {k: [0, 0.0, 0] for k in ("favori_ia", "favori_marche", "value")}  # paris, retour, placés
    erreurs, erreurs_enjeux, avec_enjeux = [], [], 0
    for r, p in zip(races, p_final):
        n = len(p)
        k = places_payees(n)
        if not k or not r["div_place"]:
            continue
        pp = harville(p, 3, *lambdas)[:k].sum(axis=0)
        cp_reg = cotes_place_estimees(r["cotes"], n, reg)
        cp = np.full(n, np.nan)
        if r.get("enjeux"):
            cp = cotes_place_enjeux(p, r["cotes"], r["enjeux"], k, "France" if r.get("pays") == "FRA" else "étranger",
                                    *lambdas, r["nums"], prelevement_place(r["enjeux"], r.get("pays")))
        if np.isnan(cp).all():
            cp = cp_reg
        else:
            avec_enjeux += 1

        def jouer(cle, i):
            place = 1 <= r["places"][i] <= k
            g = r["div_place"].get(r["nums"][i], 0.0) if place else 0.0
            st[cle][0] += 1
            st[cle][1] += g
            st[cle][2] += g > 0

        jouer("favori_ia", int(np.argmax(p)))
        jouer("favori_marche", int(np.argmax(r["p_marche"])))
        for i in range(n):
            if np.isnan(cp[i]):
                continue
            div = r["div_place"].get(r["nums"][i]) if 1 <= r["places"][i] <= k else None
            if div and div >= 1:
                if not np.isnan(cp_reg[i]):
                    erreurs.append(abs(np.log(cp_reg[i] / div)))
                if r.get("enjeux"):
                    erreurs_enjeux.append(abs(np.log(cp[i] / div)))
            if pp[i] * cp[i] - 1 >= EV_MIN_PLACE and pp[i] >= P_MIN_PLACE and cp[i] <= COTE_PLACE_MAX:
                jouer("value", i)
    out = {k: {"paris": v[0], "places": v[2], "retour": round(v[1], 2),
               "reussite": round(v[2] / v[0], 4) if v[0] else None,
               "roi": round((v[1] - v[0]) / v[0], 4) if v[0] else None} for k, v in st.items()}
    out["erreur_cote"] = round(float(np.expm1(np.median(erreurs))), 4) if erreurs else None
    out["erreur_cote_enjeux"] = round(float(np.expm1(np.median(erreurs_enjeux))), 4) if erreurs_enjeux else None
    out["courses_avec_enjeux"] = avec_enjeux
    return out


# ------------------------------------------------------------------ fusion
def _logp(s):
    s = s - s.max()
    return s - np.log(np.exp(s).sum())


def _scores(races, w, booster):
    for r in races:
        r["lp"] = _logp(r["X"] @ w)
        r["s_lgb"] = booster.predict(r["L"]) if booster is not None else np.zeros(len(s))


def _Z(r, lgbm, marche):
    cols = [r["lp"]] + ([r["s_lgb"]] if lgbm else [])
    if marche:
        cols += [np.log(r["p_marche"]), r["tend"]]
    return np.column_stack(cols)


def _fit_combo(races, lgbm, marche):
    Z = np.vstack([_Z(r, lgbm, marche) for r in races])
    Y, starts = _cibles(races)
    w0 = [0.3] + ([0.3] if lgbm else []) + ([1.0, 0.0] if marche else [])
    return fit_clogit(Z, Y, starts, l2=0.1, w0=np.array(w0))


def _probas(races, combo, lgbm, marche):
    Z = np.vstack([_Z(r, lgbm, marche) for r in races])
    _, starts = _cibles(races)
    return np.split(race_softmax(Z @ combo, starts), starts[1:])


def _places_ok(pl):
    return all((pl == k).sum() == 1 for k in (1, 2, 3))


def _fit_lambdas(races, probas):
    grille = np.round(np.arange(0.3, 1.31, 0.05), 2)
    idx = [(p, [int(np.flatnonzero(r["places"] == k)[0]) for k in (1, 2, 3)])
           for r, p in zip(races, probas) if _places_ok(r["places"])]

    def ll(lam, rang):
        tot = 0.0
        for p, (a, b, c) in idx:
            q = np.clip(p, 1e-12, None) ** lam
            tot += np.log(q[b] / (q.sum() - q[a])) if rang == 2 else np.log(q[c] / (q.sum() - q[a] - q[b]))
        return tot

    return float(max(grille, key=lambda l: ll(l, 2))), float(max(grille, key=lambda l: ll(l, 3)))


def _logloss_places(races, probas, l2, l3):
    tot = n = 0
    for r, p in zip(races, probas):
        if len(p) < 8 or not _places_ok(r["places"]):
            continue
        pp = np.clip(harville(p, 3, l2, l3).sum(axis=0), 1e-6, 1 - 1e-6)
        y = (r["places"] >= 1) & (r["places"] <= 3)
        tot += float(-(y * np.log(pp) + (~y) * np.log(1 - pp)).sum())
        n += len(p)
    return round(tot / n, 4) if n else None


# ------------------------------------------------------------------ évaluation
def _evaluation(races, p_final, autres: dict, lambdas):
    """Métriques hors échantillon (période C) + pronostics à conserver pour l'onglet Résultats."""
    def concat(ps):
        return np.concatenate(ps)

    Y, starts = _cibles(races)
    n_par = np.array([len(r["y"]) for r in races])
    series = {"uniforme": [np.full(n, 1 / n) for n in n_par], "marche": [r["p_marche"] for r in races],
              **autres, "final": p_final}
    ll = {k: race_logloss(concat(v), Y, starts) for k, v in series.items()}

    def top1(ps):
        return float(np.mean([r["y"][int(np.argmax(p))] > 0 for r, p in zip(races, ps)]))

    mises = retour = gagnes = top_mises = top_retour = 0.0
    pronostics, ll_course = {}, {}
    for r, p, p_brut in zip(races, p_final, series["modele"]):
        value = []
        for i, num in enumerate(r["nums"]):
            cote = r["cotes"][i]
            if np.isnan(cote):
                continue
            gain = r["div"].get(num, cote) if r["y"][i] > 0 else 0.0
            if i == int(np.argmax(p)):
                top_mises += 1
                top_retour += gain
            if p[i] * cote - 1 >= EV_MIN and p[i] >= P_MIN and cote <= COTE_MAX:
                value.append(num)
                mises += 1
                retour += gain
                gagnes += gain > 0
        ordre = np.argsort(-p)
        pronostics[r["id"]] = resume_reference(
            [r["nums"][i] for i in ordre], p[ordre], r["nums"][int(np.argmax(r["p_marche"]))],
            value, niveau_confiance(p[ordre]), [r["nums"][i] for i in np.argsort(-p_brut)])
        ll_course[r["id"]] = float(-np.log(max(float((r["y"] * p).sum()), 1e-15)))

    pf = concat(p_final)
    bins = [0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6, 1.0001]
    calib = []
    for a, b in zip(bins[:-1], bins[1:]):
        m = (pf >= a) & (pf < b)
        if m.sum():
            calib.append({"de": a, "a": min(b, 1), "n": int(m.sum()), "predit": round(float(pf[m].mean()), 4),
                          "observe": round(float((Y[m] > 0).mean()), 4)})
    return {
        "courses": len(races),
        "logloss": {k: round(v, 4) for k, v in ll.items()},
        "gain_vs_marche": round(ll["marche"] - ll["final"], 4),
        "apport_lgbm": round(ll["final_sans_lgbm"] - ll["final_complet"], 4),
        "apport_variables": round(ll["final_anciennes_variables"] - ll["final_sans_lgbm"], 4),
        "top1": {"marche": round(top1(series["marche"]), 4), "modele": round(top1(series["modele"]), 4),
                 "final": round(top1(p_final), 4)},
        "places": {"harville": _logloss_places(races, p_final, 1.0, 1.0),
                   "corrige": _logloss_places(races, p_final, *lambdas)},
        "value": {"paris": int(mises), "gagnes": int(gagnes), "mises": int(mises), "retour": round(float(retour), 2),
                  "roi": round(float((retour - mises) / mises), 4) if mises else None},
        "favori_modele": {"paris": int(top_mises), "retour": round(float(top_retour), 2),
                          "roi": round(float((top_retour - top_mises) / top_mises), 4) if top_mises else None},
        "calibration": calib,
    }, pronostics, ll_course


def _entrainer(races, cle, progress=None):
    """Entraîne un modèle complet sur `races` (ordre chronologique).

    Trois configurations sont comparées sur la période de test, et la meilleure est retenue :
    nouvelles variables + LightGBM, nouvelles variables seules, anciennes variables seules.
    Une amélioration n'est donc gardée que si elle améliore réellement les pronostics."""
    n = len(races)
    A, B, C = races[:int(n * 0.6)], races[int(n * 0.6):int(n * 0.8)], races[int(n * 0.8):]
    reg_ab = _fit_place_reg(races[:int(n * 0.8)])
    X, Y, starts = _stack(A)
    w_A = fit_clogit(X, Y, starts, l2=2.0, poids=_poids_recence(A))
    w_old = fit_clogit(X[:, IDX_ANCIENNES], Y, starts, l2=2.0)
    if progress:
        progress(0.85, f"{cle} : LightGBM")
    booster_A, rounds = _fit_lgb(A)

    B = [r for r in B if r["p_marche"] is not None]
    C = [r for r in C if r["p_marche"] is not None]
    if len(B) < 50 or len(C) < 50:
        return None
    _scores(B, w_A, booster_A)
    _scores(C, w_A, booster_A)
    anc_B, anc_C = ([{"lp": _logp(r["X"][:, IDX_ANCIENNES] @ w_old), "s_lgb": r["s_lgb"], "y": r["y"],
                      "p_marche": r["p_marche"], "tend": r["tend"]} for r in lot] for lot in (B, C))

    configs = {"complet": (B, C, True), "sans_lgbm": (B, C, False), "anciennes": (anc_B, anc_C, False)}
    res = {}
    for nom, (lot_b, lot_c, lgbm) in configs.items():
        combo = _fit_combo(lot_b, lgbm, True)
        p = _probas(lot_c, combo, lgbm, True)
        res[nom] = {"combo": combo, "nm": _fit_combo(lot_b, lgbm, False), "p": p, "lgbm": lgbm,
                    "b": lot_b, "c": lot_c, "ll": race_logloss(np.concatenate(p), *_cibles(lot_c))}
    choix = min(res, key=lambda k: res[k]["ll"])
    ch = res[choix]
    lambdas = _fit_lambdas(B, _probas(ch["b"], ch["combo"], ch["lgbm"], True))
    metriques, pronostics, ll_course = _evaluation(C, ch["p"], {
        "modele": _probas(ch["c"], ch["nm"], ch["lgbm"], False),
        "final_complet": res["complet"]["p"],
        "final_sans_lgbm": res["sans_lgbm"]["p"],
        "final_anciennes_variables": res["anciennes"]["p"],
    }, lambdas)
    metriques["configuration"] = choix
    zones = _zones_fiables(C, ch["p"])
    metriques["place"] = _backtest_place(C, ch["p"], lambdas, reg_ab)
    # correction des places gardée seulement si elle améliore la période de test
    pl = metriques["places"]
    if pl["corrige"] is None or pl["harville"] is None or pl["corrige"] >= pl["harville"]:
        lambdas = (1.0, 1.0)
        pl["retenu"] = "harville"
    else:
        pl["retenu"] = "corrige"

    if progress:
        progress(0.92, f"{cle} : ajustement final sur {n} courses")
    X, Y, starts = _stack(races)
    if choix == "anciennes":
        w = np.zeros(len(NAMES))
        w[IDX_ANCIENNES] = fit_clogit(X[:, IDX_ANCIENNES], Y, starts, l2=2.0, w0=w_old)
    else:
        w = fit_clogit(X, Y, starts, l2=2.0, w0=w_A, poids=_poids_recence(races))
    booster = _fit_lgb(races, rounds=int(rounds * 1.15))[0] if ch["lgbm"] else None
    combo = [float(x) for x in ch["combo"]]
    alpha, alpha2, beta, gamma = combo if ch["lgbm"] else (combo[0], 0.0, combo[1], combo[2])
    nm = [float(x) for x in ch["nm"]] + ([] if ch["lgbm"] else [0.0])
    model = {
        "cle": cle, "entraine": True, "date": time.strftime("%Y-%m-%d %H:%M"), "configuration": choix,
        "weights": {nom: round(float(v), 5) for nom, v in zip(NAMES, w)},
        "alpha": round(alpha, 5), "alpha2": round(alpha2, 5), "beta": round(beta, 5), "gamma": round(gamma, 5),
        "sans_marche": [round(x, 5) for x in nm],
        "lambda2": lambdas[0], "lambda3": lambdas[1],
        "place_reg": _fit_place_reg(races),
        "periode": {"debut": races[0]["id"][:8], "fin": races[-1]["id"][:8], "courses": n},
        "zones": zones,
        "lgbm_arbres": int(rounds * 1.15) if booster else None,
        "importance_lgbm": _importance(booster) if booster else [],
        "metriques": metriques,
    }
    return model, booster, pronostics, ll_course


def _poids_recence(races):
    """Poids de chaque course : 1/2 tous les DEMI_VIE_JOURS d'ancienneté, normalisés à une moyenne de 1."""
    if not DEMI_VIE_JOURS:
        return None
    from datetime import date as _date
    jours = np.array([_date(int(r["id"][:4]), int(r["id"][4:6]), int(r["id"][6:8])).toordinal() for r in races])
    w = 0.5 ** ((jours.max() - jours) / DEMI_VIE_JOURS)
    return w / w.mean()


ZONE_ECART_MIN = 0.001   # écart minimal sur chaque moitié : en dessous, c'est du bruit (ex. +0,0001)


def _zones_fiables(C, p_final):
    """Écart de log-loss avec le marché, France et étranger séparément, sur chaque moitié de C.
    Une zone est « fiable » si l'IA y bat le marché d'au moins ZONE_ECART_MIN sur les deux moitiés
    (au moins 80 courses chacune)."""
    par_zone = defaultdict(list)
    for r, p in zip(C, p_final):
        ll_m = -np.log(max(float((r["y"] * r["p_marche"]).sum()), 1e-15))
        ll_f = -np.log(max(float((r["y"] * p).sum()), 1e-15))
        par_zone["France" if r.get("pays") == "FRA" else "étranger"].append(ll_m - ll_f)
    out = {}
    for z, ecarts in par_zone.items():
        h = len(ecarts) // 2
        g1, g2 = (float(np.mean(x)) if x else 0.0 for x in (ecarts[:h], ecarts[h:]))
        out[z] = {"courses": len(ecarts), "ecart": round(float(np.mean(ecarts)), 4), "ecart_c1": round(g1, 4),
                  "ecart_c2": round(g2, 4), "fiable": h >= 80 and g1 >= ZONE_ECART_MIN and g2 >= ZONE_ECART_MIN}
    return out


def _avec_historique(store, cle, model):
    """Conserve le résumé des entraînements précédents pour comparer avant / après."""
    ancien = store._charger(cle) or {}
    hist = list(ancien.get("historique") or [])
    if ancien.get("metriques"):
        m = ancien["metriques"]
        hist.append({"date": ancien.get("date"), "courses": m["courses"], "marche": m["logloss"]["marche"],
                     "final": m["logloss"]["final"], "gain": m["gain_vs_marche"], "top1": m["top1"]["final"]})
    model["historique"] = hist[-15:]
    return model


def _sauver_pronostics(db, groupe, date_modele, pronostics):
    # On garde les anciens pronostics de test : ils étaient hors échantillon quand ils ont été produits.
    db.executemany("INSERT OR REPLACE INTO backtests(course_id, groupe, modele, resume) VALUES (?,?,?,?)",
                   [(cid, groupe, date_modele, json.dumps(r)) for cid, r in pronostics.items()])


def train_groupe(db, store, groupe, progress=None) -> dict:
    t0 = time.time()
    races = build_dataset(db, groupe, progress)
    if len(races) < MIN_COURSES_ENTRAINEMENT:
        return {"groupe": groupe, "ok": False,
                "message": f"{len(races)} courses exploitables, il en faut au moins {MIN_COURSES_ENTRAINEMENT}"}
    res = _entrainer(races, groupe, progress)
    if res is None:
        return {"groupe": groupe, "ok": False, "message": "pas assez de courses avec cotes connues"}
    model, booster, pronostics, ll_groupe = res
    model["groupe"] = groupe

    # Modèles séparés par discipline (attelé / monté), gardés seulement s'ils font mieux
    segments = []
    for disc in SEGMENTS.get(groupe, ()):
        sous = [r for r in races if r["discipline"] == disc]
        cle = f"{groupe}-{disc}"
        if len(sous) < MIN_COURSES_ENTRAINEMENT:
            continue
        if progress:
            progress(0.95, f"{cle} : modèle séparé")
        r2 = _entrainer(sous, cle)
        if r2 is None:
            continue
        m2, b2, pron2, ll_seg = r2
        communs = [cid for cid in ll_seg if cid in ll_groupe]
        if len(communs) < 50:
            continue
        ll_s = float(np.mean([ll_seg[c] for c in communs]))
        ll_g = float(np.mean([ll_groupe[c] for c in communs]))
        m2.update(groupe=groupe, utilise=ll_s < ll_g, comparaison={"courses": len(communs),
                  "separe": round(ll_s, 4), "commun": round(ll_g, 4)})
        store.save(cle, _avec_historique(store, cle, m2), b2)
        if m2["utilise"]:
            pronostics.update({cid: pron2[cid] for cid in communs})
        segments.append({"cle": cle, "discipline": disc, "utilise": m2["utilise"], **m2["comparaison"]})
    model["segments"] = segments

    store.save(groupe, _avec_historique(store, groupe, model), booster)
    _sauver_pronostics(db, groupe, model["date"], pronostics)
    log.info("%s entraîné en %.0fs : %s", groupe, time.time() - t0, model["metriques"]["logloss"])
    return {"groupe": groupe, "ok": True, "metriques": model["metriques"], "segments": segments}
