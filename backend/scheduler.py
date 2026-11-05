"""Boucle temps réel : programme, cotes, pronostics figés et résultats."""
import asyncio
import logging
from datetime import date, datetime, timedelta

from . import config
from .ingest import est_finie, now_ms

log = logging.getLogger("scheduler")


class Scheduler:
    def __init__(self, svc):
        self.svc = svc
        self.prochain: dict[str, int] = {}
        self.dernier_programme: dict[date, int] = {}
        self.derniere_nuit: date | None = None
        self._nuit: asyncio.Task | None = None

    async def run(self):
        while True:
            try:
                await self.tick()
            except Exception:
                log.exception("tick")
            await asyncio.sleep(config.TICK)

    async def tick(self):
        now = now_ms()
        if datetime.now().hour == config.HEURE_ENTRAINEMENT and self.derniere_nuit != date.today():
            self.derniere_nuit = date.today()
            self._nuit = asyncio.create_task(self.svc.maintenance_nuit())
        jours = [date.today()]
        if datetime.now().hour >= 17:
            jours.append(date.today() + timedelta(days=1))
        for d in jours:
            periode = config.PROGRAMME_JOUR if d == date.today() else config.PROGRAMME_LENDEMAIN
            if now - self.dernier_programme.get(d, 0) > periode * 1000:
                if await self.svc.refresh_programme(d):
                    self.dernier_programme[d] = now

        marques = ",".join("?" * len(jours))
        courses = self.svc.db.query(
            f"SELECT * FROM courses WHERE date IN ({marques}) ORDER BY heure_depart",
            tuple(d.isoformat() for d in jours))
        refresh, resultats = [], []
        for c in courses:
            minutes = ((c["heure_depart"] or 0) - now) / 60000
            if est_finie(c):
                if (not c["traite"] and (c["rapports_dispo"] or c["categorie_statut"] == "ANNULEE")
                        and now >= self.prochain.get(c["id"], 0)):
                    self.prochain[c["id"]] = now + config.REFRESH_MOYEN * 1000
                    resultats.append(c["id"])
                continue
            if -1 <= minutes <= config.SNAPSHOT_MINUTES:
                self.svc.figer(c["id"])
            if minutes < -3:
                intervalle = config.REFRESH_MOYEN  # partie, en attente de l'arrivée
            elif minutes <= 30:
                intervalle = config.REFRESH_PROCHE
            elif minutes <= 120:
                intervalle = config.REFRESH_MOYEN
            else:
                intervalle = config.REFRESH_LOIN
            if now >= self.prochain.get(c["id"], 0):
                self.prochain[c["id"]] = now + intervalle * 1000
                refresh.append(c["id"])
        # Rattrapage : courses des 3 jours précédents dont des paris simulés attendent leur résultat
        # (course du soir terminée après minuit, application arrêtée...).
        aujourdhui = date.today().isoformat()
        en_attente = self.svc.db.query(
            "SELECT DISTINCT c.* FROM courses c JOIN paris p ON p.course_id=c.id WHERE p.statut='EN_COURS' "
            "AND c.date < ? AND c.date >= ?", (aujourdhui, (date.today() - timedelta(days=3)).isoformat()))
        for jour in {c["date"] for c in en_attente if not est_finie(c)}:
            d = date.fromisoformat(jour)
            if now - self.dernier_programme.get(d, 0) > config.PROGRAMME_LENDEMAIN * 1000 / 3:
                await self.svc.refresh_programme(d)
                self.dernier_programme[d] = now
        for c in en_attente:
            if est_finie(c) and now >= self.prochain.get(c["id"], 0):
                self.prochain[c["id"]] = now + config.REFRESH_MOYEN * 1000
                resultats.append(c["id"])

        if refresh:
            await asyncio.gather(*(self.svc.refresh_course(cid) for cid in refresh))
        for cid in resultats:
            await self.svc.traiter_resultat(cid)
