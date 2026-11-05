"""Modèle probabiliste « à la Benter ».

1. Modèle fondamental : logit conditionnel (softmax par course) sur les variables
   standardisées -> p_modele.
2. Combinaison avec le marché : p_final ∝ exp(α·log p_modele + β·log p_marche + γ·tendance).
   Le marché contient déjà beaucoup d'information ; le modèle doit apporter ce qu'il
   ne voit pas. α, β, γ sont ajustés sur une période distincte de celle du modèle.
3. Probabilités de place par la formule de Harville.
"""
from __future__ import annotations

import json
import logging
import time

import numpy as np

from .config import (ANCIEN_COTE_MAX, ANCIEN_COTE_PLACE_MAX, ANCIEN_EV_MIN, ANCIEN_EV_MIN_PLACE, ANCIEN_P_MIN,
                     ANCIEN_P_MIN_PLACE, CONFIANCE_FORTE, CONFIANCE_MOYENNE, COTE_MAX, COTE_PLACE_MAX, EV_MIN,
                     EV_MIN_PLACE, GROUPES, KELLY_FRACTION, KELLY_PLAFOND, MODELS_DIR, P_MIN_PLACE,
                     P_MIN, BANKROLL)
from .features import LABELS, NAMES, Race

log = logging.getLogger("model")

# Poids a priori (avant tout entraînement) : signes et ordres de grandeur raisonnables.
DEFAULT_WEIGHTS = {
    "taux_victoire": 0.30, "taux_place": 0.20, "gains_course": 0.30, "gains_annee": 0.10,
    "forme": 0.40, "derniere": 0.15, "fautes": -0.15, "inedit": -0.20, "repos": -0.05,
    "rentree": -0.20, "classements": 0.30, "vitesse": 0.35, "classe": 0.15,
    "ecart_distance": -0.10, "age": -0.05, "femelle": -0.05, "deferre4": 0.25,
    "deferre2": 0.10, "oeilleres": 0.0, "avis": 0.15, "recul": -0.05, "poids": -0.10,
    "corde": -0.05, "valeur": 0.20, "jockey": 0.25, "entraineur": 0.20,
}
DEFAULT_WEIGHTS = {k: round(v * 0.6, 3) for k, v in DEFAULT_WEIGHTS.items()}
# Sans entraînement, le modèle ne fait que nuancer le marché.
DEFAULT_COMBO = {"alpha": 0.25, "beta": 0.95, "gamma": 0.0}


# ---------------------------------------------------------------- logit conditionnel
def race_softmax(s, starts):
    counts = np.diff(np.append(starts, len(s)))
    mx = np.maximum.reduceat(s, starts)
    e = np.exp(s - np.repeat(mx, counts))
    den = np.add.reduceat(e, starts)
    return e / np.repeat(den, counts)


def fit_clogit(X, Y, starts, l2=1.0, iters=50, w0=None, poids=None):
    """Maximum de vraisemblance pénalisé (Newton + recherche linéaire).
    Y : indicatrice du gagnant (somme 1 par course, ex-aequo partagés).
    poids : importance de chaque course (ex. courses récentes plus lourdes), moyenne 1."""
    d = X.shape[1]
    w = np.zeros(d) if w0 is None else w0.astype(float).copy()
    counts = np.diff(np.append(starts, len(Y)))
    pr = np.ones(len(starts)) if poids is None else np.asarray(poids, dtype=float)
    pl = np.repeat(pr, counts)  # poids de chaque partant = poids de sa course

    def objectif(w):
        p = race_softmax(X @ w, starts)
        return float(np.sum(pl * Y * np.log(np.clip(p, 1e-15, None))) - 0.5 * l2 * w @ w), p

    f, p = objectif(w)
    for _ in range(iters):
        g = X.T @ (pl * (Y - p)) - l2 * w
        Xp = X * (pl * p)[:, None]
        M = np.add.reduceat(X * p[:, None], starts, axis=0)
        H = X.T @ Xp - (M * pr[:, None]).T @ M + l2 * np.eye(d)
        pas = np.linalg.solve(H, g)
        t = 1.0
        while True:
            f2, p2 = objectif(w + t * pas)
            if f2 >= f - 1e-10 or t < 1e-4:
                break
            t /= 2
        if f2 < f - 1e-10:
            break
        w, gain = w + t * pas, f2 - f
        f, p = f2, p2
        if gain < 1e-7:
            break
    return w


def race_logloss(p, Y, starts):
    """Log-loss moyenne par course : -log(probabilité attribuée au gagnant)."""
    ll = np.add.reduceat(Y * np.log(np.clip(p, 1e-15, None)), starts)
    return float(-ll.mean())


# ---------------------------------------------------------------- probabilités
def softmax(s):
    e = np.exp(s - s.max())
    return e / e.sum()


def market_probs(cotes):
    """Probabilités implicites des cotes, normalisées (retire le prélèvement)."""
    c = np.asarray(cotes, dtype=float)
    connues = ~np.isnan(c) & (c > 0)
    if connues.sum() < max(2, 0.6 * len(c)):
        return None
    c = c.copy()
    c[~connues] = c[connues].max() * 1.5
    inv = 1 / c
    return inv / inv.sum()


def tendance(cotes, cotes_ref):
    """log(cote du matin / cote actuelle) : > 0 si le cheval est joué."""
    with np.errstate(invalid="ignore", divide="ignore"):
        t = np.log(cotes_ref / cotes)
    return np.clip(np.nan_to_num(t, nan=0.0, posinf=0.0, neginf=0.0), -1.5, 1.5)


def harville(p, k=3, lambda2=1.0, lambda3=1.0):
    """pos[j, i] = probabilité que i termine à la place j+1.

    Harville généralisé (Benter) : pour les 2e et 3e places on utilise p**λ, λ < 1
    aplatissant les probabilités (la formule d'origine surestime les favoris pour les places)."""
    p = np.asarray(p, dtype=float)
    n = len(p)
    k = min(k, n)
    pos = np.zeros((k, n))
    pos[0] = p
    if k < 2:
        return pos
    p2, p3 = p**lambda2, p**lambda3
    s2, s3 = p2.sum(), p3.sum()
    for i in range(n):
        reste = s2 - p2[i]
        if reste <= 1e-12:
            continue
        pj = p[i] * p2 / reste
        pj[i] = 0
        pos[1] += pj
        if k < 3:
            continue
        for j in range(n):
            reste3 = s3 - p3[i] - p3[j]
            if j == i or reste3 <= 1e-12:
                continue
            pk = pj[j] * p3 / reste3
            pk[i] = pk[j] = 0
            pos[2] += pk
    return pos


CRITERES_FILTRES = {"forme", "jockey", "entraineur", "jockey_30j", "entraineur_30j", "couple", "spec_hippo",
                    "spec_distance", "spec_discipline", "terrain_aptitude", "confrontations", "deferre4",
                    "deferre4_nouveau", "rentree", "inedit", "spec_depart", "spec_piste", "classe_evol",
                    "chgt_entraineur"}


def places_payees(n):
    return 3 if n >= 8 else 2 if n >= 4 else 0


def x_place(cote, n):
    """Variables de l'estimation de la cote placé."""
    lc = np.log(cote)
    return np.column_stack([np.ones_like(lc), lc, lc**2, np.full_like(lc, 1.0 if n >= 8 else 0.0),
                            np.full_like(lc, np.log(n))])


from .ingest import pool_place, prelevement_place  # noqa: E402


def cotes_place_estimees(cotes, n, reg):
    """Rapport placé attendu pour 1 € si le cheval est placé, estimé à partir de sa cote gagnant.
    Régression log-linéaire apprise sur les rapports placé réels (reg = {"coef", "s2"})."""
    cotes = np.asarray(cotes, dtype=float)
    out = np.full(len(cotes), np.nan)
    ok = ~np.isnan(cotes) & (cotes > 1)
    if not reg or not places_payees(n) or not ok.any():
        return out
    pred = x_place(cotes[ok], n) @ np.array(reg["coef"]) + reg["s2"] / 2
    out[ok] = np.maximum(1.1, np.exp(pred))  # le PMU garantit 1,10 € minimum
    return out


PRELEVEMENT_PLACE = {"France": 0.156, "étranger": 0.14}  # mesuré sur les rapports réels (2026-11-05)


def paires_placees(p, k, lambda2=1.0, lambda3=1.0):
    """pair[i, j] = probabilité que i et j terminent tous deux dans les k premiers (Harville généralisé)."""
    p = np.asarray(p, dtype=float)
    n = len(p)
    pair = np.zeros((n, n))
    p2, p3 = p**lambda2, p**lambda3
    s2, s3 = p2.sum(), p3.sum()
    for a in range(n):
        reste = s2 - p2[a]
        if reste <= 1e-12:
            continue
        pab = p[a] * p2 / reste
        pab[a] = 0
        if k == 2:
            pair[a] += pab
            pair[:, a] += pab
            continue
        for b in range(n):
            if b == a or pab[b] <= 0:
                continue
            reste3 = s3 - p3[a] - p3[b]
            if reste3 <= 1e-12:
                continue
            q = pab[b] * p3 / reste3
            q[a] = q[b] = 0
            pair[a, b] += pab[b]
            pair[b, a] += pab[b]
            pair[a] += q
            pair[:, a] += q
            pair[b] += q
            pair[:, b] += q
    return pair


def cotes_place_enjeux(p, cotes, enjeux_place, k, zone, lambda2=1.0, lambda3=1.0, nums=None, prelevement=None):
    """Rapport placé attendu pour 1 € si le cheval est placé, d'après les masses d'enjeux PMU :
    rapport = 1 + (masse nette − mises sur les k placés) / (k × mise sur le cheval),
    moyenné sur les arrivées possibles. Minimum garanti 1,10 € ; arrondi PMU aux 10 centimes inférieurs."""
    n = len(p)
    out = np.full(n, np.nan)
    if not enjeux_place or not k or nums is None:
        return out
    total = float(enjeux_place["total"])
    listes = enjeux_place.get("chevaux") or {}
    S = np.array([float(listes.get(str(num), np.nan)) for num in nums])
    manquants = np.isnan(S)
    if manquants.all():
        return out
    if manquants.any():  # le PMU ne liste que les 12 plus joués : on répartit le reste au prorata des cotes
        reste = max(total - np.nansum(S), 0.0)
        poids = np.where(manquants, 1 / np.where(np.isnan(cotes) | (cotes <= 0), 99.0, cotes), 0.0)
        S[manquants] = reste * poids[manquants] / max(poids.sum(), 1e-12)
    S = np.maximum(S, 1.0)
    net = total * (1 - (prelevement if prelevement is not None else PRELEVEMENT_PLACE.get(zone, 0.15)))
    pair = paires_placees(p, k, lambda2, lambda3)
    p_place = pair.sum(axis=1) / (k - 1)
    for i in range(n):
        if p_place[i] <= 1e-9:
            continue
        autres = (pair[i] * S).sum() / p_place[i]          # mises attendues sur les autres placés
        brut = 1 + (net - S[i] - autres) / (k * S[i])
        out[i] = max(1.1, brut - 0.05)
    return out


def mise_kelly(p, cote):
    if not cote or cote <= 1 or np.isnan(cote):
        return 0.0
    ev = p * cote - 1
    return min(KELLY_PLAFOND, KELLY_FRACTION * ev / (cote - 1)) if ev > 0 else 0.0


# ---------------------------------------------------------------- stockage
class ModelStore:
    """Modèles par groupe (TROT, PLAT, OBSTACLE) et, s'ils font mieux, par segment (TROT-MONTE...)."""

    def __init__(self):
        self._cache: dict[str, dict | None] = {}
        self._boosters: dict[str, object] = {}

    def _charger(self, cle):
        if cle not in self._cache:
            path = MODELS_DIR / f"{cle}.json"
            self._cache[cle] = json.loads(path.read_text(encoding="utf-8")) if path.exists() else None
        return self._cache[cle]

    def get(self, groupe: str) -> dict:
        return self._charger(groupe) or {"groupe": groupe, "cle": groupe, "entraine": False,
                                         "weights": dict(DEFAULT_WEIGHTS), **DEFAULT_COMBO}

    def pour_course(self, course: dict) -> dict:
        seg = self._charger(f"{course.get('groupe')}-{course.get('discipline')}")
        return seg if seg and seg.get("utilise") else self.get(course.get("groupe"))

    def booster(self, model: dict):
        fichier = model.get("lgbm")
        if not fichier:
            return None
        if fichier not in self._boosters:
            import lightgbm as lgb
            path = MODELS_DIR / fichier
            self._boosters[fichier] = lgb.Booster(model_file=str(path)) if path.exists() else None
        return self._boosters[fichier]

    def save(self, cle: str, model: dict, booster=None):
        MODELS_DIR.mkdir(parents=True, exist_ok=True)
        if booster is not None:
            fichier = f"{cle}.{model['date'].replace(':', '').replace(' ', '_')}.lgb.txt"
            booster.save_model(str(MODELS_DIR / fichier))
            model["lgbm"] = fichier
            self._boosters[fichier] = booster
        (MODELS_DIR / f"{cle}.json").write_text(
            json.dumps(model, ensure_ascii=False, indent=2), encoding="utf-8")
        self._cache[cle] = model
        # supprime les anciens fichiers LightGBM de ce modèle
        for f in MODELS_DIR.glob(f"{cle}.*.lgb.txt"):
            if f.name != model.get("lgbm"):
                f.unlink(missing_ok=True)

    def all(self):
        return {g: self.get(g) for g in GROUPES}


def weight_vector(model) -> np.ndarray:
    w = model.get("weights", {})
    return np.array([float(w.get(n, 0.0)) for n in NAMES])


# ---------------------------------------------------------------- prédiction
def niveau_confiance(p_sorted):
    p1 = p_sorted[0]
    if p1 >= CONFIANCE_FORTE:
        return "Forte"
    if p1 >= CONFIANCE_MOYENNE:
        return "Moyenne"
    return "Ouverte"


def zone_de(course) -> str:
    return "France" if course.get("pays") == "FRA" else "étranger"


def modele_fiable(model, course) -> tuple[bool, dict | None]:
    """La value n'est jouée que si l'IA bat le marché dans cette zone (France / étranger),
    sur les deux moitiés de la période de test. Repli : écart global (anciens modèles)."""
    if not model.get("entraine"):
        return False, None
    zones = model.get("zones")
    if zones:
        z = zones.get(zone_de(course))
        return bool(z and z.get("fiable")), z
    return (model.get("metriques") or {}).get("gain_vs_marche", 0) > 0, None


def scores_modele(model: dict, race: Race, booster=None):
    """log p du logit conditionnel et score LightGBM (0 si absent)."""
    lp = np.log(softmax(race.X @ weight_vector(model)))
    s_lgb = np.zeros(len(lp))
    if booster is not None:
        try:
            s_lgb = booster.predict(race.matrice_lgbm())
        except Exception:  # modèle entraîné avec une autre liste de variables : on continue sans LightGBM
            log.warning("LightGBM ignoré (variables incompatibles), réentraînement nécessaire")
    return lp, s_lgb


def predict(model: dict, race: Race, course: dict, booster=None, enjeux=None) -> dict:
    w = weight_vector(model)
    lp, s_lgb = scores_modele(model, race, booster)
    a_nm, b_nm = model.get("sans_marche", [1.0, 0.0])
    p_modele = softmax(a_nm * lp + b_nm * s_lgb)
    p_marche = market_probs(race.cotes)
    tend = tendance(race.cotes, race.cotes_ref)
    if p_marche is not None:
        s2 = (model["alpha"] * lp + model.get("alpha2", 0.0) * s_lgb
              + model["beta"] * np.log(p_marche) + model["gamma"] * tend)
        p_final = softmax(s2)
    else:
        p_final = p_modele
    n = len(race.runners)
    nb_places = places_payees(n)
    pos = harville(p_final, 3, model.get("lambda2", 1.0), model.get("lambda3", 1.0))
    p_place = pos[:nb_places].sum(axis=0) if nb_places else np.zeros(n)
    # cote placé : calculée sur les masses d'enjeux PMU si disponibles, sinon estimée depuis la cote gagnant
    source_place = "estimation"
    c_place = np.full(n, np.nan)
    masse = pool_place(enjeux)
    if masse and nb_places:
        c_place = cotes_place_enjeux(p_final, race.cotes, masse, nb_places, zone_de(course),
                                     model.get("lambda2", 1.0), model.get("lambda3", 1.0),
                                     [r["num"] for r in race.runners], prelevement_place(masse, course.get("pays")))
        source_place = "enjeux"
    if np.isnan(c_place).all():
        c_place = cotes_place_estimees(race.cotes, n, model.get("place_reg"))
        source_place = "estimation"
    contrib = race.X * w

    partants, value, value_place, value_v1, value_place_v1 = [], [], [], [], []
    ordre = np.argsort(-p_final)
    rang = np.empty(n, dtype=int)
    rang[ordre] = np.arange(1, n + 1)
    for i, r in enumerate(race.runners):
        cote = None if np.isnan(race.cotes_jeu[i]) else float(race.cotes_jeu[i])  # cote du pari du joueur
        ev = float(p_final[i] * cote - 1) if cote else None
        kelly = mise_kelly(p_final[i], cote)
        cp = None if np.isnan(c_place[i]) else float(c_place[i])
        ev_place = float(p_place[i] * cp - 1) if cp else None
        kelly_place = mise_kelly(p_place[i], cp) if cp else 0.0
        idx = np.argsort(-np.abs(contrib[i]))[:4]
        facteurs = [{"code": NAMES[j], "label": LABELS[NAMES[j]], "valeur": round(float(contrib[i, j]), 3)}
                    for j in idx if abs(contrib[i, j]) >= 0.02]
        d = {
            **r,
            "cote_nationale": r["cote"], "cote": cote,
            "rang": int(rang[i]),
            "p_marche": round(float(p_marche[i]), 4) if p_marche is not None else None,
            "p_modele": round(float(p_modele[i]), 4),
            "p_final": round(float(p_final[i]), 4),
            "p_place": round(float(p_place[i]), 4),
            "p_pos": [round(float(x), 4) for x in pos[:, i]],
            "tendance": round(float(tend[i]), 3),
            "ev": round(ev, 3) if ev is not None else None,
            "kelly": round(kelly, 4),
            "mise": round(kelly * BANKROLL, 2),
            "cote_place": round(cp, 2) if cp else None,
            "ev_place": round(ev_place, 3) if ev_place is not None else None,
            "mise_place": round(kelly_place * BANKROLL, 2),
            "facteurs": facteurs,
            # critères utilisables comme filtres dans l'interface : valeur brute et écart au lot (z)
            "criteres": {code: {"v": None if np.isnan(race.raw[i, j]) else round(float(race.raw[i, j]), 4),
                                "z": round(float(race.X[i, j]), 2)}
                         for j, code in enumerate(NAMES) if code in CRITERES_FILTRES},
        }
        partants.append(d)
        if (p_marche is not None and ev_place is not None and ev_place >= EV_MIN_PLACE
                and p_place[i] >= P_MIN_PLACE and cp <= COTE_PLACE_MAX):
            value_place.append({"num": r["num"], "nom": r["nom"], "cote": d["cote_place"],
                                "p": d["p_place"], "ev": d["ev_place"], "mise": d["mise_place"]})
        # ancienne règle (suivi en parallèle uniquement)
        if p_marche is not None and ev is not None and ev >= ANCIEN_EV_MIN and p_final[i] >= ANCIEN_P_MIN \
                and cote <= ANCIEN_COTE_MAX:
            value_v1.append({"num": r["num"], "nom": r["nom"], "cote": cote, "p": d["p_final"], "ev": d["ev"],
                             "mise": d["mise"]})
        if p_marche is not None and ev_place is not None and ev_place >= ANCIEN_EV_MIN_PLACE \
                and p_place[i] >= ANCIEN_P_MIN_PLACE and cp <= ANCIEN_COTE_PLACE_MAX:
            value_place_v1.append({"num": r["num"], "nom": r["nom"], "cote": d["cote_place"], "p": d["p_place"],
                                   "ev": d["ev_place"], "mise": d["mise_place"]})
        if (p_marche is not None and ev is not None and ev >= EV_MIN
                and p_final[i] >= P_MIN and cote <= COTE_MAX):
            value.append({"num": r["num"], "nom": r["nom"], "cote": cote,
                          "p": d["p_final"], "ev": d["ev"], "mise": d["mise"]})
    value.sort(key=lambda v: -v["ev"])
    value_place.sort(key=lambda v: -v["ev"])
    fiable, zone_info = modele_fiable(model, course)
    p_tri = p_final[ordre]
    return {
        "course_id": course["id"],
        "ts": int(time.time() * 1000),
        "groupe": course.get("groupe"),
        "modele": {"entraine": bool(model.get("entraine")), "date": model.get("date"),
                   "cle": model.get("cle", model.get("groupe")), "lgbm": booster is not None,
                   # fiable = bat le marché hors échantillon dans cette zone : condition pour jouer la value
                   "fiable": fiable, "zone": zone_de(course), "zone_info": zone_info,
                   "fiable_global": bool(model.get("entraine"))
                   and (model.get("metriques") or {}).get("gain_vs_marche", 0) > 0},
        "marche": p_marche is not None,
        "places_payees": nb_places,
        "partants": partants,
        "non_partants": race.non_partants,
        "pronostic": [race.runners[i]["num"] for i in ordre],
        "value": value,
        "value_place": value_place,
        "value_v1": value_v1, "value_place_v1": value_place_v1,
        "cote_place_estimee": model.get("place_reg") is not None or source_place == "enjeux",
        "cote_place_source": source_place,
        "confiance": {"niveau": niveau_confiance(p_tri), "p1": round(float(p_tri[0]), 4),
                      "ecart": round(float(p_tri[0] - (p_tri[1] if n > 1 else 0)), 4)},
    }


def resume_reference(pronostic, p, fav_marche, value, confiance, brut=None) -> dict:
    """Résumé d'un pronostic de référence (figé avant départ ou hors échantillon).
    brut = ordre de l'IA brute (sans les cotes)."""
    return {"pronostic": [int(n) for n in pronostic[:8]], "p": [round(float(x), 4) for x in p[:8]],
            "fav_marche": None if fav_marche is None else int(fav_marche),
            "value": [int(n) for n in value], "confiance": confiance,
            "brut": [int(n) for n in (brut or [])[:5]]}


def resume_figee(pred: dict) -> dict:
    par_num = {p["num"]: p for p in pred["partants"]}
    marche = [p for p in pred["partants"] if p.get("p_marche") is not None]
    return resume_reference(
        pred["pronostic"], [par_num[n]["p_final"] for n in pred["pronostic"]],
        max(marche, key=lambda p: p["p_marche"])["num"] if marche else None,
        [v["num"] for v in pred["value"]], pred["confiance"]["niveau"],
        [p["num"] for p in sorted(pred["partants"], key=lambda p: -p["p_modele"])])


def resume(pred: dict) -> dict:
    par_num = {p["num"]: p for p in pred["partants"]}
    top = [{"num": n, "nom": par_num[n]["nom"], "p": par_num[n]["p_final"]}
           for n in pred["pronostic"][:3]]
    top_brut = [{"num": p["num"], "nom": p["nom"], "p": p["p_modele"]}
                for p in sorted(pred["partants"], key=lambda p: -p["p_modele"])[:3]]
    return {"top": top, "top_brut": top_brut, "confiance": pred["confiance"],
            "nb_value": len(pred["value"]) + len(pred.get("value_place") or []),
            "value": pred["value"][0] if pred["value"] else None,
            "marche": pred["marche"], "entraine": pred["modele"]["entraine"]}
