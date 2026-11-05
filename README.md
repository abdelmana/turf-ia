# Turf IA — pronostics hippiques en temps réel

Toutes disciplines (trot attelé et monté, plat, haies, steeple, cross), toutes les réunions du programme PMU.

## Démarrage

```bash
python run.py            # http://127.0.0.1:8765  (--port pour changer)
```

Dépendances : `pip install -r requirements.txt` (fastapi, uvicorn, websockets, httpx, numpy, lightgbm).

Première utilisation :
1. Onglet **Modèles** → *Récupérer l'historique* (180 jours conseillés, environ 20 s par jour), ou en ligne de commande `python cli.py historique --jours 180`.
2. *Entraîner* (`python cli.py entrainement`). Ensuite c'est **automatique chaque nuit à 4 h** : rattrapage des 3 derniers jours, puis réentraînement.
3. Laisser l'application tourner pendant les réunions : les pronostics sont figés à H-2 min et les paris simulés sont réglés avec les rapports officiels (onglet **Performance**).

L'onglet **Résultats** compare, jour par jour, le pronostic IA à l'arrivée : favori IA contre favori du marché, détail par discipline et par niveau de confiance. Seuls des pronostics jamais vus à l'apprentissage y sont comptés : *temps réel* (figés avant le départ) et *test* (période de validation de chaque entraînement, conservée d'un entraînement à l'autre).

## Méthode

| Étape | Détail |
|---|---|
| Collecte | API turfinfo du PMU : programme (toutes les 2 min), partants et cotes (chaque minute à moins de 30 min du départ), performances détaillées, rapports définitifs |
| Variables (37) | fiche PMU : musique, gains, taux de victoire et de places, équipement, avis de l'entraîneur, poids, corde, valeur handicap. Dernières courses : classements, réduction km (trot), longueurs concédées au gagnant (galop), niveau, distance, repos. **Mémoire de la base**, alimentée uniquement avec les jours précédents ([contexte.py](backend/contexte.py)) : réussite jockey/driver et entraîneur (globale et sur 30 j), couple cheval–driver, aptitude à l'hippodrome, à la distance, à la discipline et au terrain, confrontations directes, premier déferrage des 4. Standardisées dans chaque course |
| Modèles | logit conditionnel (softmax par course, Newton) + LightGBM *lambdarank* (combinaisons de facteurs, caractéristiques de la course) |
| Fusion marché (Benter) | `p ∝ exp(α·logit + α₂·LightGBM + β·log p_marché + γ·tendance)`, ajustée sur une période distincte |
| Sélection automatique | à chaque entraînement, 3 configurations comparées sur la période de test (anciennes variables / nouvelles / + LightGBM) : la meilleure est retenue par discipline. Modèles séparés attelé / monté gardés seulement s'ils battent le modèle commun |
| Places | Harville généralisé (λ₂, λ₃ ajustés), gardé seulement s'il améliore la période de test |
| Value et mise | value = p × cote − 1 ≥ +10 %, p ≥ 3 %, cote ≤ 40 ; mise ¼ Kelly, plafonnée à 5 % de 1 000 € |
| Validation | découpage chronologique 60/20/20 : log-loss comparée au marché, calibration, backtest du ROI |

L'entraînement tourne dans un processus séparé (`cli.py entrainement --machine`), ce qui garde le serveur réactif pendant le calcul. Les courses étrangères prennent leurs cotes sur le pari Internet du PMU quand le pari national n'en publie pas.

**Lecture honnête des résultats** : le modèle n'apporte quelque chose que si sa log-loss est **inférieure à celle du marché** (onglet Modèles). Le backtest utilise les cotes finales, il est donc légèrement optimiste. Seul le suivi en conditions réelles (onglet Performance) fait foi, et il faut plusieurs centaines de paris avant de conclure.

## Structure

```
backend/
  pmu.py        client API PMU
  ingest.py     écriture en base (programme, partants, cotes, rapports)
  features.py   variables explicatives
  model.py      logit conditionnel, fusion marché, Harville, Kelly
  train.py      jeu de données chronologique, validation, backtest
  service.py    orchestration, paris simulés, tâches de fond
  scheduler.py  boucle temps réel
  app.py        API REST + WebSocket
frontend/       interface (HTML/CSS/JS sans build)
data/           base SQLite + modèles entraînés (créé au premier lancement)
cli.py          historique / entraînement en ligne de commande
```

L'API turfinfo n'est pas officiellement documentée : son usage relève des conditions du PMU. Jouer comporte des risques : endettement, dépendance (09 74 75 13 13, Joueurs Info Service).
