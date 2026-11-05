"""Commandes hors interface.

    python cli.py historique --jours 180   # récupère l'historique des courses terminées
    python cli.py entrainement             # entraîne les modèles TROT / PLAT / OBSTACLE
    python cli.py cotes                    # complète les cotes manquantes des courses étrangères
    python cli.py migrer                   # complète id_cheval / deferre des partants déjà en base
"""
import argparse
import asyncio
import json
import logging

from backend.config import GROUPES
from backend.service import Service
from backend.train import train_groupe

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s : %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)


async def historique(jours):
    svc = Service()
    tache = asyncio.create_task(svc.historique(jours))
    while not tache.done():
        await asyncio.sleep(5)
        job = svc.jobs.get("historique", {})
        print(f"\r{job.get('progression', 0):6.1%}  {job.get('message', '')}", end="", flush=True)
    print()
    await svc.pmu.close()


async def cotes():
    svc = Service()
    n = await svc.completer_cotes(lambda i, n: print(f"\r{i}/{n} courses", end="", flush=True))
    print(f"\n{n} courses complétées")
    await svc.pmu.close()


async def enjeux(jours):
    svc = Service()
    n = await svc.completer_enjeux(jours, lambda i, n: print(f"\r{i}/{n} courses", end="", flush=True))
    print(f"\n{n} courses complétées")
    await svc.pmu.close()


async def internet(jours):
    svc = Service()
    n = await svc.completer_internet(jours, lambda i, n: print(f"\r{i}/{n} courses", end="", flush=True))
    print(f"\n{n} courses complétées")
    await svc.pmu.close()


async def rapports():
    svc = Service()
    n = await svc.completer_rapports(lambda i, n: print(f"\r{i}/{n} courses", end="", flush=True))
    print(f"\n{n} courses complétées")
    await svc.pmu.close()


def entrainement(machine=False):
    """--machine : progression « PROGRESS x message » et résultat « RESULT json » (lu par le serveur)."""
    svc = Service()
    resultats = []
    for gi, g in enumerate(GROUPES):
        def progress(x, m, gi=gi):
            if machine:
                print(f"PROGRESS {(gi + x) / len(GROUPES):.3f} {m}", flush=True)
            else:
                print(f"\r{m}", end="", flush=True)
        res = train_groupe(svc.db, svc.models, g, progress)
        resultats.append(res)
        if not machine:
            print()
            print(json.dumps(res, ensure_ascii=False, indent=2, default=float))
    if machine:
        print("RESULT " + json.dumps(resultats, ensure_ascii=False, default=float), flush=True)


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest="cmd", required=True)
    h = sub.add_parser("historique")
    h.add_argument("--jours", type=int, default=90)
    e = sub.add_parser("entrainement")
    e.add_argument("--machine", action="store_true")
    sub.add_parser("cotes", help="complète les cotes manquantes (courses étrangères)")
    sub.add_parser("migrer", help="complète id_cheval / deferre des partants déjà en base")
    sub.add_parser("rapports", help="complète les rapports manquants (courses étrangères)")
    it = sub.add_parser("internet", help="cotes, enjeux et rapports du pari Internet (courses françaises passées)")
    it.add_argument("--jours", type=int, default=160)
    en = sub.add_parser("enjeux", help="masses d'enjeux finales des courses passées (backtest du placé)")
    en.add_argument("--jours", type=int, default=160)
    a = p.parse_args()
    if a.cmd == "migrer":
        print(f"{Service().migrer_partants()} courses migrées")
    elif a.cmd == "historique":
        asyncio.run(historique(a.jours))
    elif a.cmd == "cotes":
        asyncio.run(cotes())
    elif a.cmd == "rapports":
        asyncio.run(rapports())
    elif a.cmd == "internet":
        asyncio.run(internet(a.jours))
    elif a.cmd == "enjeux":
        asyncio.run(enjeux(a.jours))
    else:
        entrainement(a.machine)
