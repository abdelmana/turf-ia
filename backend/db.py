"""Accès SQLite : schéma, helpers et stockage compressé des réponses brutes PMU."""
import json
import sqlite3
import threading
import zlib
from contextlib import contextmanager

from .config import DATA_DIR, DB_PATH

SCHEMA = """
CREATE TABLE IF NOT EXISTS courses (
    id TEXT PRIMARY KEY,
    date TEXT NOT NULL,
    reunion INTEGER,
    course INTEGER,
    hippodrome TEXT,
    pays TEXT,
    discipline TEXT,
    specialite TEXT,
    groupe TEXT,
    distance INTEGER,
    montant INTEGER,
    heure_depart INTEGER,
    libelle TEXT,
    conditions TEXT,
    corde TEXT,
    statut TEXT,
    categorie_statut TEXT,
    nb_partants INTEGER,
    arrivee TEXT,
    rapports_dispo INTEGER DEFAULT 0,
    traite INTEGER DEFAULT 0,
    updated_at INTEGER
);
CREATE INDEX IF NOT EXISTS ix_courses_date ON courses(date);
CREATE INDEX IF NOT EXISTS ix_courses_groupe ON courses(groupe, heure_depart);

CREATE TABLE IF NOT EXISTS raw (
    course_id TEXT,
    kind TEXT,
    ts INTEGER,
    data BLOB,
    PRIMARY KEY (course_id, kind)
);

CREATE TABLE IF NOT EXISTS partants (
    course_id TEXT,
    num INTEGER,
    nom TEXT,
    statut TEXT,
    driver TEXT,
    entraineur TEXT,
    cote REAL,
    cote_ref REAL,
    place INTEGER,
    PRIMARY KEY (course_id, num)
);
CREATE INDEX IF NOT EXISTS ix_partants_driver ON partants(driver);
CREATE INDEX IF NOT EXISTS ix_partants_entraineur ON partants(entraineur);

CREATE TABLE IF NOT EXISTS cotes (
    course_id TEXT,
    num INTEGER,
    ts INTEGER,
    cote REAL
);
CREATE INDEX IF NOT EXISTS ix_cotes ON cotes(course_id, ts);

CREATE TABLE IF NOT EXISTS cotes_web (
    course_id TEXT,
    num INTEGER,
    ts INTEGER,
    cote REAL
);
CREATE INDEX IF NOT EXISTS ix_cotes_web ON cotes_web(course_id, ts);

CREATE TABLE IF NOT EXISTS predictions (
    course_id TEXT PRIMARY KEY,
    ts INTEGER,
    resume TEXT,
    data TEXT
);

CREATE TABLE IF NOT EXISTS snapshots (
    course_id TEXT PRIMARY KEY,
    ts INTEGER,
    data TEXT
);

CREATE TABLE IF NOT EXISTS paris (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    course_id TEXT,
    num INTEGER,
    type TEXT,
    groupe TEXT,
    mise REAL,
    cote REAL,
    p REAL,
    ev REAL,
    ts INTEGER,
    statut TEXT DEFAULT 'EN_COURS',
    retour REAL,
    UNIQUE (course_id, num, type)
);

CREATE TABLE IF NOT EXISTS rapports (
    course_id TEXT,
    type TEXT,
    combinaison TEXT,
    dividende REAL,
    PRIMARY KEY (course_id, type, combinaison)
);

-- pronostics hors échantillon produits pendant l'entraînement (période de test)
CREATE TABLE IF NOT EXISTS backtests (
    course_id TEXT PRIMARY KEY,
    groupe TEXT,
    modele TEXT,
    resume TEXT
);
"""

# colonnes ajoutées après la première version du schéma
MIGRATIONS = [
    ("snapshots", "resume", "TEXT"),
    ("courses", "terrain", "REAL"),          # pénétromètre (galop, certains hippodromes de trot)
    ("courses", "terrain_lib", "TEXT"),
    ("partants", "id_cheval", "TEXT"),       # identifiant stable du cheval (nom-mère-père)
    ("partants", "deferre", "TEXT"),
    ("courses", "categorie", "TEXT"),        # caractéristiques affichées sur la fiche
    ("courses", "condition_sexe", "TEXT"),
    ("courses", "parcours", "TEXT"),
    ("courses", "type_piste", "TEXT"),
    ("courses", "quinte", "INTEGER"),
    ("courses", "meteo", "TEXT"),
    ("courses", "montant_1er", "INTEGER"),
    ("courses", "paris", "TEXT"),            # types de paris proposés (JSON)
]
INDEX_MIGRES = ["CREATE INDEX IF NOT EXISTS ix_partants_cheval ON partants(id_cheval)"]


class DB:
    def __init__(self, path=DB_PATH):
        DATA_DIR.mkdir(parents=True, exist_ok=True)
        self.conn = sqlite3.connect(path, check_same_thread=False, isolation_level=None)
        self.conn.row_factory = sqlite3.Row
        self.lock = threading.RLock()
        with self.lock:
            self.conn.execute("PRAGMA journal_mode=WAL")
            self.conn.execute("PRAGMA synchronous=NORMAL")
            self.conn.executescript(SCHEMA)
            for table, col, typ in MIGRATIONS:
                cols = {r["name"] for r in self.conn.execute(f"PRAGMA table_info({table})")}
                if col not in cols:
                    self.conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {typ}")
            for sql in INDEX_MIGRES:
                self.conn.execute(sql)

    def execute(self, sql, params=()):
        with self.lock:
            return self.conn.execute(sql, params)

    def executemany(self, sql, rows):
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                self.conn.executemany(sql, rows)
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    @contextmanager
    def tx(self):
        with self.lock:
            self.conn.execute("BEGIN")
            try:
                yield self.conn
                self.conn.execute("COMMIT")
            except Exception:
                self.conn.execute("ROLLBACK")
                raise

    def query(self, sql, params=()) -> list[dict]:
        with self.lock:
            return [dict(r) for r in self.conn.execute(sql, params).fetchall()]

    def one(self, sql, params=()) -> dict | None:
        with self.lock:
            r = self.conn.execute(sql, params).fetchone()
            return dict(r) if r else None

    # --- réponses brutes PMU (compressées) ---
    def put_raw(self, course_id, kind, obj, ts):
        blob = zlib.compress(json.dumps(obj, ensure_ascii=False).encode("utf-8"), 6)
        self.execute(
            "INSERT INTO raw(course_id, kind, ts, data) VALUES(?,?,?,?) "
            "ON CONFLICT(course_id, kind) DO UPDATE SET ts=excluded.ts, data=excluded.data",
            (course_id, kind, ts, blob),
        )

    def get_raw(self, course_id, kind):
        r = self.one("SELECT data FROM raw WHERE course_id=? AND kind=?", (course_id, kind))
        return json.loads(zlib.decompress(r["data"]).decode("utf-8")) if r else None

    def has_raw(self, course_id, kind) -> bool:
        return self.one("SELECT 1 AS x FROM raw WHERE course_id=? AND kind=?", (course_id, kind)) is not None
