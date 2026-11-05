"""Mémoire des courses passées, alimentée uniquement avec des courses antérieures au jour prédit.

Sert à calculer : réussite des jockeys / drivers et entraîneurs (globale et sur 30 jours),
couple cheval–driver, spécialisation du cheval (hippodrome, distance, discipline, terrain),
confrontations directes avec les adversaires du jour et changement de ferrure.
Les chevaux de plat et d'obstacle se croisent : on partage une mémoire « GALOP ».
"""
from __future__ import annotations

import math
import re
from collections import defaultdict
from datetime import date

PRIOR = 0.10
D4 = "DEFERRE_ANTERIEURS_POSTERIEURS"
GROUPES_FAMILLE = {"TROT": ("TROT",), "GALOP": ("PLAT", "OBSTACLE")}


def famille(groupe: str) -> str:
    return "TROT" if groupe == "TROT" else "GALOP"


def score_place(place, nb) -> float:
    if place and nb and nb > 1 and place <= nb:
        return 1 - (place - 1) / (nb - 1)
    return 0.0


CLASSES_TROT = {l: i for i, l in enumerate("ABCDEFGH", start=1)}       # A = plus haut niveau
CLASSES_GALOP = {"GROUPE I": 1, "GROUPE II": 2, "GROUPE III": 3, "LISTED": 4}


def attributs(course: dict) -> tuple:
    """(départ autostart ?, piste en sable fibré ?, rang de classe) d'après les conditions de course."""
    t = (course.get("conditions") or "").upper()
    entete = re.split(r"\d{1,3}\.\d{3}", t, maxsplit=1)[0]
    autostart = None
    classe = None
    if course.get("groupe") == "TROT":
        autostart = 1.0 if "AUTOSTART" in t else 0.0
        m = re.search(r"\bCOURSE\s+([A-H])\b", entete)
        classe = CLASSES_TROT.get(m.group(1)) if m else None
    else:
        m = re.search(r"\bGROUPE\s+(III|II|I)\b", entete)
        classe = CLASSES_GALOP[f"GROUPE {m.group(1)}"] if m else (4 if "LISTED" in entete else None)
    psf = 1.0 if ("SABLE" in (course.get("parcours") or "").upper()
                  or "PSF" in (course.get("terrain_lib") or "").upper()) else 0.0
    return autostart, psf, classe


def classe_terrain(t):
    """Pénétromètre : < 3,2 bon / léger, 3,2–3,8 souple, > 3,8 lourd."""
    if t is None:
        return None
    return 0 if t < 3.2 else 1 if t < 3.8 else 2


class Historique:
    def __init__(self):
        self.personnes = {"driver": {}, "entraineur": {}}      # nom -> [courses, victoires]
        self.par_jour = {"driver": {}, "entraineur": {}}       # nom -> {jour: [courses, victoires]}
        # cheval -> [(course_id, jour, hippodrome, distance, discipline, classe terrain, score, deferre)]
        self.chevaux: dict[str, list] = defaultdict(list)
        self.couples: dict[tuple, list] = {}                   # (cheval, driver) -> [courses, victoires]
        self.arrivees: dict[str, dict] = {}                    # course_id -> {cheval: place}

    # -------------------------------------------------------------- alimentation
    def ajouter(self, course: dict, partants: list[dict]):
        jour = date.fromisoformat(course["date"]).toordinal()
        nb = len(partants)
        tclass = classe_terrain(course.get("terrain"))
        autostart, psf, classe = attributs(course)
        arrivee = {}
        for p in partants:
            place = p.get("place") or 0
            gagne = 1 if place == 1 else 0
            for cle in ("driver", "entraineur"):
                nom = p.get(cle)
                if not nom:
                    continue
                s = self.personnes[cle].setdefault(nom, [0, 0])
                s[0] += 1
                s[1] += gagne
                d = self.par_jour[cle].setdefault(nom, {}).setdefault(jour, [0, 0])
                d[0] += 1
                d[1] += gagne
            ch = p.get("id_cheval")
            if not ch:
                continue
            arrivee[ch] = place or 99
            self.chevaux[ch].append((course["id"], jour, course.get("hippodrome"), course.get("distance") or 0,
                                     course.get("discipline"), tclass, score_place(place, nb), p.get("deferre"),
                                     autostart, psf, classe, p.get("entraineur")))
            if p.get("driver"):
                c = self.couples.setdefault((ch, p["driver"]), [0, 0])
                c[0] += 1
                c[1] += gagne
        self.arrivees[course["id"]] = arrivee

    # -------------------------------------------------------------- requêtes
    def taux(self, cle, nom, k=20):
        n, v = self.personnes[cle].get(nom, (0, 0))
        return (v + PRIOR * k) / (n + k)

    def taux_recent(self, cle, nom, jour, jours=30, k=8):
        d = self.par_jour[cle].get(nom)
        n = v = 0
        if d:
            for x in range(jour - jours, jour):
                e = d.get(x)
                if e:
                    n += e[0]
                    v += e[1]
        return (v + PRIOR * k) / (n + k)

    def features(self, course: dict, p: dict, rivaux: set) -> dict:
        ch = p.get("idCheval") or p.get("nom")
        jour = date.fromisoformat(course["date"]).toordinal()
        passe = self.chevaux.get(ch) or []
        f = {
            "jockey": self.taux("driver", p.get("driver")),
            "entraineur": self.taux("entraineur", p.get("entraineur")),
            "jockey_30j": self.taux_recent("driver", p.get("driver"), jour),
            "entraineur_30j": self.taux_recent("entraineur", p.get("entraineur"), jour),
            "couple": None, "spec_hippo": None, "spec_distance": None, "spec_discipline": None,
            "terrain_aptitude": None, "confrontations": None,
            "deferre4_nouveau": 0.0, "courses_base": math.log1p(len(passe)),
            "spec_depart": None, "spec_piste": None, "classe_evol": None, "chgt_entraineur": 0.0,
        }
        n, v = self.couples.get((ch, p.get("driver")), (0, 0))
        f["couple"] = (v + PRIOR * 3) / (n + 3)
        if not passe:
            return f
        moyenne = sum(x[6] for x in passe) / len(passe)

        def aptitude(filtre):
            # écart entre sa réussite dans ces conditions (rétrécie vers sa moyenne) et sa moyenne
            sel = [x[6] for x in passe if filtre(x)]
            return (sum(sel) + moyenne * 2) / (len(sel) + 2) - moyenne

        distance = course.get("distance") or 0
        f["spec_hippo"] = aptitude(lambda x: x[2] == course.get("hippodrome"))
        f["spec_distance"] = aptitude(lambda x: abs(x[3] - distance) <= 200)
        f["spec_discipline"] = aptitude(lambda x: x[4] == course.get("discipline"))
        tclass = classe_terrain(course.get("terrain"))
        if tclass is not None:
            f["terrain_aptitude"] = aptitude(lambda x: x[5] == tclass)
        if p.get("deferre") == D4 and passe[-1][7] != D4:
            f["deferre4_nouveau"] = 1.0
        autostart, psf, classe = attributs(course)
        if autostart is not None:
            f["spec_depart"] = aptitude(lambda x: x[8] == autostart)
        if course.get("groupe") != "TROT":
            f["spec_piste"] = aptitude(lambda x: x[9] == psf)
        classes = [x[10] for x in passe[-3:] if x[10] is not None]
        if classe is not None and classes:
            f["classe_evol"] = classe - sum(classes) / len(classes)   # > 0 : course de niveau plus faible
        if passe[-1][11] and p.get("entraineur") and passe[-1][11] != p.get("entraineur"):
            f["chgt_entraineur"] = 1.0

        pour = contre = 0
        for x in passe[-30:]:
            arrivee = self.arrivees.get(x[0]) or {}
            moi = arrivee.get(ch, 99)
            for autre, place in arrivee.items():
                if autre != ch and autre in rivaux:
                    pour += moi < place
                    contre += moi > place
        f["confrontations"] = (pour - contre) / (pour + contre + 3)
        return f


def historique_depuis_db(db, groupe: str, avant: str) -> Historique:
    """Historique de toutes les courses terminées de la famille, strictement avant le jour `avant`."""
    groupes = GROUPES_FAMILLE[famille(groupe)]
    marques = ",".join("?" * len(groupes))
    courses = db.query(
        f"SELECT id, date, hippodrome, distance, discipline, terrain, terrain_lib, parcours, conditions, groupe "
        f"FROM courses WHERE groupe IN ({marques}) "
        "AND date < ? AND arrivee IS NOT NULL ORDER BY heure_depart", (*groupes, avant))
    par_course = defaultdict(list)
    for r in db.query(
            f"SELECT p.course_id, p.id_cheval, p.driver, p.entraineur, p.place, p.deferre FROM partants p "
            f"JOIN courses c ON c.id=p.course_id WHERE c.groupe IN ({marques}) AND c.date < ? "
            "AND c.arrivee IS NOT NULL AND p.statut='PARTANT'", (*groupes, avant)):
        par_course[r["course_id"]].append(r)
    h = Historique()
    for c in courses:
        h.ajouter(c, par_course.get(c["id"], []))
    return h
