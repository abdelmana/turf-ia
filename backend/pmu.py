"""Client de l'API publique (non officielle) turfinfo du PMU."""
import asyncio
import logging
from datetime import date

import httpx

from .config import PMU_BASE, PMU_CONCURRENCE

log = logging.getLogger("pmu")


def _cotes_manquantes(data) -> bool:
    partants = [p for p in data.get("participants") or [] if p.get("statut") == "PARTANT"]
    sans = sum(1 for p in partants if not (p.get("dernierRapportDirect") or {}).get("rapport"))
    return bool(partants) and sans > len(partants) * 0.4


class PMUClient:
    def __init__(self, concurrence=PMU_CONCURRENCE):
        self._client = httpx.AsyncClient(
            timeout=20,
            follow_redirects=True,
            headers={"Accept": "application/json", "User-Agent": "turf-ia/1.0"},
        )
        self._sem = asyncio.Semaphore(concurrence)

    async def close(self):
        await self._client.aclose()

    async def _get(self, url):
        async with self._sem:
            for tentative in range(3):
                try:
                    r = await self._client.get(url)
                    if r.status_code in (204, 404):
                        return None
                    r.raise_for_status()
                    return r.json()
                except (httpx.HTTPError, ValueError) as e:
                    if tentative == 2:
                        log.warning("Échec %s : %s", url, e)
                        return None
                    await asyncio.sleep(1.5 * (tentative + 1))

    @staticmethod
    def _d(d: date) -> str:
        return d.strftime("%d%m%Y")

    async def programme(self, d: date):
        data = await self._get(f"{PMU_BASE}/1/programme/{self._d(d)}")
        return (data or {}).get("programme")

    async def participants(self, d: date, r: int, c: int):
        """Partants avec la cote du pari national (dernierRapportDirect) et celle du pari Internet
        (coteWeb, celle de l'application PMU). Courses étrangères : seul le pari Internet est coté."""
        url = f"{PMU_BASE}/1/programme/{self._d(d)}/R{r}/C{c}/participants"
        data = await self._get(url)
        if not data:
            return data
        web = await self._get(url + "?specialisation=INTERNET")
        manquantes = _cotes_manquantes(data)
        par_num = {p.get("numPmu"): p for p in (web or {}).get("participants") or []}
        for p in data.get("participants") or []:
            w = par_num.get(p.get("numPmu")) or {}
            cote_web = (w.get("dernierRapportDirect") or {}).get("rapport")
            if cote_web:
                p["coteWeb"] = cote_web
                p["coteWebRef"] = (w.get("dernierRapportReference") or {}).get("rapport")
            if manquantes:
                for cle in ("dernierRapportDirect", "dernierRapportReference"):
                    if not p.get(cle) and w.get(cle):
                        p[cle] = w[cle]
        return data

    async def performances(self, d: date, r: int, c: int):
        return await self._get(
            f"{PMU_BASE}/61/programme/{self._d(d)}/R{r}/C{c}/performances-detaillees/pretty"
        )

    async def enjeux(self, d: date, r: int, c: int) -> dict | None:
        """Masses d'enjeux simple gagnant / placé des deux paris :
        {"national": {"gagnant"|"place": {...}}, "internet": {...}}. Le PMU ne liste que les 12 chevaux
        les plus joués : le reste de la masse est réparti plus tard entre les autres."""
        url = f"{PMU_BASE}/1/programme/{self._d(d)}/R{r}/C{c}/combinaisons"
        resultat = {}
        for pool, suffixe in (("national", ""), ("internet", "?specialisation=INTERNET")):
            data = await self._get(url + suffixe)
            out = {}
            for x in (data or {}).get("combinaisons") or []:
                cle = {"SIMPLE_GAGNANT": "gagnant", "SIMPLE_PLACE": "place"}.get(
                    (x.get("pariType") or "").removeprefix("E_").removesuffix("_INTERNATIONAL"))
                if cle and x.get("totalEnjeu"):
                    out[cle] = {"total": x["totalEnjeu"], "type": x["pariType"],
                                "chevaux": {str(y["combinaison"][0]): y["totalEnjeu"]
                                            for y in x.get("listeCombinaisons") or [] if y.get("combinaison")}}
            if "place" in out:
                resultat[pool] = out
        return resultat or None

    async def rapports(self, d: date, r: int, c: int):
        """Rapports définitifs des deux paris (national et Internet « E_ »), réunis dans une seule liste."""
        url = f"{PMU_BASE}/1/programme/{self._d(d)}/R{r}/C{c}/rapports-definitifs"
        national = await self._get(url) or []
        web = await self._get(url + "?specialisation=INTERNET") or []
        types = {r.get("typePari") for r in national}
        return national + [r for r in web if r.get("typePari") not in types] or None
