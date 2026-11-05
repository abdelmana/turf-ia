"""Orchestration : collecte, prédiction, paris simulés, résultats, tâches de fond."""
from __future__ import annotations

import asyncio
import json
import logging
import os
import subprocess
import sys
import threading
import time
from datetime import date, timedelta

from fastapi import WebSocket

from . import ingest
from .config import GROUPES, ROOT
from .db import DB
from .contexte import famille, historique_depuis_db
from .features import build_race
from .model import ModelStore, predict, resume, resume_figee
from .pmu import PMUClient

log = logging.getLogger("service")


class Hub:
    """Diffusion des événements temps réel vers les navigateurs connectés."""

    def __init__(self):
        self.clients: set[WebSocket] = set()

    async def broadcast(self, msg: dict):
        data = json.dumps(msg, ensure_ascii=False)
        for ws in list(self.clients):
            try:
                await ws.send_text(data)
            except Exception:
                self.clients.discard(ws)


class Service:
    def __init__(self):
        self.db = DB()
        self.pmu = PMUClient()
        self.models = ModelStore()
        self.hub = Hub()
        self.jobs: dict[str, dict] = {}
        self._hist: dict[tuple[str, str], object] = {}
        self._hist_lock = threading.Lock()

    # ------------------------------------------------------------ lecture
    def course(self, cid) -> dict | None:
        return self.db.one("SELECT * FROM courses WHERE id=?", (cid,))

    def historique_pour(self, groupe: str, jour: str):
        """Mémoire des courses antérieures au jour (une construction par famille et par jour).
        Le verrou évite que des dizaines de rafraîchissements simultanés la construisent chacun."""
        cle = (famille(groupe), jour)
        with self._hist_lock:
            if cle not in self._hist:
                if len(self._hist) > 6:
                    self._hist.clear()
                self._hist[cle] = historique_depuis_db(self.db, groupe, jour)
            return self._hist[cle]

    def compute_prediction(self, cid) -> dict | None:
        c = self.course(cid)
        parts = self.db.get_raw(cid, "participants")
        if not c or not parts:
            return None
        race = build_race(c, parts.get("participants"), self.db.get_raw(cid, "perfs"),
                          self.historique_pour(c["groupe"], c["date"]))
        if race is None:
            return None
        model = self.models.pour_course(c)
        pred = predict(model, race, c, self.models.booster(model), self.db.get_raw(cid, "enjeux"))
        pred["retrospectif"] = ingest.est_finie(c)
        self.db.execute(
            "INSERT OR REPLACE INTO predictions(course_id, ts, resume, data) VALUES (?,?,?,?)",
            (cid, pred["ts"], json.dumps(resume(pred), ensure_ascii=False),
             json.dumps(pred, ensure_ascii=False)))
        return pred

    def completer_criteres(self, cid, pred: dict) -> dict:
        """Ajoute les critères de filtrage à un pronostic plus ancien, sans toucher au pronostic lui-même
        (un pronostic d'avant-course doit rester celui d'avant-course)."""
        c = self.course(cid)
        parts = self.db.get_raw(cid, "participants")
        if not c or not parts:
            return pred
        race = build_race(c, parts.get("participants"), self.db.get_raw(cid, "perfs"),
                          self.historique_pour(c["groupe"], c["date"]))
        if race is None:
            return pred
        model = self.models.pour_course(c)
        neuf = {h["num"]: h for h in predict(model, race, c, self.models.booster(model))["partants"]}
        for h in pred["partants"]:
            if h["num"] in neuf:
                h["criteres"] = neuf[h["num"]]["criteres"]
        self.db.execute("UPDATE predictions SET data=? WHERE course_id=?",
                        (json.dumps(pred, ensure_ascii=False), cid))
        return pred

    def prediction(self, cid) -> dict | None:
        r = self.db.one("SELECT data FROM predictions WHERE course_id=?", (cid,))
        return json.loads(r["data"]) if r else None

    # ------------------------------------------------------------ collecte
    async def refresh_programme(self, d: date) -> list[str]:
        prog = await self.pmu.programme(d)
        if not prog:
            return []
        ids = ingest.upsert_programme(self.db, d, prog)
        await self.hub.broadcast({"type": "programme", "date": d.isoformat()})
        return ids

    async def refresh_course(self, cid, perfs=False) -> dict | None:
        c = self.course(cid)
        if not c:
            return None
        d, r, k = ingest.parse_id(cid)
        parts = await self.pmu.participants(d, r, k)
        if not parts:
            return None
        ingest.store_participants(self.db, cid, parts)
        if perfs or not self.db.has_raw(cid, "perfs"):
            pf = await self.pmu.performances(d, r, k)
            if pf:
                self.db.put_raw(cid, "perfs", pf, ingest.now_ms())
        # masses d'enjeux : 30 dernières minutes avant le départ (cote placé exacte au moment de jouer)
        if not ingest.est_finie(c) and (c["heure_depart"] or 0) - ingest.now_ms() <= 30 * 60_000:
            e = await self.pmu.enjeux(d, r, k)
            if e:
                self.db.put_raw(cid, "enjeux", e, ingest.now_ms())
        if ingest.est_finie(c) and self.prediction(cid):
            return None  # on garde le pronostic d'avant-course
        # construit la mémoire des courses hors de la boucle asyncio (quelques secondes, une fois par jour)
        await asyncio.to_thread(self.historique_pour, c["groupe"], c["date"])
        pred = self.compute_prediction(cid)
        if pred:
            await self.hub.broadcast({"type": "course", "id": cid, "resume": resume(pred)})
        return pred

    # ------------------------------------------------------------ paris simulés
    def figer(self, cid) -> bool:
        """Fige le pronostic juste avant le départ et enregistre les paris simulés."""
        if self.db.one("SELECT 1 AS x FROM snapshots WHERE course_id=?", (cid,)):
            return False
        pred = self.prediction(cid)
        ts = ingest.now_ms()
        if not pred or pred.get("retrospectif") or ts - pred["ts"] > 150_000:
            return False  # pas de pronostic frais : on attend le prochain rafraîchissement
        self.db.execute("INSERT INTO snapshots(course_id, ts, data, resume) VALUES (?,?,?,?)",
                        (cid, ts, json.dumps(pred, ensure_ascii=False), json.dumps(resume_figee(pred))))
        if not pred["marche"]:
            return True
        par_num = {p["num"]: p for p in pred["partants"]}
        rows = []
        top = par_num[pred["pronostic"][0]]
        rows.append((cid, top["num"], "FAVORI_IA", pred["groupe"], 1.0, top["cote"], top["p_final"],
                     top["ev"], ts))
        if pred.get("places_payees"):
            rows.append((cid, top["num"], "FAVORI_IA_PLACE", pred["groupe"], 1.0, top.get("cote_place"),
                         top["p_place"], top.get("ev_place"), ts))
        # Paris value uniquement si le modèle bat le marché hors échantillon.
        jeux = []
        if pred["modele"].get("fiable"):
            jeux += [("VALUE", pred["value"]), ("VALUE_PLACE", pred.get("value_place") or [])]
        if pred["modele"].get("fiable_global"):  # ancienne règle, suivie en parallèle
            jeux += [("VALUE_V1", pred.get("value_v1") or []), ("VALUE_PLACE_V1", pred.get("value_place_v1") or [])]
        for type_, liste in jeux:
            for v in liste:
                rows.append((cid, v["num"], type_, pred["groupe"], max(v["mise"], 1.0), v["cote"],
                             v["p"], v["ev"], ts))
        self.db.executemany(
            "INSERT OR IGNORE INTO paris(course_id, num, type, groupe, mise, cote, p, ev, ts) "
            "VALUES (?,?,?,?,?,?,?,?,?)", rows)
        return True

    async def traiter_resultat(self, cid):
        c = self.course(cid)
        d, r, k = ingest.parse_id(cid)
        parts = await self.pmu.participants(d, r, k)
        if parts:
            ingest.store_participants(self.db, cid, parts)
        annulee = c["categorie_statut"] == "ANNULEE"
        if not self.db.has_raw(cid, "enjeux_finaux"):
            e = await self.pmu.enjeux(d, r, k)
            if e:
                self.db.put_raw(cid, "enjeux_finaux", e, ingest.now_ms())
        if not annulee:
            rapports = await self.pmu.rapports(d, r, k)
            if not ingest.store_rapports(self.db, cid, rapports):
                return  # rapports pas encore publiés
        gains = ingest.gagnants(self.db, cid)
        places = ingest.places(self.db, cid)
        statuts = {p["num"]: p["statut"] for p in self.db.query(
            "SELECT num, statut FROM partants WHERE course_id=?", (cid,))}
        for pari in self.db.query("SELECT * FROM paris WHERE course_id=? AND statut='EN_COURS'", (cid,)):
            place = pari["type"].endswith("_PLACE")
            rapports = places if place else gains
            if annulee or statuts.get(pari["num"]) != "PARTANT" or (place and not places):
                statut, retour = "REMBOURSE", pari["mise"]  # non-partant, ou placé non proposé
            elif pari["num"] in rapports:
                statut, retour = "GAGNE", pari["mise"] * rapports[pari["num"]]
            else:
                statut, retour = "PERDU", 0.0
            self.db.execute("UPDATE paris SET statut=?, retour=? WHERE id=?", (statut, retour, pari["id"]))
        self.db.execute("UPDATE courses SET traite=1 WHERE id=?", (cid,))
        await self.hub.broadcast({"type": "resultat", "id": cid})

    # ------------------------------------------------------------ tâches de fond
    def _job(self, nom, **kw):
        job = self.jobs.setdefault(nom, {})
        job.update(kw)
        return job

    async def _job_progress(self, nom, progression, message):
        self._job(nom, progression=round(progression, 3), message=message)
        await self.hub.broadcast({"type": "job", "nom": nom, "job": self.jobs[nom]})

    def job_actif(self, nom) -> bool:
        return self.jobs.get(nom, {}).get("etat") == "en_cours"

    async def historique(self, jours: int):
        """Récupère les courses terminées des `jours` derniers jours."""
        nom = "historique"
        self._job(nom, etat="en_cours", debut=ingest.now_ms(), progression=0, message="Démarrage",
                  jours=jours)
        try:
            total = 0
            for i in range(jours):
                d = date.today() - timedelta(days=i + 1)
                prog = await self.pmu.programme(d)
                if prog:
                    ids = ingest.upsert_programme(self.db, d, prog)
                    a_faire = [cid for cid in ids
                               if ingest.est_finie(self.course(cid)) and not self.db.has_raw(cid, "perfs")]
                    await asyncio.gather(*(self._historique_course(cid) for cid in a_faire))
                    total += len(a_faire)
                await self._job_progress(nom, (i + 1) / jours,
                                         f"{d:%d/%m/%Y} — {total} courses récupérées")
            self._hist.clear()
            self._job(nom, etat="termine", fin=ingest.now_ms(), message=f"{total} courses récupérées")
        except Exception as e:
            log.exception("historique")
            self._job(nom, etat="erreur", message=str(e))
        await self.hub.broadcast({"type": "job", "nom": nom, "job": self.jobs[nom]})

    async def _historique_course(self, cid):
        d, r, k = ingest.parse_id(cid)
        parts, perfs, rapports, enjeux = await asyncio.gather(
            self.pmu.participants(d, r, k), self.pmu.performances(d, r, k), self.pmu.rapports(d, r, k),
            self.pmu.enjeux(d, r, k))
        if enjeux:
            self.db.put_raw(cid, "enjeux_finaux", enjeux, ingest.now_ms())
        if parts:
            ingest.store_participants(self.db, cid, parts)
        self.db.put_raw(cid, "perfs", perfs or {}, ingest.now_ms())
        ingest.store_rapports(self.db, cid, rapports)
        self.db.execute("UPDATE courses SET traite=1 WHERE id=?", (cid,))

    async def entrainement(self):
        """Entraînement dans un processus séparé : le serveur reste réactif pendant le calcul."""
        nom = "entrainement"
        self._job(nom, etat="en_cours", debut=ingest.now_ms(), progression=0, message="Démarrage",
                  resultats=[])
        loop = asyncio.get_running_loop()

        def lancer():
            proc = subprocess.Popen(
                [sys.executable, str(ROOT / "cli.py"), "entrainement", "--machine"], cwd=str(ROOT),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env={**os.environ, "PYTHONIOENCODING": "utf-8"})
            resultats, dernieres = [], []
            for brut in proc.stdout:
                ligne = brut.decode("utf-8", "replace").strip()
                if ligne.startswith("PROGRESS "):
                    _, x, msg = ligne.split(" ", 2)
                    asyncio.run_coroutine_threadsafe(self._job_progress(nom, float(x), msg), loop)
                elif ligne.startswith("RESULT "):
                    resultats = json.loads(ligne[7:])
                elif ligne and not ligne.startswith("[LightGBM]"):
                    dernieres = (dernieres + [ligne])[-5:]
            if proc.wait() != 0:
                raise RuntimeError(" | ".join(dernieres) or "échec de l'entraînement")
            return resultats

        try:
            resultats = await asyncio.to_thread(lancer)
            self.models = ModelStore()  # recharge les modèles écrits par le processus
            self._hist.clear()
            self._job(nom, etat="termine", fin=ingest.now_ms(), progression=1,
                      message="Modèles mis à jour", resultats=resultats)
            await self.recalculer_a_venir()
        except Exception as e:
            log.exception("entrainement")
            self._job(nom, etat="erreur", message=str(e))
        await self.hub.broadcast({"type": "job", "nom": nom, "job": self.jobs[nom]})

    def migrer_partants(self) -> int:
        """Renseigne id_cheval et deferre des partants enregistrés avant l'ajout de ces colonnes."""
        ids = [r["course_id"] for r in self.db.query(
            "SELECT DISTINCT course_id FROM partants WHERE id_cheval IS NULL")]
        for cid in ids:
            parts = self.db.get_raw(cid, "participants") or {}
            self.db.executemany(
                "UPDATE partants SET id_cheval=?, deferre=? WHERE course_id=? AND num=?",
                [(p.get("idCheval") or p.get("nom"), p.get("deferre"), cid, p.get("numPmu"))
                 for p in parts.get("participants") or []])
        return len(ids)

    async def completer_cotes(self, progress=None) -> int:
        """Re-télécharge les partants des courses terminées dont la plupart des cotes manquent
        (courses étrangères collectées avant la prise en compte du pari Internet)."""
        ids = [r["course_id"] for r in self.db.query(
            "SELECT p.course_id, COUNT(*) AS n, SUM(p.cote IS NULL) AS sans FROM partants p "
            "JOIN courses c ON c.id=p.course_id WHERE p.statut='PARTANT' AND c.arrivee IS NOT NULL "
            "GROUP BY p.course_id HAVING sans > n * 0.4")]

        async def une(cid):
            d, r, k = ingest.parse_id(cid)
            parts = await self.pmu.participants(d, r, k)
            if parts:
                ingest.store_participants(self.db, cid, parts)

        for i in range(0, len(ids), 20):
            await asyncio.gather(*(une(cid) for cid in ids[i:i + 20]))
            if progress:
                progress(min(i + 20, len(ids)), len(ids))
        return len(ids)

    async def completer_internet(self, jours: int, progress=None) -> int:
        """Courses françaises terminées des `jours` derniers jours : cotes, enjeux et rapports du pari
        Internet (celui de l'application PMU), pour un backtest dans les conditions réelles du joueur."""
        debut = (date.today() - timedelta(days=jours)).isoformat()
        ids = [r["id"] for r in self.db.query(
            "SELECT c.id FROM courses c WHERE c.arrivee IS NOT NULL AND c.pays='FRA' AND c.date >= ? AND NOT EXISTS "
            "(SELECT 1 FROM rapports r WHERE r.course_id=c.id AND r.type='E_SIMPLE_GAGNANT')", (debut,))]

        async def une(cid):
            d, r, k = ingest.parse_id(cid)
            parts, rapports, enjeux = await asyncio.gather(
                self.pmu.participants(d, r, k), self.pmu.rapports(d, r, k), self.pmu.enjeux(d, r, k))
            if parts:
                self.db.put_raw(cid, "participants", parts, ingest.now_ms())
            ingest.store_rapports(self.db, cid, rapports)
            if enjeux:
                self.db.put_raw(cid, "enjeux_finaux", enjeux, ingest.now_ms())

        for i in range(0, len(ids), 12):
            await asyncio.gather(*(une(cid) for cid in ids[i:i + 12]))
            if progress:
                progress(min(i + 12, len(ids)), len(ids))
        return len(ids)

    async def completer_enjeux(self, jours: int, progress=None) -> int:
        """Masses d'enjeux finales des courses terminées des `jours` derniers jours (backtest du placé)."""
        debut = (date.today() - timedelta(days=jours)).isoformat()
        ids = [r["id"] for r in self.db.query(
            "SELECT c.id FROM courses c WHERE c.arrivee IS NOT NULL AND c.date >= ? AND NOT EXISTS "
            "(SELECT 1 FROM raw r WHERE r.course_id=c.id AND r.kind='enjeux_finaux')", (debut,))]

        async def une(cid):
            e = await self.pmu.enjeux(*ingest.parse_id(cid))
            if e:
                self.db.put_raw(cid, "enjeux_finaux", e, ingest.now_ms())

        for i in range(0, len(ids), 20):
            await asyncio.gather(*(une(cid) for cid in ids[i:i + 20]))
            if progress:
                progress(min(i + 20, len(ids)), len(ids))
        return len(ids)

    async def completer_rapports(self, progress=None) -> int:
        """Récupère les rapports des courses terminées qui n'en ont aucun (courses étrangères
        collectées avant la prise en compte du pari Internet)."""
        ids = [r["id"] for r in self.db.query(
            "SELECT c.id FROM courses c WHERE c.arrivee IS NOT NULL "
            "AND NOT EXISTS (SELECT 1 FROM rapports r WHERE r.course_id=c.id)")]

        async def une(cid):
            d, r, k = ingest.parse_id(cid)
            ingest.store_rapports(self.db, cid, await self.pmu.rapports(d, r, k))

        for i in range(0, len(ids), 20):
            await asyncio.gather(*(une(cid) for cid in ids[i:i + 20]))
            if progress:
                progress(min(i + 20, len(ids)), len(ids))
        return len(ids)

    async def maintenance_nuit(self):
        """Chaque nuit : rattrape les courses manquées (appli arrêtée) puis réentraîne."""
        if self.job_actif("historique") or self.job_actif("entrainement"):
            return
        await self.historique(3)
        await self.entrainement()

    async def recalculer_a_venir(self):
        now = ingest.now_ms()
        for c in self.db.query("SELECT id FROM courses WHERE heure_depart>? AND arrivee IS NULL", (now,)):
            pred = self.compute_prediction(c["id"])
            if pred:
                await self.hub.broadcast({"type": "course", "id": c["id"], "resume": resume(pred)})
