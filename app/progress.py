"""Readiness (daily recovery score) and next-session load suggestions.

Readiness combines whatever is available for a day: Garmin's morning training readiness, sleep score,
overnight HRV against its baseline band, and a manual check-in (energy, soreness, motivation, 1-5).

Suggestions use double progression on the last session's working sets, the effort reported (RPE),
the plan's target and today's readiness. They are advice: the plan's stored targets are never changed.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any

from .db import tx
from .service import Invalid, NotFound, local_tz, now_iso

GREEN, AMBER = 70, 50  # readiness bands: >= GREEN progress, >= AMBER hold, below back off

READINESS_FIELDS = ("garmin_readiness", "sleep_score", "sleep_hours", "hrv_ms", "hrv_low", "hrv_high",
                    "resting_hr", "energy", "soreness", "motivation", "notes", "source")


def today() -> date:
    return datetime.now(local_tz()).date()


def _clamp(v: float, lo: float = 0, hi: float = 100) -> float:
    return max(lo, min(hi, v))


def score_readiness(r: dict) -> tuple[int | None, list[dict]]:
    """Return (score 0-100, components). Components each have name, score, weight, detail."""
    comps: list[dict] = []
    if r.get("garmin_readiness") is not None:
        comps.append({"name": "Garmin readiness", "score": _clamp(r["garmin_readiness"]), "weight": 2,
                      "detail": f"{int(r['garmin_readiness'])}"})
    if r.get("sleep_score") is not None:
        s = float(r["sleep_score"])
        if r.get("sleep_hours") is not None and r["sleep_hours"] < 6:
            s = min(s, 50)
        detail = f"{int(r['sleep_score'])}" + (f" · {r['sleep_hours']:.1f} h" if r.get("sleep_hours") is not None else "")
        comps.append({"name": "Sleep", "score": _clamp(s), "weight": 1.5, "detail": detail})
    if r.get("hrv_ms") is not None:
        hrv, lo, hi = float(r["hrv_ms"]), r.get("hrv_low"), r.get("hrv_high")
        if lo:
            if hrv < lo:
                s, band = 75 - (1 - hrv / lo) * 200, "below baseline"
            elif hi and hrv > hi * 1.15:
                s, band = 65, "well above baseline"
            else:
                s, band = 80, "balanced"
        else:
            s, band = 70, "no baseline yet"
        comps.append({"name": "HRV", "score": _clamp(s, 15), "weight": 1.5, "detail": f"{int(hrv)} ms, {band}"})
    manual = [r.get(k) for k in ("energy", "soreness", "motivation")]
    if any(v is not None for v in manual):
        e = r.get("energy") or 3
        so = r.get("soreness") or 3
        m = r.get("motivation") or 3
        s = ((e - 1) + (5 - so) + (m - 1)) / 12 * 100
        comps.append({"name": "Check-in", "score": _clamp(s), "weight": 1.5,
                      "detail": f"energy {e:g}/5 · soreness {so:g}/5 · motivation {m:g}/5"})
    if not comps:
        return None, []
    total = sum(c["score"] * c["weight"] for c in comps) / sum(c["weight"] for c in comps)
    for c in comps:
        c["score"] = round(c["score"])
    return round(total), comps


def band(score: int | None) -> dict:
    if score is None:
        return {"band": "unknown", "advice": "No readiness data yet. Do a quick check-in."}
    if score >= GREEN:
        return {"band": "green", "advice": "Good to go: progress as planned."}
    if score >= AMBER:
        return {"band": "amber", "advice": "Hold loads today: repeat last session's weights, no increases."}
    return {"band": "red", "advice": "Back off: about 10% lighter and one set fewer, or swap for an easy session."}


def _readiness_out(row: dict) -> dict:
    score, comps = score_readiness(row)
    return {**row, "score": score, "components": comps, **band(score)}


def get_readiness(day: str | None = None) -> dict | None:
    d = (day or today().isoformat())[:10]
    with tx() as c:
        r = c.execute("SELECT * FROM readiness WHERE date=?", (d,)).fetchone()
    return _readiness_out(dict(r)) if r else None


def list_readiness(days: int = 14) -> list[dict]:
    since = (today() - timedelta(days=days - 1)).isoformat()
    with tx() as c:
        rows = c.execute("SELECT * FROM readiness WHERE date>=? ORDER BY date DESC", (since,)).fetchall()
    return [_readiness_out(dict(r)) for r in rows]


def save_readiness(day: str | None, fields: dict) -> dict:
    """Upsert a day's readiness inputs. Only the given fields change (pass null to clear one)."""
    d = (day or today().isoformat())[:10]
    try:
        date.fromisoformat(d)
    except ValueError as e:
        raise Invalid("date must be YYYY-MM-DD") from e
    clean: dict[str, Any] = {}
    for k, v in fields.items():
        if k not in READINESS_FIELDS:
            continue
        if v in ("", None) or k in ("notes", "source"):
            clean[k] = None if v == "" else v
            continue
        try:
            v = float(v)
        except (TypeError, ValueError) as e:
            raise Invalid(f"{k} must be a number") from e
        if k in ("energy", "soreness", "motivation") and not 1 <= v <= 5:
            raise Invalid(f"{k} must be 1-5")
        clean[k] = v
    with tx() as c:
        c.execute("INSERT OR IGNORE INTO readiness(date) VALUES (?)", (d,))
        if clean:
            c.execute(f"UPDATE readiness SET {', '.join(f'{k}=?' for k in clean)}, updated_at=? WHERE date=?",
                      (*clean.values(), now_iso(), d))
    return get_readiness(d)


# ------------------------------------------------------------------ suggestions

def parse_reps(reps: Any) -> tuple[int | None, int | None]:
    m = re.match(r"^\s*(\d+)\s*(?:[-–]\s*(\d+))?", str(reps or ""))
    if not m:
        return None, None
    lo = int(m.group(1))
    return lo, int(m.group(2) or lo)


def increment_for(ex: dict) -> float:
    eq, kind = ex.get("equipment"), ex.get("kind")
    if kind == "weight_reps" and eq == "bodyweight":
        return 1.25  # added load on a belt
    return {"dumbbell": 2.0, "kettlebell": 4.0}.get(eq, 2.5)


def _round_to(v: float, step: float) -> float:
    return round(round(v / step) * step, 2)


def _sessions(c, exercise_id: int, limit: int = 2) -> list[dict]:
    out = []
    for r in c.execute(
            """SELECT we.id, w.started_at FROM workout_exercises we JOIN workouts w ON w.id=we.workout_id
               WHERE we.exercise_id=? ORDER BY w.started_at DESC LIMIT ?""", (exercise_id, limit)):
        sets = [dict(s) for s in c.execute(
            "SELECT weight_kg, reps, duration_s, rpe FROM sets WHERE workout_exercise_id=? AND set_type!='warmup' "
            "ORDER BY position", (r["id"],))]
        if sets:
            out.append({"date": r["started_at"], "sets": sets})
    return out


def _top_sets(sess: dict) -> tuple[float, list[dict]]:
    w = max((s["weight_kg"] or 0) for s in sess["sets"])
    return w, [s for s in sess["sets"] if (s["weight_kg"] or 0) == w]


def suggest(exercise_id: int, reps: Any = None, sets: int | None = None, weight_kg: float | None = None,
            readiness: dict | None = None, use_readiness: bool = True) -> dict:
    """Suggest the next session's load for one exercise.

    reps/sets/weight_kg are the plan's targets (reps like '6-8'). readiness defaults to today's."""
    with tx() as c:
        ex = c.execute("SELECT id, name, kind, equipment FROM exercises WHERE id=?", (exercise_id,)).fetchone()
        if not ex:
            raise NotFound(f"exercise {exercise_id} not found")
        ex = dict(ex)
        hist = _sessions(c, exercise_id)
    if readiness is None and use_readiness:
        readiness = get_readiness()
    lo, hi = parse_reps(reps)
    inc = increment_for(ex)
    out: dict[str, Any] = {"exercise_id": exercise_id, "name": ex["name"], "sets": sets, "reps": reps,
                           "plan_weight_kg": weight_kg, "increment_kg": inc}

    if ex["kind"] == "duration":
        out.update(weight_kg=weight_kg, action="plan", reason="Timed exercise: follow the plan.")
        return out

    if not hist:
        out.update(weight_kg=weight_kg, action="start",
                   reason="No history yet: start at the plan's weight and note how hard it felt." if weight_kg
                   else "No history yet: pick a weight you could lift 2-3 more reps with.")
        return _apply_readiness(out, readiness, inc, None)

    last = hist[0]
    W, tops = _top_sets(last)
    got = [s["reps"] or 0 for s in tops]
    rpes = [s["rpe"] for s in last["sets"] if s["rpe"] is not None]
    max_rpe = max(rpes) if rpes else None
    days_ago = (today() - date.fromisoformat(last["date"][:10])).days
    out.update(last={"date": last["date"][:10], "weight_kg": W, "reps": got, "max_rpe": max_rpe, "days_ago": days_ago})
    if lo is None:  # no rep target: aim at what was done
        lo = hi = min(got) if got else None

    if ex["kind"] == "reps_only":
        if hi and got and min(got) >= hi:
            out.update(weight_kg=None, action="increase",
                       reason=f"Hit {hi}+ reps on every set: add a little load (+{inc:g} kg) or slow the tempo.")
        else:
            out.update(weight_kg=None, action="hold", reason="Add a rep or two per set before making it harder.")
        return out

    if days_ago > 21:
        base = W * 0.9
        target = min(weight_kg, base) if weight_kg else base
        out.update(weight_kg=_round_to(target, inc), action="return",
                   reason=f"Last done {days_ago // 7} weeks ago: restart about 10% lighter and build back up.")
        return _apply_readiness(out, readiness, inc, W)

    hit_top = hi is not None and len(got) > 0 and min(got) >= hi
    hit_low = lo is not None and len(got) > 0 and min(got) >= lo
    if hit_top and (max_rpe is None or max_rpe <= 9):
        action, nxt = "increase", W + inc
        reason = f"All sets at {W:g} kg reached {hi} reps" + (f" (RPE ≤ {max_rpe:g})" if max_rpe else "") + f": add {inc:g} kg."
    elif hit_top:
        action, nxt = "hold", W
        reason = f"Reps hit the top of the range but RPE was {max_rpe:g}: stay at {W:g} kg once more."
    elif hit_low:
        action, nxt = "hold", W
        reason = f"Within the {lo}-{hi} range at {W:g} kg: same weight, aim for one more rep per set."
    else:
        prev_missed = False
        if len(hist) > 1:
            pw, ptops = _top_sets(hist[1])
            prev_missed = pw == W and lo is not None and min(s["reps"] or 0 for s in ptops) < lo
        if prev_missed:
            action, nxt = "decrease", W * 0.9
            reason = f"Missed {lo} reps at {W:g} kg twice in a row: drop about 10% and build back up."
        else:
            action, nxt = "repeat", W
            reason = f"Fell short of {lo} reps at {W:g} kg: repeat the weight."

    # Stay on the plan's linear target when it is within reach.
    if weight_kg and action in ("increase", "hold") and nxt < weight_kg <= W + 2 * inc:
        nxt, action = weight_kg, "increase"
        reason += f" Plan target is {weight_kg:g} kg, which is within reach."
    elif weight_kg and nxt > weight_kg and action != "decrease":
        reason += f" (Ahead of the plan's {weight_kg:g} kg.)"
    out.update(weight_kg=_round_to(nxt, inc), action=action, reason=reason)
    return _apply_readiness(out, readiness, inc, W)


def _apply_readiness(out: dict, readiness: dict | None, inc: float, last_w: float | None) -> dict:
    score = readiness.get("score") if readiness else None
    out["readiness"] = score
    if score is None or out.get("weight_kg") is None:
        return out
    if score < AMBER:
        out["weight_kg"] = _round_to(out["weight_kg"] * 0.9, inc)
        if out.get("sets"):
            out["sets"] = max(2, int(out["sets"]) - 1)
        out["action"] = "back_off"
        out["reason"] += f" Readiness is low ({score}): ~10% lighter and one set fewer today."
    elif score < GREEN and out["action"] == "increase" and last_w:
        out["weight_kg"] = last_w
        out["action"] = "hold"
        out["reason"] += f" Readiness is moderate ({score}), so hold at {last_w:g} kg today."
    return out


def suggest_for_day(day: dict, readiness: dict | None = None) -> dict:
    """Attach a 'suggested' block to each exercise of a planned day (upcoming/today only)."""
    if day.get("status") not in ("today", "upcoming"):
        return day
    r = readiness if readiness is not None else (get_readiness(day["date"]) if day["date"] == today().isoformat() else None)
    for e in day.get("exercises", []):
        try:
            e["suggested"] = suggest(e["exercise_id"], e.get("reps"), e.get("sets"), e.get("weight_kg"),
                                     readiness=r or {}, use_readiness=False)
        except NotFound:
            pass
    if r:
        day["readiness"] = {"score": r["score"], "band": r["band"], "advice": r["advice"]}
    return day
