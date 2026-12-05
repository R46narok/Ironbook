"""Training plans: multi-week schedules of planned sessions with targets, progression and adherence."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any

from .db import tx
from .service import Invalid, NotFound, _resolve_exercise, local_tz, previous_sets

WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]


def today() -> date:
    return datetime.now(local_tz()).date()


def _parse_date(v: Any, field: str) -> date:
    if isinstance(v, date):
        return v
    try:
        return date.fromisoformat(str(v)[:10])
    except ValueError as e:
        raise Invalid(f"{field}: expected YYYY-MM-DD, got {v!r}") from e


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _round(v: float, step: float) -> float:
    if not step:
        return round(v, 2)
    return round(round(v / step) * step, 2)


def progressed_weight(base: float | None, week: int, prog: dict, increment_kg: float | None = None) -> float | None:
    """Target load for `week` (1-based) from the week-1 load and the plan's progression rule.

    Each non-deload week before `week` adds increment_kg (or the per-exercise override) and/or
    weight_increment_pct. Every `deload_every`-th week is reduced by deload_pct.
    """
    if base is None:
        return None
    every = int(prog.get("deload_every") or 0)
    is_deload = lambda k: every > 0 and k % every == 0  # noqa: E731
    steps = sum(1 for k in range(1, week) if not is_deload(k))
    inc = increment_kg if increment_kg is not None else float(prog.get("weight_increment_kg") or 0)
    pct = float(prog.get("weight_increment_pct") or 0)
    v = (base + inc * steps) * (1 + pct / 100) ** steps
    if is_deload(week):
        v *= 1 - float(prog.get("deload_pct") if prog.get("deload_pct") is not None else 10) / 100
    return _round(v, float(prog.get("round_to_kg") if prog.get("round_to_kg") is not None else 2.5))


# ------------------------------------------------------------------ reading

def _day_exercises(c, day_id: int) -> list[dict]:
    return [dict(r) for r in c.execute(
        """SELECT pde.exercise_id, e.name, e.kind, e.muscle_group, pde.sets, pde.reps, pde.weight_kg,
                  pde.rpe, pde.rest_s, pde.notes
           FROM plan_day_exercises pde JOIN exercises e ON e.id = pde.exercise_id
           WHERE pde.plan_day_id=? ORDER BY pde.position""", (day_id,))]


def _status(d: dict, t: date) -> str:
    if d["workout_ids"]:
        return "done"
    if d["skipped"]:
        return "skipped"
    dd = date.fromisoformat(d["date"])
    return "today" if dd == t else "missed" if dd < t else "upcoming"


def _plan_rows(c, plan_id: int, include_exercises: bool = True) -> dict:
    p = c.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
    if not p:
        raise NotFound(f"plan {plan_id} not found")
    plan = dict(p)
    plan["active"] = bool(plan["active"])
    plan["archived"] = bool(plan["archived"])
    start = date.fromisoformat(plan["start_date"])
    end = start + timedelta(days=7 * plan["weeks"] - 1)
    plan["end_date"] = end.isoformat()
    t = today()
    days = []
    for r in c.execute("SELECT * FROM plan_days WHERE plan_id=? ORDER BY date", (plan_id,)):
        d = dict(r)
        d["skipped"] = bool(d["skipped"])
        dd = date.fromisoformat(d["date"])
        d["week"] = (dd - start).days // 7 + 1
        d["weekday"] = WEEKDAYS[dd.weekday()]
        d["workout_ids"] = [w[0] for w in c.execute(
            "SELECT id FROM workouts WHERE plan_day_id=? ORDER BY started_at", (d["id"],))]
        d.pop("plan_id")
        d["status"] = _status(d, t)
        if include_exercises:
            d["exercises"] = _day_exercises(c, d["id"])
        else:
            d["exercise_count"] = c.execute(
                "SELECT COUNT(*) FROM plan_day_exercises WHERE plan_day_id=?", (d["id"],)).fetchone()[0]
        days.append(d)
    weeks = []
    for w in range(1, plan["weeks"] + 1):
        ws = start + timedelta(days=7 * (w - 1))
        weeks.append({"week": w, "start": ws.isoformat(), "days": [d for d in days if d["week"] == w]})
    counts = {k: sum(1 for d in days if d["status"] == k) for k in ("done", "missed", "skipped", "today", "upcoming")}
    due = counts["done"] + counts["missed"]
    plan["summary"] = {
        "sessions": len(days), **counts,
        "adherence_pct": round(100 * counts["done"] / due) if due else None,
        "current_week": ((t - start).days // 7 + 1) if start <= t <= end else None,
        "finished": t > end,
    }
    plan["today"] = next((d for d in days if d["date"] == t.isoformat()), None)
    plan["next_session"] = next((d for d in days if d["date"] > t.isoformat() and not d["skipped"]), None)
    plan["weeks_detail"] = weeks
    return plan


def list_plans(include_archived: bool = False) -> list[dict]:
    with tx() as c:
        ids = [r[0] for r in c.execute(
            "SELECT id FROM plans" + ("" if include_archived else " WHERE archived=0") +
            " ORDER BY active DESC, start_date DESC")]
        out = []
        for i in ids:
            p = _plan_rows(c, i, include_exercises=False)
            p.pop("weeks_detail")
            out.append(p)
        return out


def _active_id(c) -> int:
    r = c.execute("SELECT id FROM plans WHERE active=1 ORDER BY id DESC LIMIT 1").fetchone()
    if not r:
        raise NotFound("no active plan")
    return r[0]


def get_plan(plan_id: int | None = None, include_exercises: bool = True) -> dict:
    with tx() as c:
        return _plan_rows(c, plan_id or _active_id(c), include_exercises)


def get_plan_day(day_id: int) -> dict:
    with tx() as c:
        r = c.execute("SELECT plan_id FROM plan_days WHERE id=?", (day_id,)).fetchone()
        if not r:
            raise NotFound(f"plan day {day_id} not found")
        plan = _plan_rows(c, r[0])
    day = next(d for w in plan["weeks_detail"] for d in w["days"] if d["id"] == day_id)
    day["plan"] = {"id": plan["id"], "name": plan["name"], "weeks": plan["weeks"]}
    return day


def session_for(day: dict) -> dict:
    """A planned day plus what was lifted last time for each exercise (for coaching / pre-filling)."""
    for e in day.get("exercises", []):
        prev = [s for s in previous_sets(e["exercise_id"]) if s["set_type"] != "warmup"]
        e["last_time"] = [{k: s[k] for k in ("weight_kg", "reps", "duration_s", "rpe") if s[k] is not None} for s in prev]
    from .progress import suggest_for_day  # local import: progress imports service, not plans
    return suggest_for_day(day)


def todays_session(plan_id: int | None = None) -> dict:
    plan = get_plan(plan_id)
    out = {"plan": {"id": plan["id"], "name": plan["name"], "week": plan["summary"]["current_week"],
                    "weeks": plan["weeks"]}, "date": today().isoformat()}
    if plan["today"]:
        out["today"] = session_for(plan["today"])
    else:
        out["today"] = None
        out["rest_day"] = True
    out["next_session"] = session_for(plan["next_session"]) if plan["next_session"] else None
    return out


# ------------------------------------------------------------------ writing

def _write_day_exercises(c, day_id: int, items: list[dict], create_missing: bool) -> None:
    c.execute("DELETE FROM plan_day_exercises WHERE plan_day_id=?", (day_id,))
    for pos, it in enumerate(items or []):
        eid = _resolve_exercise(c, it, create_missing)
        reps = it.get("reps", it.get("target_reps"))
        c.execute(
            "INSERT INTO plan_day_exercises(plan_day_id, exercise_id, position, sets, reps, weight_kg, rpe, rest_s, notes)"
            " VALUES (?,?,?,?,?,?,?,?,?)",
            (day_id, eid, pos, int(it.get("sets") or it.get("target_sets") or 3),
             str(reps) if reps not in (None, "") else None,
             _num(it.get("weight_kg", it.get("target_weight_kg"))), _num(it.get("rpe")),
             int(it["rest_s"]) if it.get("rest_s") else None, it.get("notes")),
        )


def _num(v):
    if v in (None, ""):
        return None
    try:
        return float(v)
    except (TypeError, ValueError) as e:
        raise Invalid(f"not a number: {v!r}") from e


def _template_exercises(c, slot: dict) -> list[dict]:
    if slot.get("exercises"):
        return slot["exercises"]
    if slot.get("routine_id"):
        rows = c.execute(
            "SELECT exercise_id, target_sets AS sets, target_reps AS reps, target_weight_kg AS weight_kg, notes "
            "FROM routine_exercises WHERE routine_id=? ORDER BY position", (slot["routine_id"],)).fetchall()
        if not rows:
            raise Invalid(f"routine {slot['routine_id']} not found or empty")
        return [dict(r) for r in rows]
    return []


def _weekday_index(v) -> int:
    if isinstance(v, int) or str(v).isdigit():
        i = int(v)
        if not 1 <= i <= 7:
            raise Invalid("weekday must be 1 (Mon) .. 7 (Sun)")
        return i - 1
    key = str(v).strip()[:3].title()
    if key not in WEEKDAYS:
        raise Invalid(f"weekday {v!r} not understood; use 1-7 or Mon..Sun")
    return WEEKDAYS.index(key)


FULL_DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def create_plan(data: dict, create_missing: bool = False) -> dict:
    """Create a plan and generate every session from a weekly schedule + progression rule."""
    name = (data.get("name") or "").strip()
    if not name:
        raise Invalid("name is required")
    weeks = int(data.get("weeks") or 4)
    if not 1 <= weeks <= 52:
        raise Invalid("weeks must be 1..52")
    start = _monday(_parse_date(data.get("start_date") or today(), "start_date"))
    schedule = data.get("schedule") or []
    first_day = today() if not data.get("include_past") else start
    prog = data.get("progression") or {}
    with tx() as c:
        if data.get("activate", True):
            c.execute("UPDATE plans SET active=0")
        pid = c.execute(
            "INSERT INTO plans(name, goal, notes, start_date, weeks, active) VALUES (?,?,?,?,?,?)",
            (name, data.get("goal"), data.get("notes"), start.isoformat(), weeks, 1 if data.get("activate", True) else 0),
        ).lastrowid
        seen = set()
        for slot in schedule:
            wd = _weekday_index(slot.get("weekday"))
            if wd in seen:
                raise Invalid(f"two sessions on {WEEKDAYS[wd]}; one session per weekday")
            seen.add(wd)
            template = _template_exercises(c, slot)
            for w in range(1, weeks + 1):
                if slot.get("weeks") and w not in slot["weeks"]:
                    continue
                d = start + timedelta(days=7 * (w - 1) + wd)
                if d < first_day:
                    continue  # don't schedule sessions that were already in the past when the plan was made
                day_id = c.execute(
                    "INSERT INTO plan_days(plan_id, date, name, notes) VALUES (?,?,?,?)",
                    (pid, d.isoformat(), slot.get("name") or FULL_DAYS[wd], slot.get("notes")),
                ).lastrowid
                items = []
                for e in template:
                    it = dict(e)
                    base = _num(it.get("weight_kg", it.get("target_weight_kg")))
                    it["weight_kg"] = progressed_weight(base, w, prog, _num(it.get("increment_kg")))
                    items.append(it)
                _write_day_exercises(c, day_id, items, create_missing)
        return _plan_rows(c, pid)


def update_plan(plan_id: int, **fields) -> dict:
    with tx() as c:
        p = c.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
        if not p:
            raise NotFound(f"plan {plan_id} not found")
        sets: dict[str, Any] = {}
        for k in ("name", "goal", "notes"):
            if fields.get(k) is not None:
                sets[k] = fields[k]
        if fields.get("weeks") is not None:
            weeks = int(fields["weeks"])
            if not 1 <= weeks <= 52:
                raise Invalid("weeks must be 1..52")
            end = date.fromisoformat(p["start_date"]) + timedelta(days=7 * weeks)
            c.execute("DELETE FROM plan_days WHERE plan_id=? AND date>=?", (plan_id, end.isoformat()))
            sets["weeks"] = weeks
        if fields.get("archived") is not None:
            sets["archived"] = 1 if fields["archived"] else 0
            if fields["archived"]:
                sets["active"] = 0
        if fields.get("active") is not None:
            if fields["active"]:
                c.execute("UPDATE plans SET active=0")
            sets["active"] = 1 if fields["active"] else 0
        if sets:
            c.execute(f"UPDATE plans SET {', '.join(f'{k}=?' for k in sets)} WHERE id=?", (*sets.values(), plan_id))
        return _plan_rows(c, plan_id)


def delete_plan(plan_id: int) -> None:
    with tx() as c:
        if c.execute("DELETE FROM plans WHERE id=?", (plan_id,)).rowcount == 0:
            raise NotFound(f"plan {plan_id} not found")


def set_plan_day(plan_id: int, day_date: str, name: str | None = None, exercises: list[dict] | None = None,
                 notes: str | None = None, create_missing: bool = False) -> dict:
    """Create or replace the session on a date (must fall inside the plan)."""
    d = _parse_date(day_date, "date")
    with tx() as c:
        p = c.execute("SELECT * FROM plans WHERE id=?", (plan_id,)).fetchone()
        if not p:
            raise NotFound(f"plan {plan_id} not found")
        start = date.fromisoformat(p["start_date"])
        if not start <= d < start + timedelta(days=7 * p["weeks"]):
            raise Invalid(f"{d} is outside the plan ({start} .. {start + timedelta(days=7 * p['weeks'] - 1)})")
        row = c.execute("SELECT id FROM plan_days WHERE plan_id=? AND date=?", (plan_id, d.isoformat())).fetchone()
        if row:
            day_id = row[0]
            c.execute("UPDATE plan_days SET name=COALESCE(?, name), notes=COALESCE(?, notes) WHERE id=?",
                      (name, notes, day_id))
        else:
            day_id = c.execute("INSERT INTO plan_days(plan_id, date, name, notes) VALUES (?,?,?,?)",
                               (plan_id, d.isoformat(), name or "Session", notes)).lastrowid
        if exercises is not None:
            _write_day_exercises(c, day_id, exercises, create_missing)
    return get_plan_day(day_id)


def update_plan_day(day_id: int, name: str | None = None, notes: str | None = None, skipped: bool | None = None,
                    move_to: str | None = None, exercises: list[dict] | None = None,
                    create_missing: bool = False) -> dict:
    with tx() as c:
        r = c.execute("SELECT pd.*, p.start_date, p.weeks FROM plan_days pd JOIN plans p ON p.id=pd.plan_id "
                      "WHERE pd.id=?", (day_id,)).fetchone()
        if not r:
            raise NotFound(f"plan day {day_id} not found")
        if name is not None:
            c.execute("UPDATE plan_days SET name=? WHERE id=?", (name, day_id))
        if notes is not None:
            c.execute("UPDATE plan_days SET notes=? WHERE id=?", (notes, day_id))
        if skipped is not None:
            c.execute("UPDATE plan_days SET skipped=? WHERE id=?", (1 if skipped else 0, day_id))
        if move_to:
            d = _parse_date(move_to, "move_to")
            start = date.fromisoformat(r["start_date"])
            if not start <= d < start + timedelta(days=7 * r["weeks"]):
                raise Invalid(f"{d} is outside the plan")
            if c.execute("SELECT 1 FROM plan_days WHERE plan_id=? AND date=? AND id!=?",
                         (r["plan_id"], d.isoformat(), day_id)).fetchone():
                raise Invalid(f"there is already a session on {d}")
            c.execute("UPDATE plan_days SET date=? WHERE id=?", (d.isoformat(), day_id))
        if exercises is not None:
            _write_day_exercises(c, day_id, exercises, create_missing)
    return get_plan_day(day_id)


def delete_plan_day(day_id: int) -> None:
    with tx() as c:
        if c.execute("DELETE FROM plan_days WHERE id=?", (day_id,)).rowcount == 0:
            raise NotFound(f"plan day {day_id} not found")


def link_workout(workout_id: int, plan_day_id: int | None) -> dict:
    with tx() as c:
        if not c.execute("SELECT 1 FROM workouts WHERE id=?", (workout_id,)).fetchone():
            raise NotFound(f"workout {workout_id} not found")
        if plan_day_id and not c.execute("SELECT 1 FROM plan_days WHERE id=?", (plan_day_id,)).fetchone():
            raise NotFound(f"plan day {plan_day_id} not found")
        c.execute("UPDATE workouts SET plan_day_id=? WHERE id=?", (plan_day_id, workout_id))
    return {"workout_id": workout_id, "plan_day_id": plan_day_id}


# ------------------------------------------------------------------ visualisation

ICONS = {"done": "✅", "missed": "❌", "skipped": "⏭️", "today": "👉", "upcoming": "🗓️"}


def _fmt_target(e: dict) -> str:
    load = f" @ {e['weight_kg']:g} kg" if e.get("weight_kg") else ""
    rpe = f" RPE {e['rpe']:g}" if e.get("rpe") else ""
    return f"{e['name']} {e['sets']}×{e['reps'] or '?'}{load}{rpe}"


def calendar_markdown(plan: dict, detail_week: int | None = None) -> str:
    s = plan["summary"]
    lines = [f"## {plan['name']}" + (f" · {plan['goal']}" if plan.get("goal") else ""),
             f"{plan['start_date']} → {plan['end_date']} · {plan['weeks']} weeks"
             + (f" · week {s['current_week']}" if s["current_week"] else "")
             + f" · {s['done']}/{s['sessions']} done"
             + (f" · adherence {s['adherence_pct']}%" if s["adherence_pct"] is not None else ""),
             "", "| Week | " + " | ".join(WEEKDAYS) + " |", "|---|" + "---|" * 7]
    for w in plan["weeks_detail"]:
        cells = ["·"] * 7
        for d in w["days"]:
            cells[WEEKDAYS.index(d["weekday"])] = f"{ICONS[d['status']]} {d['name']}"
        lines.append(f"| {w['week']} ({w['start'][5:]}) | " + " | ".join(cells) + " |")
    lines.append("")
    lines.append("Legend: ✅ done · ❌ missed · ⏭️ skipped · 👉 today · 🗓️ upcoming · · rest")
    wk = detail_week or s["current_week"] or 1
    week = next((w for w in plan["weeks_detail"] if w["week"] == wk), None)
    if week and week["days"] and "exercises" in week["days"][0]:
        lines += ["", f"### Week {wk}"]
        for d in week["days"]:
            lines.append(f"- **{d['weekday']} {d['date']} · {d['name']}** ({d['status']}, day id {d['id']})")
            for e in d["exercises"]:
                lines.append(f"  - {_fmt_target(e)}")
    return "\n".join(lines)
