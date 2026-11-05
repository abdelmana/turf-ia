"""API web + diffusion temps réel."""
import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import date, timedelta

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles

from . import ingest
from .config import BANKROLL, EV_MIN, FRONTEND_DIR, GROUPES, KELLY_FRACTION, POOL_JOUEUR
from .caracteristiques import caracteristiques
from .features import LABELS
from .model import resume_figee
from .scheduler import Scheduler
from .service import Service

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

svc = Service()
scheduler = Scheduler(svc)
_taches: set[asyncio.Task] = set()


@asynccontextmanager
async def lifespan(_app):
    # résumés manquants des pronostics figés avant l'ajout de la colonne
    for s in svc.db.query("SELECT course_id, data FROM snapshots WHERE resume IS NULL"):
        svc.db.execute("UPDATE snapshots SET resume=? WHERE course_id=?",
                       (json.dumps(resume_figee(json.loads(s["data"]))), s["course_id"]))
    tache = asyncio.create_task(scheduler.run())
    yield
    tache.cancel()
    await svc.pmu.close()


app = FastAPI(title="Turf IA", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=FRONTEND_DIR), name="static")


def _lancer(coro):
    t = asyncio.create_task(coro)
    _taches.add(t)
    t.add_done_callback(_taches.discard)


@app.middleware("http")
async def sans_cache(request, call_next):
    """L'interface évolue souvent : le navigateur doit toujours revalider ses fichiers."""
    reponse = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/static/"):
        reponse.headers["Cache-Control"] = "no-cache"
    return reponse


@app.get("/")
def index():
    # version des fichiers dans l'URL : une mise à jour est chargée sans Ctrl + F5
    html = (FRONTEND_DIR / "index.html").read_text(encoding="utf-8")
    for nom in ("styles.css", "app.js"):
        version = int((FRONTEND_DIR / nom).stat().st_mtime)
        html = html.replace(f"/static/{nom}", f"/static/{nom}?v={version}")
    return HTMLResponse(html)


# Le pronostic de référence d'une course terminée est celui figé avant le départ (temps réel)
# ou, à défaut, celui produit hors échantillon pendant l'entraînement (test).
_SELECT_COURSES = (
    "SELECT c.*, p.resume, s.resume AS ref_figee, b.resume AS ref_test, "
    "(SELECT GROUP_CONCAT(nom, '|') FROM partants WHERE course_id=c.id) AS chevaux "
    "FROM courses c LEFT JOIN predictions p ON p.course_id=c.id "
    "LEFT JOIN snapshots s ON s.course_id=c.id LEFT JOIN backtests b ON b.course_id=c.id ")


def _reference(c):
    if c.get("ref_figee"):
        return {"source": "temps_reel", **json.loads(c["ref_figee"])}
    if c.get("ref_test"):
        return {"source": "test", **json.loads(c["ref_test"])}
    return None


def _course_publique(c, resume=None):
    return {
        "carac": caracteristiques(c),
        "reference": _reference(c),
        "chevaux": c.get("chevaux") or "",
        "id": c["id"], "date": c["date"], "reunion": c["reunion"], "course": c["course"],
        "hippodrome": c["hippodrome"], "pays": c["pays"], "libelle": c["libelle"],
        "discipline": c["discipline"], "specialite": c["specialite"], "groupe": c["groupe"],
        "distance": c["distance"], "montant": c["montant"], "heure_depart": c["heure_depart"],
        "statut": c["statut"], "categorie_statut": c["categorie_statut"],
        "nb_partants": c["nb_partants"], "corde": c["corde"],
        "arrivee": json.loads(c["arrivee"]) if c["arrivee"] else None,
        "finie": ingest.est_finie(c),
        "resume": json.loads(resume) if resume else None,
    }


@app.get("/api/programme")
async def programme(jour: str | None = None):
    d = date.fromisoformat(jour) if jour else date.today()
    sql = _SELECT_COURSES + "WHERE c.date=? ORDER BY c.reunion, c.course"
    rows = svc.db.query(sql, (d.isoformat(),))
    if not rows:
        await svc.refresh_programme(d)
        rows = svc.db.query(sql, (d.isoformat(),))
    reunions: dict[int, dict] = {}
    for r in rows:
        reu = reunions.setdefault(r["reunion"], {"num": r["reunion"], "hippodrome": r["hippodrome"],
                                                 "pays": r["pays"], "courses": []})
        reu["courses"].append(_course_publique(r, r["resume"]))
    return {"date": d.isoformat(), "reunions": list(reunions.values())}


@app.get("/api/prochaines")
def prochaines(limite: int = 10):
    now = ingest.now_ms()
    rows = svc.db.query(
        _SELECT_COURSES + "WHERE c.heure_depart>? AND c.arrivee IS NULL "
        "AND c.categorie_statut NOT IN ('ARRIVEE','ANNULEE') ORDER BY c.heure_depart LIMIT ?",
        (now - 120_000, limite))
    return [_course_publique(r, r["resume"]) for r in rows]


@app.get("/api/en_cours")
def en_cours():
    """Courses parties sans arrivée (3 dernières heures) et arrivées des 40 dernières minutes."""
    now = ingest.now_ms()
    rows = svc.db.query(
        _SELECT_COURSES + "WHERE c.heure_depart <= ? AND ((c.arrivee IS NULL "
        "AND c.categorie_statut NOT IN ('ARRIVEE','ANNULEE') AND c.heure_depart > ?) "
        "OR (c.arrivee IS NOT NULL AND c.heure_depart > ?)) ORDER BY c.heure_depart DESC",
        (now, now - 3 * 3_600_000, now - 40 * 60_000))
    return [_course_publique(r, r["resume"]) for r in rows]


@app.get("/api/resultats")
def resultats(debut: str, fin: str):
    """Courses terminées sur la période, avec le pronostic de référence et l'arrivée."""
    d1 = date.fromisoformat(fin)
    d0 = max(date.fromisoformat(debut), d1 - timedelta(days=62))
    periode = (d0.isoformat(), d1.isoformat())
    rows = svc.db.query(_SELECT_COURSES + "WHERE c.date BETWEEN ? AND ? AND c.arrivee IS NOT NULL "
                        "ORDER BY c.heure_depart DESC", periode)
    rapports: dict[str, dict] = {}
    for r in svc.db.query(
            "SELECT r.course_id, r.type, r.combinaison, r.dividende FROM rapports r JOIN courses c "
            "ON c.id=r.course_id WHERE c.date BETWEEN ? AND ? AND r.type IN ('SIMPLE_GAGNANT','SIMPLE_PLACE',"
            "'SIMPLE_GAGNANT_INTERNATIONAL','SIMPLE_PLACE_INTERNATIONAL','E_SIMPLE_GAGNANT','E_SIMPLE_PLACE')",
            periode):
        # le pari du joueur l'emporte (Internet pour l'application PMU), voir ingest.types_rapport
        type_ = r["type"].removeprefix("E_").removesuffix("_INTERNATIONAL")
        rang = ingest.types_rapport(type_).index(r["type"])
        par_type = rapports.setdefault(r["course_id"], {}).setdefault(type_, {})
        if rang >= par_type.get("_rang_" + r["combinaison"], -1):
            par_type[r["combinaison"]] = r["dividende"]
            par_type["_rang_" + r["combinaison"]] = rang
    noms: dict[str, dict] = {}
    for r in svc.db.query("SELECT p.course_id, p.num, p.nom FROM partants p JOIN courses c ON c.id=p.course_id "
                          "WHERE c.date BETWEEN ? AND ?", periode):
        noms.setdefault(r["course_id"], {})[r["num"]] = r["nom"]
    out = []
    for r in rows:
        c = _course_publique(r)
        arrivee = [x[0] if isinstance(x, list) else x for x in c["arrivee"] or []]
        ref = c["reference"]
        utiles = set(arrivee[:5]) | set((ref or {}).get("pronostic", [])[:5])
        rap = rapports.get(r["id"], {})
        out.append({
            **{k: c[k] for k in ("id", "date", "reunion", "course", "hippodrome", "pays", "libelle",
                                 "discipline", "groupe", "distance", "nb_partants", "heure_depart")},
            "arrivee": arrivee[:5],
            "reference": ref,
            "rapport_gagnant": rap.get("SIMPLE_GAGNANT", {}).get(str(arrivee[0])) if arrivee else None,
            "rapports_place": {k: v for k, v in rap.get("SIMPLE_PLACE", {}).items() if not k.startswith("_")},
            "noms": {n: nom for n, nom in noms.get(r["id"], {}).items() if n in utiles},
        })
    return out


@app.get("/api/course/{cid}")
async def course(cid: str):
    c = svc.course(cid)
    if not c:
        d, _, _ = ingest.parse_id(cid)
        await svc.refresh_programme(d)
        c = svc.course(cid)
        if not c:
            raise HTTPException(404, "Course inconnue")
    pred = svc.prediction(cid)
    if pred is None:
        if svc.db.has_raw(cid, "participants"):
            pred = svc.compute_prediction(cid)
        else:
            pred = await svc.refresh_course(cid)
        c = svc.course(cid)
    elif any("criteres" not in h for h in pred["partants"]):
        pred = svc.completer_criteres(cid, pred)
    historique: dict[int, list] = {}
    for r in svc.db.query("SELECT num, ts, cote FROM cotes WHERE course_id=? ORDER BY ts", (cid,)):
        historique.setdefault(r["num"], []).append([r["ts"], r["cote"]])
    snap = svc.db.one("SELECT ts, data FROM snapshots WHERE course_id=?", (cid,))
    places = {r["num"]: r["place"] for r in svc.db.query(
        "SELECT num, place FROM partants WHERE course_id=?", (cid,))}
    return {
        "course": {**_course_publique(c), "conditions": c["conditions"]},
        "prediction": pred,
        "cotes": historique,
        "places": places,
        "figee": json.loads(snap["data"]) if snap else None,
        "rapports": svc.db.query("SELECT type, combinaison, dividende FROM rapports WHERE course_id=? "
                                 "ORDER BY type, dividende DESC", (cid,)),
        "paris": svc.db.query("SELECT * FROM paris WHERE course_id=?", (cid,)),
    }


@app.post("/api/course/{cid}/refresh")
async def course_refresh(cid: str):
    pred = await svc.refresh_course(cid, perfs=True)
    return {"ok": pred is not None}


@app.get("/api/performance")
def performance():
    paris = svc.db.query("SELECT p.*, c.date, c.hippodrome, c.libelle, c.heure_depart FROM paris p "
                         "JOIN courses c ON c.id=p.course_id ORDER BY p.ts")
    bilan = {}
    for t in ("FAVORI_IA", "VALUE", "FAVORI_IA_PLACE", "VALUE_PLACE", "VALUE_V1", "VALUE_PLACE_V1"):
        sel = [p for p in paris if p["type"] == t and p["statut"] != "EN_COURS"]
        mises = sum(p["mise"] for p in sel)
        retour = sum(p["retour"] or 0 for p in sel)
        cumul, courbe = 0.0, []
        for p in sel:
            cumul += (p["retour"] or 0) - p["mise"]
            courbe.append([p["heure_depart"], round(cumul, 2)])
        par_groupe = {}
        for g in GROUPES:
            sg = [p for p in sel if p["groupe"] == g]
            m = sum(p["mise"] for p in sg)
            par_groupe[g] = {"paris": len(sg), "gagnes": sum(p["statut"] == "GAGNE" for p in sg),
                             "roi": round((sum(p["retour"] or 0 for p in sg) - m) / m, 4) if m else None}
        bilan[t] = {
            "paris": len(sel), "en_cours": sum(p["type"] == t and p["statut"] == "EN_COURS" for p in paris),
            "gagnes": sum(p["statut"] == "GAGNE" for p in sel),
            "mises": round(mises, 2), "retour": round(retour, 2),
            "benefice": round(retour - mises, 2),
            "roi": round((retour - mises) / mises, 4) if mises else None,
            "courbe": courbe, "par_groupe": par_groupe,
        }

    # Qualité des pronostics figés (avant départ) confrontés à l'arrivée
    snaps = svc.db.query("SELECT s.course_id, s.data, c.arrivee FROM snapshots s JOIN courses c "
                         "ON c.id=s.course_id WHERE c.arrivee IS NOT NULL")
    n = top1 = top3 = 0
    bins = [0, 0.05, 0.1, 0.15, 0.2, 0.3, 0.4, 0.6, 1.0001]
    calib = [[0, 0.0, 0] for _ in bins[:-1]]
    for s in snaps:
        pred = json.loads(s["data"])
        arrivee = [x[0] if isinstance(x, list) else x for x in json.loads(s["arrivee"])]
        if not arrivee:
            continue
        n += 1
        top1 += pred["pronostic"][0] == arrivee[0]
        top3 += pred["pronostic"][0] in arrivee[:3]
        for p in pred["partants"]:
            for k, (a, b) in enumerate(zip(bins[:-1], bins[1:])):
                if a <= p["p_final"] < b:
                    calib[k][0] += 1
                    calib[k][1] += p["p_final"]
                    calib[k][2] += p["num"] == arrivee[0]
    return {
        "bankroll": BANKROLL, "kelly": KELLY_FRACTION, "ev_min": EV_MIN, "pool": POOL_JOUEUR,
        "bilan": bilan,
        "pronostics": {"courses": n, "top1": round(top1 / n, 4) if n else None,
                       "top3": round(top3 / n, 4) if n else None},
        "calibration": [{"de": a, "a": min(b, 1), "n": c[0], "predit": round(c[1] / c[0], 4),
                         "observe": round(c[2] / c[0], 4)}
                        for (a, b), c in zip(zip(bins[:-1], bins[1:]), calib) if c[0]],
        "derniers": [p for p in reversed(paris)][:50],
    }


@app.get("/api/modeles")
def modeles():
    out = {}
    for g, m in svc.models.all().items():
        nb = svc.db.one("SELECT COUNT(*) AS n FROM courses c JOIN raw r ON r.course_id=c.id "
                        "AND r.kind='participants' WHERE c.groupe=? AND c.arrivee IS NOT NULL", (g,))["n"]
        poids = sorted(({"code": k, "label": LABELS.get(k, k), "poids": v}
                        for k, v in m["weights"].items()), key=lambda x: -abs(x["poids"]))
        out[g] = {"entraine": m.get("entraine", False), "date": m.get("date"),
                  "alpha": m["alpha"], "alpha2": m.get("alpha2", 0.0), "beta": m["beta"], "gamma": m["gamma"],
                  "lambda2": m.get("lambda2", 1.0), "lambda3": m.get("lambda3", 1.0),
                  "lgbm": bool(m.get("lgbm")), "lgbm_arbres": m.get("lgbm_arbres"),
                  "importance_lgbm": m.get("importance_lgbm") or [], "segments": m.get("segments") or [],
                  "historique": m.get("historique") or [],
                  "periode": m.get("periode"), "metriques": m.get("metriques"),
                  "poids": poids, "courses_en_base": nb}
    return out


@app.get("/api/jobs")
def jobs():
    return svc.jobs


@app.post("/api/jobs/historique")
async def lancer_historique(jours: int = 90):
    if svc.job_actif("historique"):
        raise HTTPException(409, "Récupération déjà en cours")
    _lancer(svc.historique(max(1, min(jours, 730))))
    return {"ok": True}


@app.post("/api/jobs/entrainement")
async def lancer_entrainement():
    if svc.job_actif("entrainement"):
        raise HTTPException(409, "Entraînement déjà en cours")
    _lancer(svc.entrainement())
    return {"ok": True}


@app.websocket("/ws")
async def ws(websocket: WebSocket):
    await websocket.accept()
    svc.hub.clients.add(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        pass
    finally:
        svc.hub.clients.discard(websocket)
