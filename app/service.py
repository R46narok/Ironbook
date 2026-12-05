"""Business logic shared by the REST API and the MCP server."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any

import os
from zoneinfo import ZoneInfo

from .db import tx

KINDS = ("weight_reps", "reps_only", "duration")
SET_TYPES = ("normal", "warmup", "drop", "failure")


class NotFound(Exception):
    pass


class Invalid(Exception):
    pass


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _norm_time(value: str | None, field: str) -> str | None:
    """Accept ISO 8601 (with or without zone, or a bare date) and return UTC ISO."""
    if value in (None, ""):
        return None
    try:
        v = value.strip().replace("Z", "+00:00")
        dt = datetime.fromisoformat(v)
    except ValueError as e:
        raise Invalid(f"{field}: not an ISO 8601 date/time: {value!r}") from e
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def e1rm(weight: float | None, reps: int | None) -> float | None:
    """Estimated one-rep max (Epley)."""
    if not weight or not reps or reps <= 0:
        return None
    if reps == 1:
        return round(weight, 1)
    return round(weight * (1 + reps / 30), 1)


# ---------------------------------------------------------------- exercises

def list_exercises(query: str | None = None, muscle_group: str | None = None,
                   include_archived: bool = False) -> list[dict]:
    sql = """SELECT e.*, (SELECT COUNT(DISTINCT we.workout_id) FROM workout_exercises we
                          WHERE we.exercise_id = e.id) AS times_logged
             FROM exercises e WHERE 1=1"""
    args: list[Any] = []
    if not include_archived:
        sql += " AND archived = 0"
    if query:
        for word in query.split():
            sql += " AND name LIKE ?"
            args.append(f"%{word}%")
    if muscle_group:
        sql += " AND muscle_group = ?"
        args.append(muscle_group.lower())
    sql += " ORDER BY times_logged DESC, name"
    with tx() as c:
        return [dict(r) for r in c.execute(sql, args)]


def get_exercise(exercise_id: int) -> dict:
    with tx() as c:
        r = c.execute("SELECT * FROM exercises WHERE id=?", (exercise_id,)).fetchone()
    if not r:
        raise NotFound(f"exercise {exercise_id} not found")
    return dict(r)


def create_exercise(name: str, muscle_group: str = "other", equipment: str = "other",
                    kind: str = "weight_reps", notes: str | None = None) -> dict:
    name = (name or "").strip()
    if not name:
        raise Invalid("name is required")
    if kind not in KINDS:
        raise Invalid(f"kind must be one of {KINDS}")
    with tx() as c:
        existing = c.execute("SELECT * FROM exercises WHERE name=?", (name,)).fetchone()
        if existing:
            raise Invalid(f"exercise {name!r} already exists (id {existing['id']})")
        cur = c.execute(
            "INSERT INTO exercises(name, muscle_group, equipment, kind, notes) VALUES (?,?,?,?,?)",
            (name, (muscle_group or "other").lower(), (equipment or "other").lower(), kind, notes),
        )
        eid = cur.lastrowid
    return get_exercise(eid)


def update_exercise(exercise_id: int, **fields) -> dict:
    allowed = {"name", "muscle_group", "equipment", "kind", "notes", "archived"}
    sets = {k: v for k, v in fields.items() if k in allowed and v is not None}
    if "kind" in sets and sets["kind"] not in KINDS:
        raise Invalid(f"kind must be one of {KINDS}")
    get_exercise(exercise_id)
    if sets:
        with tx() as c:
            c.execute(
                f"UPDATE exercises SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?",
                (*sets.values(), exercise_id),
            )
    return get_exercise(exercise_id)


def _resolve_exercise(c, item: dict, create_missing: bool) -> int:
    if item.get("exercise_id"):
        r = c.execute("SELECT id FROM exercises WHERE id=?", (item["exercise_id"],)).fetchone()
        if not r:
            raise Invalid(f"exercise_id {item['exercise_id']} not found")
        return r["id"]
    name = (item.get("exercise_name") or item.get("name") or "").strip()
    if not name:
        raise Invalid("each exercise needs exercise_id or exercise_name")
    r = c.execute("SELECT id FROM exercises WHERE name=?", (name,)).fetchone()
    if r:
        return r["id"]
    # Loose match: all words contained, single hit only.
    words = name.replace("(", " ").replace(")", " ").split()
    q = "SELECT id, name FROM exercises WHERE archived=0" + "".join(" AND name LIKE ?" for _ in words)
    hits = c.execute(q, [f"%{w}%" for w in words]).fetchall()
    if len(hits) == 1:
        return hits[0]["id"]
    norm = lambda t: sorted(t.lower().replace("(", " ").replace(")", " ").replace(",", " ").split())
    same = [h for h in hits if norm(h["name"]) == norm(name)]
    if len(same) == 1:
        return same[0]["id"]
    if create_missing:
        cur = c.execute(
            "INSERT INTO exercises(name, muscle_group, equipment, kind) VALUES (?,?,?,?)",
            (name, (item.get("muscle_group") or "other").lower(), "other",
             item.get("kind") if item.get("kind") in KINDS else "weight_reps"),
        )
        return cur.lastrowid
    options = ", ".join(f"{h['name']} (id {h['id']})" for h in hits[:8])
    raise Invalid(f"exercise {name!r} not found" + (f"; candidates: {options}" if hits else
                  "; pass create_missing=true to create it"))


# ---------------------------------------------------------------- workouts

def _workout_rows(c, workout_id: int) -> dict:
    w = c.execute("SELECT * FROM workouts WHERE id=?", (workout_id,)).fetchone()
    if not w:
        raise NotFound(f"workout {workout_id} not found")
    out = dict(w)
    exs = c.execute(
        """SELECT we.id, we.exercise_id, we.position, we.notes, e.name, e.kind, e.muscle_group
           FROM workout_exercises we JOIN exercises e ON e.id = we.exercise_id
           WHERE we.workout_id=? ORDER BY we.position""", (workout_id,)).fetchall()
    out["exercises"] = []
    volume = 0.0
    nsets = 0
    for ex in exs:
        sets = [dict(s) for s in c.execute(
            "SELECT id, position, set_type, weight_kg, reps, duration_s, rpe FROM sets "
            "WHERE workout_exercise_id=? ORDER BY position", (ex["id"],))]
        for s in sets:
            s.pop("id")
            s.pop("position")
            if s["set_type"] != "warmup":
                nsets += 1
                volume += (s["weight_kg"] or 0) * (s["reps"] or 0)
        e = dict(ex)
        e.pop("id")
        e.pop("position")
        e["sets"] = sets
        out["exercises"].append(e)
    out["total_volume_kg"] = round(volume, 1)
    out["total_sets"] = nsets
    if out["ended_at"]:
        try:
            a = datetime.fromisoformat(out["started_at"].replace("Z", "+00:00"))
            b = datetime.fromisoformat(out["ended_at"].replace("Z", "+00:00"))
            out["duration_min"] = max(0, round((b - a).total_seconds() / 60))
        except ValueError:
            out["duration_min"] = None
    else:
        out["duration_min"] = None
    return out


def get_workout(workout_id: int) -> dict:
    with tx() as c:
        return _workout_rows(c, workout_id)


def list_workouts(limit: int = 20, offset: int = 0, since: str | None = None,
                  until: str | None = None, exercise_id: int | None = None) -> list[dict]:
    sql = "SELECT w.id FROM workouts w WHERE 1=1"
    args: list[Any] = []
    if since:
        sql += " AND w.started_at >= ?"
        args.append(_norm_time(since, "since"))
    if until:
        sql += " AND w.started_at <= ?"
        args.append(_norm_time(until, "until"))
    if exercise_id:
        sql += " AND EXISTS (SELECT 1 FROM workout_exercises we WHERE we.workout_id=w.id AND we.exercise_id=?)"
        args.append(exercise_id)
    sql += " ORDER BY w.started_at DESC LIMIT ? OFFSET ?"
    args += [max(1, min(int(limit), 200)), max(0, int(offset))]
    with tx() as c:
        ids = [r[0] for r in c.execute(sql, args)]
        return [_workout_rows(c, i) for i in ids]


def _clean_set(s: dict, kind: str) -> tuple:
    st = s.get("set_type") or "normal"
    if st not in SET_TYPES:
        raise Invalid(f"set_type must be one of {SET_TYPES}")

    def num(key, cast):
        v = s.get(key)
        if v in (None, ""):
            return None
        try:
            v = cast(v)
        except (TypeError, ValueError) as e:
            raise Invalid(f"{key} must be a number") from e
        if v < 0:
            raise Invalid(f"{key} must not be negative")
        return v

    return (st, num("weight_kg", float), num("reps", int), num("duration_s", int), num("rpe", float))


def local_tz() -> ZoneInfo:
    try:
        return ZoneInfo(os.environ.get("IRONBOOK_TZ") or os.environ.get("TZ") or "UTC")
    except Exception:
        return ZoneInfo("UTC")


def local_date(iso_utc: str) -> str:
    dt = datetime.fromisoformat(iso_utc.replace("Z", "+00:00"))
    return dt.astimezone(local_tz()).date().isoformat()


def _auto_plan_day(c, started_iso: str) -> int | None:
    """Link a new workout to the active plan's session on the same local day, if exactly one is open."""
    rows = c.execute(
        """SELECT pd.id FROM plan_days pd JOIN plans p ON p.id = pd.plan_id
           WHERE p.active = 1 AND pd.date = ? AND pd.skipped = 0
             AND NOT EXISTS (SELECT 1 FROM workouts w WHERE w.plan_day_id = pd.id)""",
        (local_date(started_iso),)).fetchall()
    return rows[0]["id"] if len(rows) == 1 else None


def save_workout(data: dict, workout_id: int | None = None, create_missing: bool = False,
                 auto_link_plan: bool = True) -> dict:
    """Create (workout_id None) or fully replace a workout, including its exercises and sets."""
    name = (data.get("name") or "").strip() or "Workout"
    started = _norm_time(data.get("started_at"), "started_at") or now_iso()
    ended = _norm_time(data.get("ended_at"), "ended_at")
    if ended and ended < started:
        raise Invalid("ended_at is before started_at")
    exercises = data.get("exercises") or []
    if not isinstance(exercises, list):
        raise Invalid("exercises must be a list")
    with tx() as c:
        plan_day_id = data.get("plan_day_id")
        if plan_day_id and not c.execute("SELECT 1 FROM plan_days WHERE id=?", (plan_day_id,)).fetchone():
            raise Invalid(f"plan_day_id {plan_day_id} not found")
        if workout_id is None:
            if not plan_day_id and auto_link_plan:
                plan_day_id = _auto_plan_day(c, started)
            cur = c.execute(
                "INSERT INTO workouts(name, started_at, ended_at, notes, routine_id, plan_day_id) VALUES (?,?,?,?,?,?)",
                (name, started, ended, data.get("notes"), data.get("routine_id"), plan_day_id),
            )
            workout_id = cur.lastrowid
        else:
            row = c.execute("SELECT plan_day_id FROM workouts WHERE id=?", (workout_id,)).fetchone()
            if not row:
                raise NotFound(f"workout {workout_id} not found")
            if "plan_day_id" not in data:
                plan_day_id = row["plan_day_id"]
            c.execute(
                "UPDATE workouts SET name=?, started_at=?, ended_at=?, notes=?, routine_id=?, plan_day_id=? WHERE id=?",
                (name, started, ended, data.get("notes"), data.get("routine_id"), plan_day_id, workout_id),
            )
            c.execute("DELETE FROM workout_exercises WHERE workout_id=?", (workout_id,))
        for pos, item in enumerate(exercises):
            eid = _resolve_exercise(c, item, create_missing)
            kind = c.execute("SELECT kind FROM exercises WHERE id=?", (eid,)).fetchone()["kind"]
            cur = c.execute(
                "INSERT INTO workout_exercises(workout_id, exercise_id, position, notes) VALUES (?,?,?,?)",
                (workout_id, eid, pos, item.get("notes")),
            )
            weid = cur.lastrowid
            for spos, s in enumerate(item.get("sets") or []):
                c.execute(
                    "INSERT INTO sets(workout_exercise_id, position, set_type, weight_kg, reps, duration_s, rpe)"
                    " VALUES (?,?,?,?,?,?,?)",
                    (weid, spos, *_clean_set(s, kind)),
                )
        return _workout_rows(c, workout_id)


def delete_workout(workout_id: int) -> None:
    with tx() as c:
        cur = c.execute("DELETE FROM workouts WHERE id=?", (workout_id,))
        if cur.rowcount == 0:
            raise NotFound(f"workout {workout_id} not found")


# ---------------------------------------------------------------- history & stats

def exercise_history(exercise_id: int, limit: int = 20) -> dict:
    ex = get_exercise(exercise_id)
    with tx() as c:
        rows = c.execute(
            """SELECT w.id AS workout_id, w.name AS workout_name, w.started_at, we.id AS weid, we.notes
               FROM workout_exercises we JOIN workouts w ON w.id = we.workout_id
               WHERE we.exercise_id=? ORDER BY w.started_at DESC LIMIT ?""",
            (exercise_id, max(1, min(int(limit), 200)))).fetchall()
        sessions = []
        for r in rows:
            sets = [dict(s) for s in c.execute(
                "SELECT set_type, weight_kg, reps, duration_s, rpe FROM sets WHERE workout_exercise_id=? "
                "ORDER BY position", (r["weid"],))]
            work = [s for s in sets if s["set_type"] != "warmup"]
            best = max((e1rm(s["weight_kg"], s["reps"]) or 0 for s in work), default=0) or None
            sessions.append({
                "workout_id": r["workout_id"], "workout_name": r["workout_name"],
                "started_at": r["started_at"], "notes": r["notes"], "sets": sets,
                "best_e1rm_kg": best,
                "max_weight_kg": max((s["weight_kg"] or 0 for s in work), default=0) or None,
                "volume_kg": round(sum((s["weight_kg"] or 0) * (s["reps"] or 0) for s in work), 1),
                "max_reps": max((s["reps"] or 0 for s in work), default=0) or None,
                "max_duration_s": max((s["duration_s"] or 0 for s in work), default=0) or None,
            })
    return {"exercise": ex, "sessions": sessions, "records": (personal_records(exercise_id) or [None])[0]}


def previous_sets(exercise_id: int) -> list[dict]:
    """Sets from the most recent workout containing this exercise."""
    with tx() as c:
        r = c.execute(
            """SELECT we.id FROM workout_exercises we JOIN workouts w ON w.id=we.workout_id
               WHERE we.exercise_id=? ORDER BY w.started_at DESC LIMIT 1""", (exercise_id,)).fetchone()
        if not r:
            return []
        return [dict(s) for s in c.execute(
            "SELECT set_type, weight_kg, reps, duration_s, rpe FROM sets WHERE workout_exercise_id=? "
            "ORDER BY position", (r["id"],))]


def personal_records(exercise_id: int | None = None) -> list[dict]:
    sql = """SELECT e.id AS exercise_id, e.name, e.kind, s.weight_kg, s.reps, s.duration_s, w.started_at, w.id AS workout_id
             FROM sets s JOIN workout_exercises we ON we.id=s.workout_exercise_id
             JOIN workouts w ON w.id=we.workout_id JOIN exercises e ON e.id=we.exercise_id
             WHERE s.set_type != 'warmup'"""
    args: list[Any] = []
    if exercise_id:
        sql += " AND e.id=?"
        args.append(exercise_id)
    recs: dict[int, dict] = {}
    with tx() as c:
        for r in c.execute(sql, args):
            rec = recs.setdefault(r["exercise_id"], {
                "exercise_id": r["exercise_id"], "name": r["name"], "kind": r["kind"],
                "heaviest_weight": None, "best_e1rm": None, "most_reps": None,
                "longest_duration": None, "best_set_volume": None,
            })

            def upd(key, value, extra):
                if value and (rec[key] is None or value > rec[key]["value"]):
                    rec[key] = {"value": value, "date": r["started_at"], "workout_id": r["workout_id"], **extra}

            set_desc = {"weight_kg": r["weight_kg"], "reps": r["reps"]}
            upd("heaviest_weight", r["weight_kg"], set_desc)
            upd("best_e1rm", e1rm(r["weight_kg"], r["reps"]), set_desc)
            upd("most_reps", r["reps"], set_desc)
            upd("longest_duration", r["duration_s"], {})
            upd("best_set_volume", round((r["weight_kg"] or 0) * (r["reps"] or 0), 1), set_desc)
    out = sorted(recs.values(), key=lambda x: x["name"])
    return out


def stats(days: int = 30) -> dict:
    since = (datetime.now(timezone.utc) - timedelta(days=max(1, int(days)))).strftime("%Y-%m-%dT%H:%M:%SZ")
    with tx() as c:
        workouts = c.execute("SELECT id, started_at, ended_at FROM workouts WHERE started_at >= ?",
                             (since,)).fetchall()
        rows = c.execute(
            """SELECT w.started_at, e.muscle_group, s.weight_kg, s.reps
               FROM sets s JOIN workout_exercises we ON we.id=s.workout_exercise_id
               JOIN workouts w ON w.id=we.workout_id JOIN exercises e ON e.id=we.exercise_id
               WHERE w.started_at >= ? AND s.set_type != 'warmup'""", (since,)).fetchall()
        total_workouts = c.execute("SELECT COUNT(*) FROM workouts").fetchone()[0]
    by_muscle: dict[str, int] = {}
    weekly: dict[str, dict] = {}
    volume = 0.0
    for r in rows:
        by_muscle[r["muscle_group"]] = by_muscle.get(r["muscle_group"], 0) + 1
        v = (r["weight_kg"] or 0) * (r["reps"] or 0)
        volume += v
        d = datetime.fromisoformat(r["started_at"].replace("Z", "+00:00"))
        wk = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        w = weekly.setdefault(wk, {"week_start": wk, "sets": 0, "volume_kg": 0.0, "workouts": set()})
        w["sets"] += 1
        w["volume_kg"] += v
    for wo in workouts:
        d = datetime.fromisoformat(wo["started_at"].replace("Z", "+00:00"))
        wk = (d - timedelta(days=d.weekday())).strftime("%Y-%m-%d")
        weekly.setdefault(wk, {"week_start": wk, "sets": 0, "volume_kg": 0.0, "workouts": set()})["workouts"].add(wo["id"])
    durations = []
    for wo in workouts:
        if wo["ended_at"]:
            a = datetime.fromisoformat(wo["started_at"].replace("Z", "+00:00"))
            b = datetime.fromisoformat(wo["ended_at"].replace("Z", "+00:00"))
            durations.append((b - a).total_seconds() / 60)
    return {
        "days": days,
        "workouts": len(workouts),
        "all_time_workouts": total_workouts,
        "working_sets": len(rows),
        "volume_kg": round(volume, 1),
        "avg_duration_min": round(sum(durations) / len(durations)) if durations else None,
        "sets_by_muscle_group": dict(sorted(by_muscle.items(), key=lambda x: -x[1])),
        "weekly": [
            {**w, "volume_kg": round(w["volume_kg"], 1), "workouts": len(w["workouts"])}
            for w in sorted(weekly.values(), key=lambda x: x["week_start"])
        ],
    }


# ---------------------------------------------------------------- routines

def _routine_rows(c, routine_id: int) -> dict:
    r = c.execute("SELECT * FROM routines WHERE id=?", (routine_id,)).fetchone()
    if not r:
        raise NotFound(f"routine {routine_id} not found")
    out = dict(r)
    out["exercises"] = [dict(x) for x in c.execute(
        """SELECT re.exercise_id, e.name, e.kind, e.muscle_group, re.target_sets, re.target_reps,
                  re.target_weight_kg, re.notes
           FROM routine_exercises re JOIN exercises e ON e.id=re.exercise_id
           WHERE re.routine_id=? ORDER BY re.position""", (routine_id,))]
    return out


def list_routines() -> list[dict]:
    with tx() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM routines ORDER BY name")]
        return [_routine_rows(c, i) for i in ids]


def get_routine(routine_id: int) -> dict:
    with tx() as c:
        return _routine_rows(c, routine_id)


def save_routine(data: dict, routine_id: int | None = None, create_missing: bool = False) -> dict:
    name = (data.get("name") or "").strip()
    if not name:
        raise Invalid("name is required")
    with tx() as c:
        if routine_id is None:
            routine_id = c.execute("INSERT INTO routines(name, notes) VALUES (?,?)",
                                   (name, data.get("notes"))).lastrowid
        else:
            if not c.execute("SELECT 1 FROM routines WHERE id=?", (routine_id,)).fetchone():
                raise NotFound(f"routine {routine_id} not found")
            c.execute("UPDATE routines SET name=?, notes=? WHERE id=?", (name, data.get("notes"), routine_id))
            c.execute("DELETE FROM routine_exercises WHERE routine_id=?", (routine_id,))
        for pos, item in enumerate(data.get("exercises") or []):
            eid = _resolve_exercise(c, item, create_missing)
            c.execute(
                "INSERT INTO routine_exercises(routine_id, exercise_id, position, target_sets, target_reps,"
                " target_weight_kg, notes) VALUES (?,?,?,?,?,?,?)",
                (routine_id, eid, pos, int(item.get("target_sets") or 3),
                 str(item["target_reps"]) if item.get("target_reps") not in (None, "") else None,
                 item.get("target_weight_kg"), item.get("notes")),
            )
        return _routine_rows(c, routine_id)


def delete_routine(routine_id: int) -> None:
    with tx() as c:
        if c.execute("DELETE FROM routines WHERE id=?", (routine_id,)).rowcount == 0:
            raise NotFound(f"routine {routine_id} not found")


def export_all() -> dict:
    with tx() as c:
        ids = [r[0] for r in c.execute("SELECT id FROM workouts ORDER BY started_at")]
        workouts = [_workout_rows(c, i) for i in ids]
    return {"exported_at": now_iso(), "exercises": list_exercises(include_archived=True),
            "routines": list_routines(), "workouts": workouts}
