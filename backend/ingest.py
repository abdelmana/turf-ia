"""Enregistrement des réponses PMU dans la base."""
import json
import time
from datetime import date, datetime


def now_ms() -> int:
    return int(time.time() * 1000)


def course_id(d: date, r: int, c: int) -> str:
    return f"{d:%Y%m%d}-R{r}-C{c}"


def parse_id(cid: str) -> tuple[date, int, int]:
    d, r, c = cid.split("-")
    return datetime.strptime(d, "%Y%m%d").date(), int(r[1:]), int(c[1:])


def groupe_de(discipline: str | None, specialite: str | None) -> str:
    if discipline in ("ATTELE", "MONTE") or "TROT" in (specialite or ""):
        return "TROT"
    if discipline == "PLAT":
        return "PLAT"
    return "OBSTACLE"


FINIS = ("ARRIVEE", "ANNULEE")


def est_finie(c: dict) -> bool:
    return bool(c.get("arrivee")) or c.get("categorie_statut") in FINIS


_UPSERT_COURSE = """
INSERT INTO courses(id, date, reunion, course, hippodrome, pays, discipline, specialite, groupe,
    distance, montant, heure_depart, libelle, conditions, corde, statut, categorie_statut,
    nb_partants, arrivee, rapports_dispo, updated_at, terrain, terrain_lib,
    categorie, condition_sexe, parcours, type_piste, quinte, meteo, montant_1er, paris)
VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
ON CONFLICT(id) DO UPDATE SET
    hippodrome=excluded.hippodrome, pays=excluded.pays, discipline=excluded.discipline,
    specialite=excluded.specialite, groupe=excluded.groupe, distance=excluded.distance,
    montant=excluded.montant, heure_depart=excluded.heure_depart, libelle=excluded.libelle,
    conditions=excluded.conditions, corde=excluded.corde, statut=excluded.statut,
    categorie_statut=excluded.categorie_statut, nb_partants=excluded.nb_partants,
    arrivee=excluded.arrivee, rapports_dispo=excluded.rapports_dispo,
    updated_at=excluded.updated_at,
    terrain=COALESCE(excluded.terrain, courses.terrain),
    terrain_lib=COALESCE(excluded.terrain_lib, courses.terrain_lib),
    categorie=excluded.categorie, condition_sexe=excluded.condition_sexe, parcours=excluded.parcours,
    type_piste=excluded.type_piste, quinte=excluded.quinte, meteo=COALESCE(excluded.meteo, courses.meteo),
    montant_1er=excluded.montant_1er, paris=COALESCE(excluded.paris, courses.paris)
"""


def _penetrometre(c):
    pen = c.get("penetrometre") or {}
    try:
        valeur = float(str(pen.get("valeurMesure")).replace(",", "."))
    except ValueError:
        valeur = None
    return valeur, pen.get("intitule")


def upsert_programme(db, d: date, programme: dict) -> list[str]:
    rows, ids = [], []
    ts = now_ms()
    for reu in programme.get("reunions") or []:
        pays = (reu.get("pays") or {}).get("code")
        hippo_reu = (reu.get("hippodrome") or {}).get("libelleCourt")
        m = reu.get("meteo") or {}
        meteo = json.dumps({"temperature": m.get("temperature"), "ciel": m.get("nebulositeLibelleCourt"),
                            "vent": m.get("forceVent"), "direction": m.get("directionVent")},
                           ensure_ascii=False) if m else None
        for c in reu.get("courses") or []:
            cid = course_id(d, c["numReunion"], c["numOrdre"])
            arrivee = c.get("ordreArrivee")
            ids.append(cid)
            rows.append((
                cid, d.isoformat(), c["numReunion"], c["numOrdre"],
                (c.get("hippodrome") or {}).get("libelleCourt") or hippo_reu, pays,
                c.get("discipline"), c.get("specialite"),
                groupe_de(c.get("discipline"), c.get("specialite")),
                c.get("distance"), c.get("montantPrix"), c.get("heureDepart"),
                c.get("libelle"), c.get("conditions"), c.get("corde"),
                c.get("statut"), c.get("categorieStatut"), c.get("nombreDeclaresPartants"),
                json.dumps(arrivee) if arrivee else None,
                1 if c.get("rapportsDefinitifsDisponibles") else 0, ts, *_penetrometre(c),
                c.get("categorieParticularite"), c.get("conditionSexe"), c.get("parcours"), c.get("typePiste"),
                1 if any("QUINTE" in (x.get("typePari") or "") for x in c.get("paris") or []) else 0,
                meteo, c.get("montantOffert1er"),
                json.dumps(sorted({x.get("typePari") for x in c.get("paris") or [] if x.get("typePari")}))
                if c.get("paris") else None,
            ))
    if rows:
        db.executemany(_UPSERT_COURSE, rows)
    return ids


def _cote(rapport):
    r = (rapport or {}).get("rapport")
    return float(r) if r else None


def store_participants(db, cid: str, payload: dict):
    ts = now_ms()
    db.put_raw(cid, "participants", payload, ts)
    dernieres = {r["num"]: r["cote"] for r in db.query(
        "SELECT num, cote FROM cotes c WHERE course_id=? AND ts=(SELECT MAX(ts) FROM cotes "
        "WHERE course_id=c.course_id AND num=c.num)", (cid,))}
    dernieres_web = {r["num"]: r["cote"] for r in db.query(
        "SELECT num, cote FROM cotes_web c WHERE course_id=? AND ts=(SELECT MAX(ts) FROM cotes_web "
        "WHERE course_id=c.course_id AND num=c.num)", (cid,))}
    partants, cotes, cotes_web = [], [], []
    for p in payload.get("participants") or []:
        num = p.get("numPmu")
        cote = _cote(p.get("dernierRapportDirect"))
        partants.append((cid, num, p.get("nom"), p.get("statut"), p.get("driver"),
                         p.get("entraineur"), cote, _cote(p.get("dernierRapportReference")),
                         p.get("ordreArrivee"), p.get("idCheval") or p.get("nom"), p.get("deferre")))
        if cote and dernieres.get(num) != cote and p.get("statut") == "PARTANT":
            cotes.append((cid, num, ts, cote))
        web = p.get("coteWeb")
        if web and dernieres_web.get(num) != web and p.get("statut") == "PARTANT":
            cotes_web.append((cid, num, ts, float(web)))
    db.executemany(
        "INSERT INTO partants(course_id, num, nom, statut, driver, entraineur, cote, cote_ref, place, "
        "id_cheval, deferre) VALUES (?,?,?,?,?,?,?,?,?,?,?) ON CONFLICT(course_id, num) DO UPDATE SET "
        "nom=excluded.nom, statut=excluded.statut, driver=excluded.driver, entraineur=excluded.entraineur, "
        "cote=excluded.cote, cote_ref=excluded.cote_ref, place=excluded.place, "
        "id_cheval=excluded.id_cheval, deferre=excluded.deferre", partants)
    if cotes:
        db.executemany("INSERT INTO cotes(course_id, num, ts, cote) VALUES (?,?,?,?)", cotes)
    if cotes_web:
        db.executemany("INSERT INTO cotes_web(course_id, num, ts, cote) VALUES (?,?,?,?)", cotes_web)


def store_rapports(db, cid: str, rapports: list | None):
    rows = []
    for r in rapports or []:
        for x in r.get("rapports") or []:
            div = x.get("dividendePourUnEuro")
            if div is None:
                continue
            rows.append((cid, r.get("typePari"), str(x.get("combinaison")), div / 100))
    if rows:
        db.executemany(
            "INSERT OR REPLACE INTO rapports(course_id, type, combinaison, dividende) VALUES (?,?,?,?)",
            rows)
    return len(rows)


def types_rapport(type_pari: str) -> list[str]:
    """Du moins prioritaire au plus prioritaire. Le pari du joueur (POOL_JOUEUR) passe en dernier,
    donc l'emporte : Internet pour l'application PMU."""
    from .config import POOL_JOUEUR
    if POOL_JOUEUR == "INTERNET":
        return [f"{type_pari}_INTERNATIONAL", type_pari, f"E_{type_pari}"]
    return [f"E_{type_pari}", f"{type_pari}_INTERNATIONAL", type_pari]


def pool_place(enjeux: dict | None) -> dict | None:
    """Masse simple placé du pari du joueur (Internet si disponible), formats ancien et nouveau."""
    from .config import POOL_JOUEUR
    if not enjeux:
        return None
    if "place" in enjeux:  # ancien format (une seule masse)
        return enjeux["place"]
    ordre = ("internet", "national") if POOL_JOUEUR == "INTERNET" else ("national", "internet")
    for pool in ordre:
        if (enjeux.get(pool) or {}).get("place"):
            return enjeux[pool]["place"]
    return None


def prelevement_place(pool: dict, pays: str | None) -> float:
    from .config import PRELEVEMENT_PLACE
    if pays != "FRA":
        return PRELEVEMENT_PLACE["ETRANGER"]
    return PRELEVEMENT_PLACE["INTERNET_FRA" if (pool.get("type") or "").startswith("E_") else "NATIONAL_FRA"]


def dividendes(db, cid: str, type_pari: str) -> dict[int, float]:
    """num -> rapport pour 1 € : pari national, sinon international, sinon Internet (courses étrangères)."""
    types = types_rapport(type_pari)
    rows = db.query("SELECT type, combinaison, dividende FROM rapports WHERE course_id=? AND type IN (?, ?, ?)",
                    (cid, *types))
    out = {}
    for t in types:  # le type le plus prioritaire écrase les autres
        for r in rows:
            if r["type"] == t:
                try:
                    out[int(r["combinaison"])] = r["dividende"]
                except ValueError:
                    pass
    return out


def gagnants(db, cid: str) -> dict[int, float]:
    return dividendes(db, cid, "SIMPLE_GAGNANT")


def places(db, cid: str) -> dict[int, float]:
    return dividendes(db, cid, "SIMPLE_PLACE")
