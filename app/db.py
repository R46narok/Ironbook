"""SQLite storage for Ironbook."""
from __future__ import annotations

import contextvars
import os
import sqlite3
import threading
from contextlib import contextmanager

DB_PATH = os.environ.get("IRONBOOK_DB", "/data/ironbook.db")

SCHEMA = """
PRAGMA journal_mode=WAL;
PRAGMA foreign_keys=ON;

CREATE TABLE IF NOT EXISTS exercises (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL UNIQUE COLLATE NOCASE,
    muscle_group TEXT NOT NULL DEFAULT 'other',
    equipment TEXT NOT NULL DEFAULT 'other',
    kind TEXT NOT NULL DEFAULT 'weight_reps'
        CHECK (kind IN ('weight_reps', 'reps_only', 'duration')),
    notes TEXT,
    archived INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS workouts (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    started_at TEXT NOT NULL,
    ended_at TEXT,
    notes TEXT,
    routine_id INTEGER REFERENCES routines(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);
CREATE INDEX IF NOT EXISTS idx_workouts_started ON workouts(started_at);

CREATE TABLE IF NOT EXISTS workout_exercises (
    id INTEGER PRIMARY KEY,
    workout_id INTEGER NOT NULL REFERENCES workouts(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id),
    position INTEGER NOT NULL,
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_we_workout ON workout_exercises(workout_id);
CREATE INDEX IF NOT EXISTS idx_we_exercise ON workout_exercises(exercise_id);

CREATE TABLE IF NOT EXISTS sets (
    id INTEGER PRIMARY KEY,
    workout_exercise_id INTEGER NOT NULL REFERENCES workout_exercises(id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    set_type TEXT NOT NULL DEFAULT 'normal'
        CHECK (set_type IN ('normal', 'warmup', 'drop', 'failure')),
    weight_kg REAL,
    reps INTEGER,
    duration_s INTEGER,
    rpe REAL
);
CREATE INDEX IF NOT EXISTS idx_sets_we ON sets(workout_exercise_id);

CREATE TABLE IF NOT EXISTS routines (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    notes TEXT
);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY,
    name TEXT NOT NULL,
    goal TEXT,
    notes TEXT,
    start_date TEXT NOT NULL,            -- Monday of week 1 (local date, YYYY-MM-DD)
    weeks INTEGER NOT NULL,
    active INTEGER NOT NULL DEFAULT 0,
    archived INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
);

CREATE TABLE IF NOT EXISTS plan_days (
    id INTEGER PRIMARY KEY,
    plan_id INTEGER NOT NULL REFERENCES plans(id) ON DELETE CASCADE,
    date TEXT NOT NULL,                  -- local date YYYY-MM-DD
    name TEXT NOT NULL,
    notes TEXT,
    skipped INTEGER NOT NULL DEFAULT 0,
    UNIQUE (plan_id, date)
);
CREATE INDEX IF NOT EXISTS idx_plan_days_plan ON plan_days(plan_id, date);

CREATE TABLE IF NOT EXISTS plan_day_exercises (
    id INTEGER PRIMARY KEY,
    plan_day_id INTEGER NOT NULL REFERENCES plan_days(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id),
    position INTEGER NOT NULL,
    sets INTEGER NOT NULL DEFAULT 3,
    reps TEXT,
    weight_kg REAL,
    rpe REAL,
    rest_s INTEGER,
    notes TEXT
);
CREATE INDEX IF NOT EXISTS idx_pde_day ON plan_day_exercises(plan_day_id);

CREATE TABLE IF NOT EXISTS readiness (
    date TEXT PRIMARY KEY,               -- local date YYYY-MM-DD
    garmin_readiness REAL, sleep_score REAL, sleep_hours REAL,
    hrv_ms REAL, hrv_low REAL, hrv_high REAL, resting_hr REAL,
    energy REAL, soreness REAL, motivation REAL,   -- manual check-in, 1-5
    notes TEXT, source TEXT, updated_at TEXT
);

CREATE TABLE IF NOT EXISTS cardio (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL DEFAULT 'manual',      -- garmin | manual
    external_id TEXT,                           -- e.g. Garmin activity id
    sport TEXT NOT NULL DEFAULT 'running',
    name TEXT,
    started_at TEXT NOT NULL,                   -- UTC ISO
    duration_s REAL NOT NULL,
    distance_m REAL, avg_hr REAL, max_hr REAL,
    training_load REAL,                         -- Garmin's per-activity training load
    rpe REAL, notes TEXT,
    created_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now')),
    UNIQUE(source, external_id)
);
CREATE INDEX IF NOT EXISTS idx_cardio_started ON cardio(started_at);

CREATE TABLE IF NOT EXISTS routine_exercises (
    id INTEGER PRIMARY KEY,
    routine_id INTEGER NOT NULL REFERENCES routines(id) ON DELETE CASCADE,
    exercise_id INTEGER NOT NULL REFERENCES exercises(id),
    position INTEGER NOT NULL,
    target_sets INTEGER NOT NULL DEFAULT 3,
    target_reps TEXT,
    target_weight_kg REAL,
    notes TEXT
);
"""

# (name, muscle_group, equipment, kind)
SEED_EXERCISES = [
    ("Bench Press (Barbell)", "chest", "barbell", "weight_reps"),
    ("Incline Bench Press (Barbell)", "chest", "barbell", "weight_reps"),
    ("Bench Press (Dumbbell)", "chest", "dumbbell", "weight_reps"),
    ("Incline Bench Press (Dumbbell)", "chest", "dumbbell", "weight_reps"),
    ("Chest Fly (Dumbbell)", "chest", "dumbbell", "weight_reps"),
    ("Cable Crossover", "chest", "cable", "weight_reps"),
    ("Chest Press (Machine)", "chest", "machine", "weight_reps"),
    ("Push Up", "chest", "bodyweight", "reps_only"),
    ("Dip", "chest", "bodyweight", "reps_only"),
    ("Squat (Barbell)", "quads", "barbell", "weight_reps"),
    ("Front Squat (Barbell)", "quads", "barbell", "weight_reps"),
    ("Goblet Squat", "quads", "dumbbell", "weight_reps"),
    ("Leg Press", "quads", "machine", "weight_reps"),
    ("Leg Extension", "quads", "machine", "weight_reps"),
    ("Bulgarian Split Squat", "quads", "dumbbell", "weight_reps"),
    ("Lunge (Dumbbell)", "quads", "dumbbell", "weight_reps"),
    ("Deadlift (Barbell)", "back", "barbell", "weight_reps"),
    ("Romanian Deadlift (Barbell)", "hamstrings", "barbell", "weight_reps"),
    ("Romanian Deadlift (Dumbbell)", "hamstrings", "dumbbell", "weight_reps"),
    ("Leg Curl (Lying)", "hamstrings", "machine", "weight_reps"),
    ("Leg Curl (Seated)", "hamstrings", "machine", "weight_reps"),
    ("Hip Thrust (Barbell)", "glutes", "barbell", "weight_reps"),
    ("Calf Raise (Standing)", "calves", "machine", "weight_reps"),
    ("Calf Raise (Seated)", "calves", "machine", "weight_reps"),
    ("Pull Up", "back", "bodyweight", "reps_only"),
    ("Chin Up", "back", "bodyweight", "reps_only"),
    ("Lat Pulldown (Cable)", "back", "cable", "weight_reps"),
    ("Bent Over Row (Barbell)", "back", "barbell", "weight_reps"),
    ("Row (Dumbbell, One Arm)", "back", "dumbbell", "weight_reps"),
    ("Seated Cable Row", "back", "cable", "weight_reps"),
    ("T-Bar Row", "back", "machine", "weight_reps"),
    ("Face Pull", "shoulders", "cable", "weight_reps"),
    ("Overhead Press (Barbell)", "shoulders", "barbell", "weight_reps"),
    ("Shoulder Press (Dumbbell)", "shoulders", "dumbbell", "weight_reps"),
    ("Lateral Raise (Dumbbell)", "shoulders", "dumbbell", "weight_reps"),
    ("Lateral Raise (Cable)", "shoulders", "cable", "weight_reps"),
    ("Rear Delt Fly (Dumbbell)", "shoulders", "dumbbell", "weight_reps"),
    ("Shrug (Dumbbell)", "traps", "dumbbell", "weight_reps"),
    ("Bicep Curl (Barbell)", "biceps", "barbell", "weight_reps"),
    ("Bicep Curl (Dumbbell)", "biceps", "dumbbell", "weight_reps"),
    ("Hammer Curl (Dumbbell)", "biceps", "dumbbell", "weight_reps"),
    ("Preacher Curl", "biceps", "machine", "weight_reps"),
    ("Triceps Pushdown (Cable)", "triceps", "cable", "weight_reps"),
    ("Overhead Triceps Extension (Cable)", "triceps", "cable", "weight_reps"),
    ("Skull Crusher (Barbell)", "triceps", "barbell", "weight_reps"),
    ("Close Grip Bench Press", "triceps", "barbell", "weight_reps"),
    ("Plank", "core", "bodyweight", "duration"),
    ("Hanging Leg Raise", "core", "bodyweight", "reps_only"),
    ("Cable Crunch", "core", "cable", "weight_reps"),
    ("Ab Wheel Rollout", "core", "other", "reps_only"),
    ("Farmer's Carry", "forearms", "dumbbell", "duration"),
    ("Kettlebell Swing", "glutes", "kettlebell", "weight_reps"),
]


# Each signed-in user has their own SQLite file; the request's file is held in a context variable
# (set by the auth middleware). Without multi-user mode everything uses DB_PATH.
_current: contextvars.ContextVar[str | None] = contextvars.ContextVar("ironbook_db", default=None)
_ready: set[str] = set()
_ready_lock = threading.Lock()


def use_db(path: str | None):
    """Point this request (and tasks it spawns) at a user's database file. Returns a reset token."""
    return _current.set(path)


def reset_db(token) -> None:
    _current.reset(token)


def current_path() -> str:
    return _current.get() or DB_PATH


def _open(path: str) -> sqlite3.Connection:
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def connect() -> sqlite3.Connection:
    path = current_path()
    if path not in _ready:
        init_db(path)
    return _open(path)


@contextmanager
def tx():
    conn = connect()
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(path: str | None = None) -> None:
    path = path or current_path()
    with _ready_lock:
        if path in _ready:
            return
        conn = _open(path)
        try:
            _migrate(conn)
            conn.commit()
        finally:
            conn.close()
        _ready.add(path)


def _migrate(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    cols = {r[1] for r in conn.execute("PRAGMA table_info(workouts)")}
    if "plan_day_id" not in cols:
        conn.execute("ALTER TABLE workouts ADD COLUMN plan_day_id INTEGER REFERENCES plan_days(id) ON DELETE SET NULL")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_workouts_plan_day ON workouts(plan_day_id)")
    if "muscles" not in {r[1] for r in conn.execute("PRAGMA table_info(exercises)")}:
        conn.execute("ALTER TABLE exercises ADD COLUMN muscles TEXT")  # JSON override of the inferred muscle map
    if conn.execute("SELECT COUNT(*) FROM exercises").fetchone()[0] == 0:
        conn.executemany(
            "INSERT INTO exercises(name, muscle_group, equipment, kind) VALUES (?,?,?,?)",
            SEED_EXERCISES,
        )
