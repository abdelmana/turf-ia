"""Variables explicatives par partant.

Toutes les variables n'utilisent que des informations connues AVANT le départ :
fiche du partant (musique, gains, équipement), historique détaillé de ses dernières
courses (PMU) et mémoire de notre base sur les jours précédents (contexte.Historique).
Les variables continues sont standardisées à l'intérieur de chaque course : ce qui
compte, c'est la position d'un cheval par rapport à ses adversaires du jour.
"""
from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import dataclass

import numpy as np

from .config import POOL_JOUEUR
from .contexte import Historique

# (code, libellé affiché, standardisée dans la course)
FEATURES: list[tuple[str, str, bool]] = [
    ("taux_victoire", "Taux de victoire", True),
    ("taux_place", "Taux de places", True),
    ("gains_course", "Gains par course", True),
    ("gains_annee", "Gains de l'année", True),
    ("forme", "Forme (musique)", True),
    ("derniere", "Dernière sortie", True),
    ("fautes", "Fautes récentes", True),
    ("inedit", "Inédit", False),
    ("repos", "Jours de repos", True),
    ("rentree", "Rentrée (> 60 j)", False),
    ("classements", "Classements récents", True),
    ("vitesse", "Réduction kilométrique", True),
    ("classe", "Niveau des courses passées", True),
    ("ecart_distance", "Écart de distance", True),
    ("ecart_gagnant", "Longueurs concédées au gagnant", True),
    ("age", "Âge", True),
    ("femelle", "Femelle", False),
    ("deferre4", "Déferré des 4", False),
    ("deferre4_nouveau", "Premier déferré des 4", False),
    ("deferre2", "Déferré partiel", False),
    ("oeilleres", "Œillères", False),
    ("avis", "Avis de l'entraîneur", False),
    ("recul", "Recul", True),
    ("poids", "Poids porté", True),
    ("corde", "Numéro de corde", True),
    ("valeur", "Valeur handicap", True),
    ("jockey", "Réussite jockey / driver", True),
    ("entraineur", "Réussite entraîneur", True),
    ("jockey_30j", "Jockey / driver en forme (30 j)", True),
    ("entraineur_30j", "Écurie en forme (30 j)", True),
    ("couple", "Couple cheval – driver", True),
    ("spec_hippo", "Aptitude à l'hippodrome", True),
    ("spec_distance", "Aptitude à la distance", True),
    ("spec_discipline", "Aptitude à la discipline", True),
    ("terrain_aptitude", "Aptitude au terrain", True),
    ("confrontations", "Confrontations directes", True),
    ("courses_base", "Expérience récente", True),
    ("spec_depart", "Aptitude au type de départ", True),
    ("spec_piste", "Aptitude à la piste (PSF / herbe)", True),
    ("classe_evol", "Descente de catégorie", True),
    ("chgt_entraineur", "Changement d'entraîneur", False),
]
NAMES = [f[0] for f in FEATURES]
LABELS = {f[0]: f[1] for f in FEATURES}
_STANDARDISEE = np.array([f[2] for f in FEATURES])

# Caractéristiques de la course (identiques pour tous les partants) : inutiles au logit
# conditionnel, mais LightGBM s'en sert pour moduler l'effet des autres variables.
DISCIPLINES = {"ATTELE": 0, "MONTE": 1, "PLAT": 2, "HAIE": 3, "STEEPLECHASE": 4, "CROSS": 5}
COURSE_FEATURES = ["terrain", "distance", "nb_partants", "discipline", "allocation", "france", "handicap"]

PRIOR_VICTOIRE = 0.10

_MUSIQUE_RE = re.compile(r"\(\d+\)|([0-9A-Z])([a-z])")
SCORE_PLACE = {1: 1.0, 2: 0.72, 3: 0.58, 4: 0.46, 5: 0.36, 6: 0.28, 7: 0.2, 8: 0.15, 9: 0.1, 0: 0.05}
_ECARTS = {"NEZ": 0.05, "COURTE TETE": 0.1, "TETE": 0.2, "COURTE ENCOLURE": 0.25, "ENCOLURE": 0.3}
ECART_MAX = 10.0


def parse_musique(musique: str | None) -> list[int | None]:
    """'Am9m(25)2m1m' -> [None, 9, 2, 1] (None = disqualifié, arrêté, tombé...)."""
    out = []
    for m in _MUSIQUE_RE.finditer(musique or ""):
        ch = m.group(1)
        if ch is None:  # marqueur d'année (25)
            continue
        out.append(int(ch) if ch.isdigit() else None)
    return out


def longueurs(raw: str | None) -> float | None:
    """'1 L 1/4' -> 1.25 ; 'Encolure' -> 0.3 ; 'Loin' -> 10."""
    if not raw:
        return None
    s = unicodedata.normalize("NFD", raw).encode("ascii", "ignore").decode().upper().strip()
    if s in _ECARTS:
        return _ECARTS[s]
    if "LOIN" in s or "DIST" in s:
        return ECART_MAX
    total = 0.0
    for a, b in re.findall(r"(\d+)/(\d+)", s):
        total += int(a) / int(b)
    s = re.sub(r"\d+/\d+", "", s)
    total += sum(int(x) for x in re.findall(r"\d+", s))
    return min(total, ECART_MAX) if total else None


def _musique_features(musique, n=6, decroissance=0.8):
    places = parse_musique(musique)[:n]
    if not places:
        return {"forme": None, "derniere": None, "fautes": None}
    poids = [decroissance**k for k in range(len(places))]
    scores = [0.0 if p is None else SCORE_PLACE.get(p, 0.05) for p in places]
    return {
        "forme": sum(w * s for w, s in zip(poids, scores)) / sum(poids),
        "derniere": scores[0],
        "fautes": sum(p is None for p in places) / len(places),
    }


def _ecart_au_gagnant(c, lui):
    """Longueurs concédées au gagnant dans une course passée (galop)."""
    place = (lui.get("place") or {}).get("place")
    if place == 1:
        return 0.0
    if not place:
        return ECART_MAX
    devant = sorted((p for p in c.get("participants") or [] if p and (p.get("place") or {}).get("place")),
                    key=lambda p: p["place"]["place"])
    total = 0.0
    for p in devant:
        rang = p["place"]["place"]
        if 1 < rang <= place:
            e = longueurs((p.get("distanceAvecPrecedent") or {}).get("rawValue"))
            if e is None:
                return None
            total += e
    return min(total, ECART_MAX)


def _perf_features(courses, depart, distance, montant, trot):
    vide = {"repos": None, "rentree": 0.0, "classements": None, "vitesse": None,
            "classe": None, "ecart_distance": None, "ecart_gagnant": None}
    passees = sorted(
        (c for c in courses or [] if c and c.get("date") and c["date"] < depart - 3_600_000),
        key=lambda c: -c["date"],
    )
    if not passees:
        return vide
    repos = (depart - passees[0]["date"]) / 86_400_000
    scores, poids, reductions, ecarts = [], [], [], []
    for k, c in enumerate(passees[:5]):
        lui = next((p for p in c.get("participants") or [] if p and p.get("itsHim")), None)
        if not lui:
            continue
        place = lui.get("place") or {}
        nb = c.get("nbParticipants") or 0
        if place.get("place") and nb > 1:
            s = 1 - (place["place"] - 1) / (nb - 1)
        elif place.get("statusArrivee") == "NON_PLACE":
            s = 0.15
        else:
            s = 0.0
        scores.append(s)
        poids.append(0.8**k)
        if trot and lui.get("reductionKilometrique"):
            reductions.append(lui["reductionKilometrique"] / 1000)
        if not trot and k < 3:
            e = _ecart_au_gagnant(c, lui)
            if e is not None:
                ecarts.append(e)
    allocations = [c["allocation"] for c in passees[:3] if c.get("allocation")]
    distances = [c["distance"] for c in passees[:3] if c.get("distance")]
    return {
        "repos": math.log1p(repos),
        "rentree": 1.0 if repos > 60 else 0.0,
        "classements": sum(w * s for w, s in zip(poids, scores)) / sum(poids) if scores else None,
        # réduction km : plus petite = plus rapide, on inverse le signe
        "vitesse": -min(reductions) if reductions else None,
        "classe": math.log(np.mean(allocations) / montant) if allocations and montant else None,
        "ecart_distance": abs(np.mean(distances) - distance) / 1000 if distances and distance else None,
        "ecart_gagnant": float(np.mean(ecarts)) if ecarts else None,
    }


def _runner_features(p, courses, course, trot, hist: Historique, rivaux):
    distance = course.get("distance") or 0
    n = p.get("nombreCourses") or 0
    gains = p.get("gainsParticipant") or {}
    deferre = p.get("deferre") or ""
    d4 = deferre == "DEFERRE_ANTERIEURS_POSTERIEURS"
    hd = p.get("handicapDistance")
    f = {
        "taux_victoire": ((p.get("nombreVictoires") or 0) + PRIOR_VICTOIRE * 5) / (n + 5),
        "taux_place": ((p.get("nombrePlaces") or 0) + 0.3 * 5) / (n + 5),
        "gains_course": math.log1p((gains.get("gainsCarriere") or 0) / 100 / max(n, 1)),
        "gains_annee": math.log1p((gains.get("gainsAnneeEnCours") or 0) / 100),
        "inedit": 1.0 if (p.get("indicateurInedit") or n == 0) else 0.0,
        "age": p.get("age"),
        "femelle": 1.0 if p.get("sexe") == "FEMELLES" else 0.0,
        "deferre4": 1.0 if d4 else 0.0,
        "deferre2": 1.0 if ("DEFERR" in deferre and not d4) else 0.0,
        "oeilleres": 0.0 if (p.get("oeilleres") or "SANS_OEILLERES") == "SANS_OEILLERES" else 1.0,
        "avis": {"POSITIF": 1.0, "NEGATIF": -1.0}.get(p.get("avisEntraineur"), 0.0),
        "recul": (hd - distance) if (trot and hd and distance) else None,
        "poids": p["handicapPoids"] / 10 if (not trot and p.get("handicapPoids")) else None,
        "corde": p.get("placeCorde") if not trot else None,
        "valeur": p.get("handicapValeur"),
    }
    f.update(_musique_features(p.get("musique")))
    f.update(_perf_features(courses, course.get("heure_depart") or 0, distance,
                            course.get("montant") or 0, trot))
    f.update(hist.features(course, p, rivaux))
    return f


def _standardise(raw):
    X = raw.copy()
    for j in range(X.shape[1]):
        col = X[:, j]
        ok = ~np.isnan(col)
        moyenne = col[ok].mean() if ok.any() else 0.0
        col[~ok] = moyenne
        if _STANDARDISEE[j]:
            sd = col.std()
            col = np.clip((col - moyenne) / sd, -3, 3) if sd > 1e-9 else np.zeros_like(col)
        X[:, j] = col
    return X


def _course_features(course, n):
    texte = f"{course.get('libelle') or ''} {course.get('conditions') or ''}".upper()
    return [
        course.get("terrain") if course.get("terrain") is not None else np.nan,
        (course.get("distance") or 0) / 1000,
        n,
        DISCIPLINES.get(course.get("discipline"), np.nan),
        math.log1p(course.get("montant") or 0),
        1.0 if course.get("pays") == "FRA" else 0.0,
        1.0 if "HANDICAP" in texte else 0.0,
    ]


@dataclass
class Race:
    runners: list[dict]
    non_partants: list[dict]
    X: np.ndarray          # variables standardisées (n, d)
    raw: np.ndarray        # variables brutes (n, d), nan si inconnue
    cotes: np.ndarray      # cote directe (nan si inconnue)
    cotes_ref: np.ndarray  # cote de référence (matin)
    cotes_jeu: np.ndarray  # cote du pari du joueur (Internet si connue, sinon nationale)
    places: np.ndarray     # place à l'arrivée (0 si inconnue / non classé)
    course_feats: list     # caractéristiques de la course (COURSE_FEATURES)

    def matrice_lgbm(self) -> np.ndarray:
        """Entrée de LightGBM : variables standardisées + brutes + caractéristiques de la course.
        Le marché n'y figure pas : essayé, LightGBM se contentait de le recopier sans rien
        apporter. Il intervient ensuite, dans la fusion."""
        n = len(self.runners)
        return np.hstack([self.X, self.raw, np.tile(np.array(self.course_feats, dtype=float), (n, 1))])


def build_race(course: dict, participants: list[dict], perfs: dict | None,
               hist: Historique | None) -> Race | None:
    hist = hist or Historique()
    trot = course.get("groupe") == "TROT"
    historique = {p.get("numPmu"): p.get("coursesCourues") or []
                  for p in (perfs or {}).get("participants") or [] if p}
    partants = [p for p in sorted(participants or [], key=lambda x: x.get("numPmu") or 0)
                if p.get("statut") == "PARTANT"]
    ids = {p.get("idCheval") or p.get("nom") for p in partants}
    runners, rows = [], []
    non_partants = [{"num": p.get("numPmu"), "nom": p.get("nom")}
                    for p in participants or [] if p.get("statut") != "PARTANT"]
    for p in partants:
        num = p.get("numPmu")
        f = _runner_features(p, historique.get(num), course, trot, hist, ids)
        rows.append([f.get(n) for n in NAMES])
        runners.append({
            "num": num,
            "nom": p.get("nom"),
            "driver": p.get("driver"),
            "entraineur": p.get("entraineur"),
            "casaque": p.get("urlCasaque"),
            "musique": p.get("musique") or "",
            "age": p.get("age"),
            "sexe": p.get("sexe"),
            "deferre": p.get("deferre"),
            "oeilleres": p.get("oeilleres"),
            "poids": p.get("handicapPoids"),
            "corde": p.get("placeCorde"),
            "gains": ((p.get("gainsParticipant") or {}).get("gainsCarriere") or 0) / 100,
            "courses": p.get("nombreCourses") or 0,
            "victoires": p.get("nombreVictoires") or 0,
            "cote": _cote(p.get("dernierRapportDirect")),
            "cote_ref": _cote(p.get("dernierRapportReference")),
            "cote_web": float(p["coteWeb"]) if p.get("coteWeb") else None,
            "place": p.get("ordreArrivee"),
        })
    if len(runners) < 2:
        return None
    raw = np.array([[np.nan if v is None else float(v) for v in r] for r in rows], dtype=float)
    nan = float("nan")
    return Race(
        runners=runners,
        non_partants=non_partants,
        X=_standardise(raw),
        raw=raw,
        cotes=np.array([r["cote"] or nan for r in runners], dtype=float),
        cotes_ref=np.array([r["cote_ref"] or nan for r in runners], dtype=float),
        cotes_jeu=np.array([(r["cote_web"] if POOL_JOUEUR == "INTERNET" and r["cote_web"] else r["cote"]) or nan
                            for r in runners], dtype=float),
        places=np.array([r["place"] or 0 for r in runners], dtype=float),
        course_feats=_course_features(course, len(runners)),
    )


def _cote(rapport):
    r = (rapport or {}).get("rapport")
    return float(r) if r else None
