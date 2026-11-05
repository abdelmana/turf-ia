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
# Seuils choisis sur la 1re moitié de la période de test et vérifiés sur la 2e, dans les conditions du
# joueur (pari Internet de l'application PMU, analyse du 2026-11-05) : trot +9,5 % / +10,0 %.
# Le backtest décide avec les cotes finales : on garde une marge (+20 %) face au mouvement des cotes
# Internet dans les dernières minutes, qu'on ne voit pas à H-2 min.
EV_MIN = 0.20                 # value gagnant : espérance ≥ +20 %
P_MIN = 0.08                  # ... sur des chevaux d'au moins 8 % de chances
COTE_MAX = 10.0
# Placé : cote estimée (le PMU ne publie pas de cote placé avant le départ)
# Placé, cote calculée sur les enjeux Internet : trot +3,1 % / +4,3 % (≈ 1 000 paris par moitié),
# plat +9,7 % / +12,6 %. Au pari national (prélèvement 15,6 %), c'était l'équilibre au mieux.
EV_MIN_PLACE = 0.04
P_MIN_PLACE = 0.25
COTE_PLACE_MAX = 4.0
# Ancienne règle, suivie en parallèle dans les paris simulés pour comparaison
ANCIEN_EV_MIN, ANCIEN_P_MIN, ANCIEN_COTE_MAX = 0.10, 0.03, 40.0
ANCIEN_EV_MIN_PLACE, ANCIEN_P_MIN_PLACE, ANCIEN_COTE_PLACE_MAX = 0.08, 0.25, 10.0
# Confiance : probabilité du favori IA (Forte ≈ 49 % de victoires, Moyenne ≈ 32 %, Ouverte ≈ 22 %)
CONFIANCE_FORTE = 0.40
CONFIANCE_MOYENNE = 0.27

# Pari où joue l'utilisateur : l'application PMU paie selon le pari Internet (« E. »).
# Les chances sont estimées avec le pari national (masse la plus grosse, celle de l'apprentissage),
# mais cotes, value, mises et règlements utilisent le pari du joueur.
POOL_JOUEUR = "INTERNET"      # "INTERNET" ou "NATIONAL"
# Prélèvements mesurés sur les rapports réels (2026-11-05)
PRELEVEMENT_PLACE = {"NATIONAL_FRA": 0.156, "INTERNET_FRA": 0.113, "ETRANGER": 0.14}

# Entraînement
MIN_COURSES_ENTRAINEMENT = 300
HEURE_ENTRAINEMENT = 4        # réentraînement automatique chaque nuit à 4 h
