"""Caractéristiques lisibles d'une course : pays, type, classe, départ, âge, sexe, piste, météo."""
from __future__ import annotations

import json
import re

PAYS = {
    "FRA": "France", "GBR": "Grande-Bretagne", "IRL": "Irlande", "SWE": "Suède", "NOR": "Norvège",
    "DNK": "Danemark", "FIN": "Finlande", "DEU": "Allemagne", "ITA": "Italie", "AUT": "Autriche",
    "BEL": "Belgique", "NLD": "Pays-Bas", "CHE": "Suisse", "ESP": "Espagne", "HKG": "Hong Kong",
    "JPN": "Japon", "SGP": "Singapour", "AUS": "Australie", "NZL": "Nouvelle-Zélande", "USA": "États-Unis",
    "CAN": "Canada", "ARG": "Argentine", "CHL": "Chili", "URY": "Uruguay", "BRA": "Brésil", "ZAF": "Afrique du Sud",
    "ARE": "Émirats arabes unis", "MAR": "Maroc", "QAT": "Qatar", "SAU": "Arabie saoudite", "TUR": "Turquie",
    "CZE": "Tchéquie", "POL": "Pologne", "HUN": "Hongrie", "MLT": "Malte", "MUS": "Maurice", "KOR": "Corée du Sud",
}

CATEGORIES = {
    "COURSE_A_CONDITIONS": "Course à conditions", "A_RECLAMER": "À réclamer", "HANDICAP": "Handicap",
    "HANDICAP_DIVISE": "Handicap divisé", "HANDICAP_DE_CATEGORIE": "Handicap de catégorie",
    "HANDICAP_CATEGORIE_DIVISE": "Handicap de catégorie divisé", "EUROPEENNE_AUTOSTART": "Européenne autostart",
    "APPRENTIS_LADS_JOCKEYS": "Apprentis / lads-jockeys", "AMATEURS": "Amateurs", "AUTOSTART": "Autostart",
    "GROUPE_I": "Groupe I", "GROUPE_II": "Groupe II", "GROUPE_III": "Groupe III", "LISTED": "Listed",
}
SEXES = {"TOUS_CHEVAUX": "Tous chevaux", "FEMELLES": "Femelles", "MALES_ET_HONGRES": "Mâles et hongres",
         "MALES": "Mâles", "HONGRES": "Hongres", "ENTIERS": "Entiers"}
DISCIPLINES = {"ATTELE": "Trot attelé", "MONTE": "Trot monté", "PLAT": "Plat", "HAIE": "Haies",
               "STEEPLECHASE": "Steeple-chase", "CROSS": "Cross-country"}


def _libelle(code, table):
    if not code or code == "INCONNU":
        return None
    return table.get(code) or code.replace("_", " ").capitalize()


def caracteristiques(c: dict) -> dict:
    """c : ligne de la table courses."""
    texte = c.get("conditions") or ""
    t = texte.upper()
    depart = None
    if "AUTOSTART" in t:
        depart = "Autostart"
    elif c.get("groupe") == "TROT":
        depart = "Volté"
    # la classe se lit dans l'en-tête, avant l'allocation : la suite peut citer d'autres
    # épreuves (« n'ayant pas été classés … d'une épreuve de Groupe I »)
    entete = re.split(r"\d{1,3}\.\d{3}", t, maxsplit=1)[0]
    classe = None
    m = re.search(r"\bCOURSE\s+([A-H])\b", entete)
    if m and c.get("groupe") == "TROT":
        classe = f"Course {m.group(1)}"
    m = re.search(r"\b(?:GROUPE|GR\.)\s*(III|II|I|3|2|1)\b", entete)
    if m:
        classe = f"Groupe {({'1': 'I', '2': 'II', '3': 'III'}).get(m.group(1), m.group(1))}"
    elif "LISTED" in entete:
        classe = "Listed"
    age = None
    m = re.search(r"(\d+)\s*(?:À|A|ET)\s*(\d+)\s*ANS", t) or re.search(r"(\d+)\s*ANS(\s*ET\s*AU-DESSUS)?", t)
    if m:
        age = (f"{m.group(1)} à {m.group(2)} ans" if m.lastindex == 2 and m.group(2) and m.group(2).isdigit()
               else f"{m.group(1)} ans{' et +' if m.lastindex == 2 and m.group(2) else ''}")
    meteo = json.loads(c["meteo"]) if c.get("meteo") else None
    pays = c.get("pays")
    return {
        "france": pays == "FRA",
        "pays_nom": PAYS.get(pays, pays or "?"),
        "discipline_nom": DISCIPLINES.get(c.get("discipline"), c.get("discipline")),
        "categorie": _libelle(c.get("categorie"), CATEGORIES),
        "classe": classe,
        "europeenne": "EUROPÉENNE" in t or "EUROPEENNE" in t,
        "depart": depart,
        "age": age,
        "sexe": _libelle(c.get("condition_sexe"), SEXES),
        "parcours": (c.get("parcours") or "").strip().capitalize() or None,
        "piste": ("Sable fibré (PSF)" if "SABLE" in (c.get("parcours") or "").upper()
                  or "PSF" in (c.get("terrain_lib") or "").upper()
                  else _libelle(c.get("type_piste"), {"GAZON": "Gazon", "HERBE": "Herbe", "SABLE": "Sable"})),
        "terrain": c.get("terrain_lib"), "penetrometre": c.get("terrain"),
        "meteo": meteo, "quinte": bool(c.get("quinte")), "premier_prix": c.get("montant_1er"),
        "paris": json.loads(c["paris"]) if c.get("paris") else [],
    }
