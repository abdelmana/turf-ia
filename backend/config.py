"""Paramètres globaux de l'application."""
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = ROOT / "data"
DB_PATH = DATA_DIR / "turf.db"
MODELS_DIR = DATA_DIR / "models"
FRONTEND_DIR = ROOT / "frontend"

PMU_BASE = "https://online.turfinfo.api.pmu.fr/rest/client"
PMU_CONCURRENCE = 4

GROUPES = ("TROT", "PLAT", "OBSTACLE")

# Boucle temps réel (secondes)
TICK = 15
PROGRAMME_JOUR = 120          # rafraîchissement du programme du jour
PROGRAMME_LENDEMAIN = 1800
REFRESH_PROCHE = 60           # course dans moins de 30 min
REFRESH_MOYEN = 180           # course dans moins de 2 h
REFRESH_LOIN = 900
SNAPSHOT_MINUTES = 2          # pronostic figé (et paris simulés) à H-2 min

# Stratégie de mise (paris simulés)
BANKROLL = 1000.0
KELLY_FRACTION = 0.25
KELLY_PLAFOND = 0.05          # jamais plus de 5 % de la bankroll sur un cheval
EV_MIN = 0.10                 # espérance minimale : +10 %
P_MIN = 0.03
COTE_MAX = 40.0
# Placé : cote estimée (le PMU ne publie pas de cote placé avant le départ)
EV_MIN_PLACE = 0.08
P_MIN_PLACE = 0.25
COTE_PLACE_MAX = 10.0

# Entraînement
MIN_COURSES_ENTRAINEMENT = 300
HEURE_ENTRAINEMENT = 4        # réentraînement automatique chaque nuit à 4 h
