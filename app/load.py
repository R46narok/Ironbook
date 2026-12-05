"""Muscle heatmap (weekly sets per muscle) and hybrid load (lifting + running on one scale).

Muscles: every exercise maps to primary muscles (a working set counts 1) and secondary muscles
(counts 0.5). The map is inferred from the exercise name and muscle group; it can be overridden
per exercise (exercises.muscles, JSON {"primary": [...], "secondary": [...]}).

Hybrid load uses session-RPE load units (Foster): minutes x effort (RPE 1-10).
  lifting session  = duration (min) x average logged RPE (7 when none was logged)
  run / cardio     = Garmin training load x 2 when Garmin has one (a 30 min tempo run is ~120 -> ~240,
                     close to its session-RPE), otherwise minutes x an RPE estimated from heart-rate reserve
Spikes use the acute:chronic ratio: last 7 days against the average week of the 28 days before it.
"""
from __future__ import annotations

import json
import math
import re
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .db import tx
from .service import Invalid, NotFound, _resolve_exercise, local_tz

# ------------------------------------------------------------------ muscles
MUSCLES = {
    "chest": "Chest", "front_delts": "Front delts", "side_delts": "Side delts", "rear_delts": "Rear delts",
    "biceps": "Biceps", "triceps": "Triceps", "forearms": "Forearms", "abs": "Abs", "obliques": "Obliques",
    "traps": "Traps", "upper_back": "Upper back", "lats": "Lats", "lower_back": "Lower back",
    "glutes": "Glutes", "quads": "Quads", "hamstrings": "Hamstrings", "adductors": "Adductors", "calves": "Calves",
}
# Weekly working-set landmarks for growth (a common evidence-based range is ~10-20 hard sets per muscle).
TARGET_LOW, TARGET_HIGH = 10, 20
SECONDARY_WEIGHT = 0.5

# (regex on the lower-cased name, primary, secondary): first match wins.
RULES: list[tuple[str, list[str], list[str]]] = [
    (r"\brun|jog|cycl|bike|swim|rowing machine|\berg\b|\bwalk\b|walking$|elliptical|hike", [], []),
    (r"rear delt|reverse fly|face pull", ["rear_delts"], ["upper_back", "traps"]),
    (r"dragon", ["abs"], ["obliques"]),
    (r"handstand|pike", ["front_delts"], ["triceps", "side_delts"]),
    (r"close grip bench|diamond push|bench dip|jm press", ["triceps"], ["chest", "front_delts"]),
    (r"incline.*(press|bench)|(press|bench).*incline", ["chest", "front_delts"], ["triceps"]),
    (r"bench press|chest press|floor press|push ?up|pushup", ["chest"], ["triceps", "front_delts"]),
    (r"\bdips?\b|dip \(", ["chest", "triceps"], ["front_delts"]),
    (r"fly|flye|crossover|pec deck|butterfly", ["chest"], ["front_delts"]),
    (r"lateral raise|side raise|upright row", ["side_delts"], ["traps"]),
    (r"front raise", ["front_delts"], []),
    (r"overhead press|shoulder press|military|push press|arnold", ["front_delts"],
     ["side_delts", "triceps"]),
    (r"muscle up", ["lats"], ["triceps", "chest", "biceps"]),
    (r"chin ?up", ["lats", "biceps"], ["upper_back"]),
    (r"pull ?up|pulldown|pull-down|pullover", ["lats"], ["biceps", "upper_back"]),
    (r"row", ["upper_back", "lats"], ["biceps", "rear_delts"]),
    (r"shrug", ["traps"], []),
    (r"romanian|rdl|stiff|good morning", ["hamstrings", "glutes"], ["lower_back"]),
    (r"deadlift", ["hamstrings", "glutes", "lower_back"], ["quads", "traps", "forearms"]),
    (r"back extension|hyperextension|superman", ["lower_back"], ["glutes", "hamstrings"]),
    (r"hip thrust|glute", ["glutes"], ["hamstrings"]),
    (r"swing", ["glutes", "hamstrings"], ["lower_back"]),
    (r"leg curl|nordic|hamstring", ["hamstrings"], []),
    (r"leg extension", ["quads"], []),
    (r"split squat|lunge|step ?up", ["quads", "glutes"], ["adductors", "hamstrings"]),
    (r"squat|leg press|hack|box jump|sissy", ["quads"], ["glutes", "adductors"]),
    (r"adduct", ["adductors"], []),
    (r"tibialis|calf|calves", ["calves"], []),
    (r"hammer curl|reverse curl", ["biceps", "forearms"], []),
    (r"farmer|carry", ["forearms", "traps"], ["abs"]),
    (r"wrist|grip", ["forearms"], []),
    (r"curl", ["biceps"], ["forearms"]),
    (r"tricep|skull|pushdown|kickback", ["triceps"], []),
    (r"twist|oblique|side plank|woodchop|pallof", ["obliques"], ["abs"]),
    (r"crunch|sit ?up|leg raise|knee raise|plank|ab wheel|rollout|dragon flag|hollow|l-sit|v-up", ["abs"],
     ["obliques"]),
]
GROUP_FALLBACK = {
    "chest": (["chest"], ["triceps", "front_delts"]), "back": (["lats", "upper_back"], ["biceps"]),
    "shoulders": (["front_delts", "side_delts"], []), "biceps": (["biceps"], []), "triceps": (["triceps"], []),
    "forearms": (["forearms"], []), "core": (["abs"], ["obliques"]), "traps": (["traps"], []),
    "quads": (["quads"], ["glutes"]), "hamstrings": (["hamstrings"], []), "glutes": (["glutes"], ["hamstrings"]),
    "calves": (["calves"], []), "full_body": (["quads", "glutes"], ["upper_back"]),
}


def infer_muscles(name: str, muscle_group: str) -> dict:
    n = (name or "").lower()
    if muscle_group == "cardio":
        return {"primary": [], "secondary": []}
    for pat, prim, sec in RULES:
        if re.search(pat, n):
            return {"primary": list(prim), "secondary": list(sec)}
    prim, sec = GROUP_FALLBACK.get(muscle_group, ([], []))
    return {"primary": list(prim), "secondary": list(sec)}


def muscles_for(row: Any) -> dict:
    """The exercise's muscle map: its stored override, else the inferred one."""
    raw = row["muscles"] if "muscles" in row.keys() else None
    if raw:
        try:
            m = json.loads(raw)
            return {"primary": m.get("primary") or [], "secondary": m.get("secondary") or [], "custom": True}
        except ValueError:
            pass
    return {**infer_muscles(row["name"], row["muscle_group"]), "custom": False}


def _check_muscles(names: list[str] | None, field: str) -> list[str]:
    out = []
    for m in names or []:
        key = str(m).strip().lower().replace(" ", "_").replace("-", "_")
        key = {"delts": "front_delts", "shoulders": "front_delts", "back": "upper_back", "core": "abs",
               "rear_delt": "rear_delts", "side_delt": "side_delts", "front_delt": "front_delts",
               "glute": "glutes", "quad": "quads", "hamstring": "hamstrings", "calf": "calves",
               "lat": "lats", "trap": "traps", "oblique": "obliques", "bicep": "biceps", "tricep": "triceps",
               "forearm": "forearms", "lower_back_erectors": "lower_back", "erectors": "lower_back"}.get(key, key)
        if key not in MUSCLES:
            raise Invalid(f"unknown muscle '{m}' in {field}; use one of: {', '.join(MUSCLES)}")
        if key not in out:
            out.append(key)
    return out


def set_exercise_muscles(exercise: int | str, primary: list[str] | None, secondary: list[str] | None,
                         reset: bool = False) -> dict:
    with tx() as c:
        if isinstance(exercise, int) or str(exercise).isdigit():
            eid = int(exercise)
        else:
            eid = _resolve_exercise(c, {"exercise_name": exercise}, False)
        row = c.execute("SELECT * FROM exercises WHERE id=?", (eid,)).fetchone()
        if not row:
            raise NotFound(f"exercise {exercise} not found")
        if reset:
            c.execute("UPDATE exercises SET muscles=NULL WHERE id=?", (eid,))
        else:
            p, s = _check_muscles(primary, "primary"), _check_muscles(secondary, "secondary")
            s = [m for m in s if m not in p]
            c.execute("UPDATE exercises SET muscles=? WHERE id=?",
                      (json.dumps({"primary": p, "secondary": s}), eid))
        row = c.execute("SELECT * FROM exercises WHERE id=?", (eid,)).fetchone()
    return {"id": row["id"], "name": row["name"], **muscles_for(row)}


def exercise_muscle_list() -> list[dict]:
    with tx() as c:
        rows = c.execute("SELECT * FROM exercises WHERE archived=0 ORDER BY name").fetchall()
    return [{"id": r["id"], "name": r["name"], "muscle_group": r["muscle_group"], **muscles_for(r)} for r in rows]


def _local_day(iso: str) -> date:
    return datetime.fromisoformat(iso.replace("Z", "+00:00")).astimezone(local_tz()).date()


def _utc(d: date) -> str:
    """Start of a local day as a UTC ISO string (for comparing with stored started_at)."""
    return datetime(d.year, d.month, d.day, tzinfo=local_tz()).astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def today() -> date:
    return datetime.now(local_tz()).date()


def _status(sets: float) -> str:
    if sets <= 0:
        return "none"
    if sets < TARGET_LOW / 2:
        return "low"
    if sets < TARGET_LOW:
        return "building"
    if sets <= TARGET_HIGH:
        return "optimal"
    return "high"


def muscle_volume(days: int = 7, end: str | None = None, compare_weeks: int = 4) -> dict:
    """Weighted working sets per muscle over the last `days` days (ending `end`, default today), with the
    average for the same window length over the `compare_weeks` windows before it."""
    days = max(1, min(int(days), 90))
    last = date.fromisoformat(end) if end else today()
    first = last - timedelta(days=days - 1)
    hist_first = first - timedelta(days=days * compare_weeks)
    with tx() as c:
        rows = c.execute(
            """SELECT w.started_at, e.id AS eid, e.name, e.muscle_group, e.muscles, COUNT(*) AS n
               FROM sets s JOIN workout_exercises we ON we.id=s.workout_exercise_id
               JOIN workouts w ON w.id=we.workout_id JOIN exercises e ON e.id=we.exercise_id
               WHERE w.started_at >= ? AND w.started_at < ? AND s.set_type != 'warmup'
               GROUP BY w.id, e.id""",
            (_utc(hist_first), _utc(last + timedelta(days=1)))).fetchall()
    cur = {m: {"sets": 0.0, "direct": 0, "indirect": 0, "exercises": {}} for m in MUSCLES}
    hist = {m: 0.0 for m in MUSCLES}
    for r in rows:
        mm = muscles_for(r)
        in_window = _local_day(r["started_at"]) >= first
        for m, wgt in [(m, 1.0) for m in mm["primary"]] + [(m, SECONDARY_WEIGHT) for m in mm["secondary"]]:
            if m not in cur:
                continue
            if in_window:
                cur[m]["sets"] += r["n"] * wgt
                cur[m]["direct" if wgt == 1 else "indirect"] += r["n"]
                cur[m]["exercises"][r["name"]] = cur[m]["exercises"].get(r["name"], 0) + r["n"]
            else:
                hist[m] += r["n"] * wgt
    muscles = []
    for m, label in MUSCLES.items():
        v = cur[m]
        avg = hist[m] / compare_weeks
        muscles.append({
            "muscle": m, "label": label, "sets": round(v["sets"], 1), "direct_sets": v["direct"],
            "indirect_sets": v["indirect"], "avg_prev": round(avg, 1), "status": _status(v["sets"] * 7 / days),
            "top_exercises": [{"name": k, "sets": n} for k, n in sorted(v["exercises"].items(), key=lambda x: -x[1])[:3]],
        })
    weekly_scale = 7 / days
    lagging = sorted([x for x in muscles if x["sets"] * weekly_scale < TARGET_LOW], key=lambda x: x["sets"])
    return {
        "from": first.isoformat(), "to": last.isoformat(), "days": days,
        "target_sets_per_week": [TARGET_LOW, TARGET_HIGH], "secondary_weight": SECONDARY_WEIGHT,
        "muscles": muscles,
        "lagging": [x["muscle"] for x in lagging],
        "max_sets": max([x["sets"] for x in muscles] + [1]),
    }


def heatmap_markdown(d: dict) -> str:
    icon = {"none": "⬜", "low": "🟦", "building": "🟨", "optimal": "🟩", "high": "🟥"}
    lines = [f"**Weekly sets per muscle, {d['from']} → {d['to']}** (primary set = 1, secondary = "
             f"{d['secondary_weight']}; target {d['target_sets_per_week'][0]}-{d['target_sets_per_week'][1]}/week)",
             "", "| | Muscle | Sets | Prev avg | Top exercises |", "|---|---|---:|---:|---|"]
    for m in sorted(d["muscles"], key=lambda x: -x["sets"]):
        tops = ", ".join(f"{t['name']} ×{t['sets']}" for t in m["top_exercises"])
        lines.append(f"| {icon[m['status']]} | {m['label']} | {m['sets']:g} | {m['avg_prev']:g} | {tops} |")
    if d["lagging"]:
        lines += ["", "Below target: " + ", ".join(MUSCLES[m] for m in d["lagging"])]
    return "\n".join(lines)


# ------------------------------------------------------------------ cardio + hybrid load
RUN_TYPES = re.compile(r"run")
HR_MAX_DEFAULT, HR_REST_DEFAULT = 201, 50
DEFAULT_LIFT_RPE = 7.0


def import_cardio(activities: list[dict]) -> dict:
    """Upsert cardio activities (from Garmin or typed in). Keyed by (source, external_id) when given."""
    added = updated = 0
    with tx() as c:
        for a in activities:
            started = a.get("started_at") or a.get("start_time_gmt")
            if not started:
                raise Invalid("each activity needs started_at (UTC ISO time)")
            started = started.replace(" ", "T")
            if not started.endswith("Z") and "+" not in started[10:]:
                started = started.split(".")[0] + "Z"
            dur = a.get("duration_s") or a.get("duration_seconds")
            if dur is None and a.get("duration_min") is not None:
                dur = float(a["duration_min"]) * 60
            if not dur:
                raise Invalid("each activity needs duration_s or duration_min")
            sport = (a.get("sport") or a.get("type") or "running").lower()
            vals = (sport, a.get("name"), started, float(dur), a.get("distance_m") or a.get("distance_meters"),
                    a.get("avg_hr") or a.get("avg_hr_bpm"), a.get("max_hr") or a.get("max_hr_bpm"),
                    a.get("training_load"), a.get("rpe"), a.get("notes"))
            src, ext = a.get("source") or "manual", a.get("external_id") or a.get("id")
            ext = str(ext) if ext is not None else None
            row = c.execute("SELECT id FROM cardio WHERE source=? AND external_id=?", (src, ext)).fetchone() if ext else None
            if row:
                c.execute("""UPDATE cardio SET sport=?, name=?, started_at=?, duration_s=?, distance_m=?, avg_hr=?,
                             max_hr=?, training_load=?, rpe=?, notes=? WHERE id=?""", vals + (row["id"],))
                updated += 1
            else:
                c.execute("""INSERT INTO cardio(sport, name, started_at, duration_s, distance_m, avg_hr, max_hr,
                             training_load, rpe, notes, source, external_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)""",
                          vals + (src, ext))
                added += 1
    return {"added": added, "updated": updated}


def list_cardio(days: int = 90) -> list[dict]:
    since = _utc(today() - timedelta(days=days))
    with tx() as c:
        rows = c.execute("SELECT * FROM cardio WHERE started_at >= ? ORDER BY started_at DESC", (since,)).fetchall()
    hr = _hr_bounds()
    return [{**dict(r), "load": round(_cardio_load(dict(r), hr))} for r in rows]


def delete_cardio(cid: int) -> None:
    with tx() as c:
        if not c.execute("DELETE FROM cardio WHERE id=?", (cid,)).rowcount:
            raise NotFound(f"cardio activity {cid} not found")


def _hr_bounds() -> tuple[float, float]:
    with tx() as c:
        r = c.execute("SELECT AVG(resting_hr) FROM (SELECT resting_hr FROM readiness WHERE resting_hr IS NOT NULL "
                      "ORDER BY date DESC LIMIT 14)").fetchone()
    return HR_MAX_DEFAULT, (r[0] or HR_REST_DEFAULT)


def _cardio_load(a: dict, hr: tuple[float, float]) -> float:
    if a.get("training_load"):
        return float(a["training_load"]) * 2
    minutes = (a.get("duration_s") or 0) / 60
    if a.get("rpe"):
        return minutes * float(a["rpe"])
    if a.get("avg_hr"):
        hrr = (float(a["avg_hr"]) - hr[1]) / max(1, hr[0] - hr[1])
        return minutes * max(1.0, min(10.0, (hrr - 0.3) * 15))
    return minutes * 5


def _lifting_sessions(c, since: str) -> list[dict]:
    rows = c.execute(
        """SELECT w.id, w.started_at, w.ended_at,
                  SUM(CASE WHEN s.set_type!='warmup' AND e.muscle_group!='cardio' THEN 1 ELSE 0 END) AS sets,
                  SUM(CASE WHEN s.set_type!='warmup' THEN COALESCE(s.weight_kg,0)*COALESCE(s.reps,0) ELSE 0 END) AS tonnage,
                  AVG(CASE WHEN s.set_type!='warmup' THEN s.rpe END) AS rpe
           FROM workouts w JOIN workout_exercises we ON we.workout_id=w.id
           JOIN exercises e ON e.id=we.exercise_id JOIN sets s ON s.workout_exercise_id=we.id
           WHERE w.started_at >= ? GROUP BY w.id""", (since,)).fetchall()
    out = []
    for r in rows:
        if not r["sets"]:
            continue  # cardio-only entries (e.g. an imported "Running" workout) are not lifting
        minutes = None
        if r["ended_at"]:
            a = datetime.fromisoformat(r["started_at"].replace("Z", "+00:00"))
            b = datetime.fromisoformat(r["ended_at"].replace("Z", "+00:00"))
            minutes = (b - a).total_seconds() / 60
        if not minutes or minutes < 5 or minutes > 180:
            minutes = min(150, 3.5 * r["sets"])  # ~3.5 min per working set incl. rest
        rpe = r["rpe"] or DEFAULT_LIFT_RPE
        out.append({"id": r["id"], "day": _local_day(r["started_at"]), "minutes": minutes, "rpe": rpe,
                    "load": minutes * rpe, "tonnage": r["tonnage"] or 0, "sets": r["sets"]})
    return out


def _week_start(d: date) -> date:
    return d - timedelta(days=d.weekday())


def hybrid_load(weeks: int = 12) -> dict:
    weeks = max(4, min(int(weeks), 52))
    t = today()
    first_week = _week_start(t) - timedelta(weeks=weeks - 1)
    since_day = min(first_week, t - timedelta(days=35))
    since = _utc(since_day)
    hr = _hr_bounds()
    with tx() as c:
        lifts = _lifting_sessions(c, since)
        cardio = [dict(r) for r in c.execute("SELECT * FROM cardio WHERE started_at >= ?", (since,)).fetchall()]
    events = [{"day": s["day"], "kind": "lifting", "load": s["load"], "tonnage": s["tonnage"]} for s in lifts]
    for a in cardio:
        kind = "running" if RUN_TYPES.search(a["sport"] or "") else "other_cardio"
        events.append({"day": _local_day(a["started_at"]), "kind": kind, "load": _cardio_load(a, hr),
                       "km": (a["distance_m"] or 0) / 1000})

    rows = []
    for i in range(weeks):
        ws = first_week + timedelta(weeks=i)
        we = ws + timedelta(days=6)
        ev = [e for e in events if ws <= e["day"] <= we]
        row = {"week_start": ws.isoformat(), "current": ws == _week_start(t),
               "lifting": round(sum(e["load"] for e in ev if e["kind"] == "lifting")),
               "running": round(sum(e["load"] for e in ev if e["kind"] == "running")),
               "other_cardio": round(sum(e["load"] for e in ev if e["kind"] == "other_cardio")),
               "lifting_sessions": sum(1 for e in ev if e["kind"] == "lifting"),
               "runs": sum(1 for e in ev if e["kind"] == "running"),
               "tonnage_kg": round(sum(e.get("tonnage", 0) for e in ev)),
               "run_km": round(sum(e.get("km", 0) for e in ev if e["kind"] == "running"), 1)}
        row["total"] = row["lifting"] + row["running"] + row["other_cardio"]
        rows.append(row)
    for i, r in enumerate(rows):
        prev = rows[i - 1]["total"] if i else None
        r["change_pct"] = round((r["total"] - prev) / prev * 100) if prev else None
        r["spike"] = bool(prev and not r["current"] and r["total"] > prev * 1.3 and r["total"] - prev >= 250)

    def window(a: date, b: date, kind: str | None = None) -> float:
        return sum(e["load"] for e in events if a <= e["day"] <= b and (kind is None or e["kind"] == kind))

    acute = window(t - timedelta(days=6), t)
    chronic = window(t - timedelta(days=34), t - timedelta(days=7)) / 4
    acwr = round(acute / chronic, 2) if chronic > 0 else None
    jump = acute - chronic
    if acwr is None:
        status, msg = "unknown", "Not enough history yet to judge load changes."
    elif chronic < 150 and acwr > 1.3:
        status, msg = "returning", ("Coming back after a light month: even normal sessions look like a big jump. "
                                    "Build up over 2-3 weeks rather than going straight to full volume.")
    elif acwr > 1.5 and jump >= 250:
        status, msg = "spike", "Load spike: the last 7 days are well above your usual week. Injury risk is higher; consider an easier day or a shorter run."
    elif acwr > 1.3 and jump >= 250:
        status, msg = "caution", "Load is climbing fast compared with your usual week. Keep the next sessions moderate."
    elif acwr < 0.8:
        status, msg = "low", "Lighter than your usual week: fine for a deload, otherwise there is room to build."
    else:
        status, msg = "steady", "Load is in line with what you're used to."
    parts = {k: round(window(t - timedelta(days=6), t, k)) for k in ("lifting", "running", "other_cardio")}
    chronic_parts = {k: round(window(t - timedelta(days=34), t - timedelta(days=7), k) / 4)
                     for k in ("lifting", "running", "other_cardio")}
    return {
        "weeks": rows,
        "current": {"acute_7d": round(acute), "chronic_weekly_avg": round(chronic), "acwr": acwr, "status": status,
                    "message": msg, "acute_by_kind": parts, "chronic_by_kind": chronic_parts},
        "units": "session-RPE load units (minutes x effort)",
        "method": ("Lifting = session minutes x average RPE (7 if none logged). Runs = Garmin training load x 2, "
                   "or minutes x an RPE estimated from heart rate. Spike check compares the last 7 days with the "
                   "average week of the 4 weeks before: above 1.3 is a caution, above 1.5 a spike."),
        "last_cardio_sync": _last_sync(),
    }


def _last_sync() -> str | None:
    with tx() as c:
        r = c.execute("SELECT MAX(created_at) FROM cardio WHERE source='garmin'").fetchone()
    return r[0]


def hybrid_markdown(d: dict) -> str:
    cur = d["current"]
    lines = [f"**Hybrid load** ({d['units']})", "",
             f"Last 7 days: **{cur['acute_7d']}** (lifting {cur['acute_by_kind']['lifting']}, running "
             f"{cur['acute_by_kind']['running']}, other {cur['acute_by_kind']['other_cardio']}) vs usual week "
             f"**{cur['chronic_weekly_avg']}** → ratio **{cur['acwr'] if cur['acwr'] is not None else 'n/a'}** "
             f"({cur['status']}). {cur['message']}", "",
             "| Week of | Lifting | Running | Other | Total | Δ | Tonnage | Run km |", "|---|---:|---:|---:|---:|---:|---:|---:|"]
    for w in d["weeks"]:
        ch = f"{w['change_pct']:+d}%" if w["change_pct"] is not None else ""
        flag = " ⚠️" if w["spike"] else (" (so far)" if w["current"] else "")
        lines.append(f"| {w['week_start']}{flag} | {w['lifting']} | {w['running']} | {w['other_cardio']} | "
                     f"{w['total']} | {ch} | {w['tonnage_kg']:,} kg | {w['run_km']} |")
    lines += ["", d["method"]]
    return "\n".join(lines)
