"""MCP tools exposing workout data to agents."""
from __future__ import annotations

import os
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from . import load as ld
from . import plans as pl
from . import progress as prog
from . import service as svc

_hosts = [h.strip() for h in os.environ.get(
    "IRONBOOK_ALLOWED_HOSTS", "localhost,localhost:*,127.0.0.1,127.0.0.1:*").split(",") if h.strip()]

mcp = FastMCP(
    "ironbook",
    instructions=(
        "Workout log (strength training). Weights are kilograms, durations seconds, times ISO 8601 UTC. "
        "Use list_exercises to find exercise ids/names before logging; log_workout accepts exercise names "
        "and matches them loosely. Warm-up sets are excluded from volume and records. "
        "Training plans: get_plan (calendar view), todays_session, create_plan (weekly schedule + progression), "
        "update_plan_session / set_plan_session to adjust single sessions. Plan dates are the user's local dates. "
        "Readiness: log_readiness stores the day's recovery inputs (Garmin sleep score, HRV + baseline band, "
        "training readiness, or a 1-5 check-in) and get_readiness scores them; todays_session and suggest_load "
        "turn last session's sets, RPE and readiness into a suggested load for the next session."
    ),
    stateless_http=True,
    json_response=True,
    streamable_http_path="/",
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=True, allowed_hosts=_hosts,
        allowed_origins=[f"https://{h}" for h in _hosts] + [f"http://{h}" for h in _hosts]),
)


class SetIn(BaseModel):
    weight_kg: float | None = Field(None, description="Load in kg (omit for bodyweight/duration)")
    reps: int | None = None
    duration_s: int | None = Field(None, description="For timed exercises, e.g. plank")
    rpe: float | None = Field(None, description="Rate of perceived exertion 1-10")
    set_type: Literal["normal", "warmup", "drop", "failure"] = "normal"


class ExerciseIn(BaseModel):
    exercise_id: int | None = Field(None, description="Exercise id (preferred)")
    exercise_name: str | None = Field(None, description="Exercise name if id unknown; matched loosely")
    notes: str | None = None
    sets: list[SetIn] = Field(default_factory=list)


class RoutineExerciseIn(BaseModel):
    exercise_id: int | None = None
    exercise_name: str | None = None
    target_sets: int = 3
    target_reps: str | None = Field(None, description="e.g. '5' or '8-12'")
    target_weight_kg: float | None = None
    notes: str | None = None


def _dump(items: list[BaseModel]) -> list[dict]:
    return [i.model_dump() for i in items]


@mcp.tool()
def list_exercises(query: str | None = None, muscle_group: str | None = None) -> list[dict]:
    """Search the exercise library (most-used first). query matches words in the name;
    muscle_group e.g. chest, back, quads, hamstrings, glutes, shoulders, biceps, triceps, core, calves."""
    return [{k: e[k] for k in ("id", "name", "muscle_group", "equipment", "kind", "times_logged")}
            for e in svc.list_exercises(query, muscle_group)]


@mcp.tool()
def create_exercise(name: str, muscle_group: str = "other", equipment: str = "other",
                    kind: Literal["weight_reps", "reps_only", "duration"] = "weight_reps",
                    notes: str | None = None) -> dict:
    """Add a custom exercise to the library."""
    return svc.create_exercise(name, muscle_group, equipment, kind, notes)


@mcp.tool()
def list_workouts(limit: int = 10, offset: int = 0, since: str | None = None, until: str | None = None,
                  exercise_id: int | None = None, include_sets: bool = True) -> list[dict]:
    """List logged workouts, newest first. since/until are ISO dates (e.g. 2026-11-01).
    Set include_sets=false for a compact summary."""
    ws = svc.list_workouts(limit, offset, since, until, exercise_id)
    if not include_sets:
        for w in ws:
            w["exercises"] = [f"{e['name']} x{len(e['sets'])}" for e in w["exercises"]]
    return ws


@mcp.tool()
def get_workout(workout_id: int) -> dict:
    """Get one workout with all exercises and sets."""
    return svc.get_workout(workout_id)


@mcp.tool()
def log_workout(exercises: list[ExerciseIn], name: str = "Workout", started_at: str | None = None,
                ended_at: str | None = None, notes: str | None = None, plan_day_id: int | None = None,
                create_missing_exercises: bool = False) -> dict:
    """Log a completed workout. started_at defaults to now (ISO 8601; include a UTC offset if known).
    Each exercise has exercise_id or exercise_name plus its sets in order.
    plan_day_id marks a planned session as done; if omitted and the active plan has exactly one open session
    on that day, the workout is linked to it automatically (see plan_day_id in the result).
    Example: exercises=[{"exercise_name": "Bench Press (Barbell)", "sets": [{"weight_kg": 80, "reps": 5}]}]"""
    body = {"name": name, "started_at": started_at, "ended_at": ended_at, "notes": notes,
            "exercises": _dump(exercises)}
    if plan_day_id:
        body["plan_day_id"] = plan_day_id
    return svc.save_workout(body, create_missing=create_missing_exercises)


@mcp.tool()
def update_workout(workout_id: int, exercises: list[ExerciseIn], name: str, started_at: str,
                   ended_at: str | None = None, notes: str | None = None,
                   create_missing_exercises: bool = False) -> dict:
    """Replace a workout entirely (fetch it with get_workout first and send back the full edited version)."""
    return svc.save_workout(
        {"name": name, "started_at": started_at, "ended_at": ended_at, "notes": notes,
         "exercises": _dump(exercises)}, workout_id, create_missing=create_missing_exercises)


@mcp.tool()
def delete_workout(workout_id: int) -> str:
    """Permanently delete a workout."""
    svc.delete_workout(workout_id)
    return f"deleted workout {workout_id}"


@mcp.tool()
def exercise_history(exercise_id: int, limit: int = 10) -> dict:
    """Recent sessions of one exercise with per-session best estimated 1RM, top weight and volume,
    plus personal records. Use for progression questions."""
    return svc.exercise_history(exercise_id, limit)


@mcp.tool()
def personal_records(exercise_id: int | None = None) -> list[Any]:
    """Personal records (heaviest weight, best estimated 1RM, most reps, best set volume, longest duration)
    for one exercise or all exercises."""
    return svc.personal_records(exercise_id)


@mcp.tool()
def training_stats(days: int = 30) -> dict:
    """Totals for the last N days: workouts, working sets, volume, sets per muscle group, weekly breakdown."""
    return svc.stats(days)


@mcp.tool()
def muscle_heatmap(days: int = 7, end_date: str | None = None,
                   format: Literal["markdown", "json"] = "markdown") -> Any:
    """Weekly training volume per muscle (18 muscles) to spot lagging areas. Counts working sets in the last
    `days` days ending end_date (default today): a set counts 1 for each primary muscle of the exercise and 0.5
    for each secondary muscle. Includes the average of the previous 4 windows and a status per muscle
    (none / low / building / optimal 10-20 sets a week / high)."""
    d = ld.muscle_volume(days, end_date)
    return ld.heatmap_markdown(d) if format == "markdown" else d


@mcp.tool()
def set_exercise_muscles(exercise: str, primary: list[str] | None = None, secondary: list[str] | None = None,
                         reset: bool = False) -> dict:
    """Override which muscles an exercise trains (by name or id) for the heatmap. Muscles: chest, front_delts,
    side_delts, rear_delts, biceps, triceps, forearms, abs, obliques, traps, upper_back, lats, lower_back,
    glutes, quads, hamstrings, adductors, calves. reset=true goes back to the automatic mapping."""
    return ld.set_exercise_muscles(exercise, primary, secondary, reset)


class CardioIn(BaseModel):
    started_at: str = Field(description="Start time, UTC ISO (e.g. 2026-12-05T08:00:00Z)")
    duration_min: float | None = None
    duration_s: float | None = None
    sport: str = "running"
    name: str | None = None
    distance_m: float | None = None
    avg_hr: float | None = None
    max_hr: float | None = None
    training_load: float | None = Field(None, description="Garmin's training load for the activity, if known")
    rpe: float | None = Field(None, description="Effort 1-10, used when there's no training load")
    source: str = "manual"
    external_id: str | None = Field(None, description="e.g. the Garmin activity id; re-sending updates it")
    notes: str | None = None


@mcp.tool()
def log_cardio(activities: list[CardioIn]) -> dict:
    """Add runs or other cardio (rides, swims) so they count in the hybrid load. Garmin runs are synced
    automatically several times a day; use this for anything else. Same source+external_id updates."""
    return ld.import_cardio([a.model_dump(exclude_none=True) for a in activities])


@mcp.tool()
def list_cardio(days: int = 30) -> list[dict]:
    """Runs and other cardio stored in Ironbook for the last N days, each with its computed load."""
    return ld.list_cardio(days)


@mcp.tool()
def hybrid_load(weeks: int = 12, format: Literal["markdown", "json"] = "markdown") -> Any:
    """Lifting and running load on one scale (session-RPE units: minutes x effort), week by week, plus the
    acute:chronic ratio of the last 7 days against the usual week and a warning when combined load spikes."""
    d = ld.hybrid_load(weeks)
    return ld.hybrid_markdown(d) if format == "markdown" else d


@mcp.tool()
def list_routines() -> list[dict]:
    """List saved routines (workout templates) with target sets/reps."""
    return svc.list_routines()


@mcp.tool()
def save_routine(name: str, exercises: list[RoutineExerciseIn], notes: str | None = None,
                 routine_id: int | None = None, create_missing_exercises: bool = False) -> dict:
    """Create a routine, or replace one when routine_id is given."""
    return svc.save_routine({"name": name, "notes": notes, "exercises": [e.model_dump() for e in exercises]},
                            routine_id, create_missing=create_missing_exercises)


@mcp.tool()
def delete_routine(routine_id: int) -> str:
    """Delete a routine (logged workouts are kept)."""
    svc.delete_routine(routine_id)
    return f"deleted routine {routine_id}"


# ---------------------------------------------------------------- training plans

class PlanExerciseIn(BaseModel):
    exercise_id: int | None = None
    exercise_name: str | None = Field(None, description="Matched loosely against the exercise library")
    sets: int = 3
    reps: str | None = Field(None, description="e.g. '5', '8-12', 'AMRAP'")
    weight_kg: float | None = Field(None, description="Target load; in create_plan this is the week-1 load")
    rpe: float | None = None
    rest_s: int | None = None
    increment_kg: float | None = Field(None, description="create_plan only: per-week increase overriding the plan's")
    notes: str | None = None


class ScheduleSlot(BaseModel):
    weekday: str = Field(description="Mon..Sun or 1..7")
    name: str = Field(description="Session name, e.g. 'Upper A'")
    routine_id: int | None = Field(None, description="Copy exercises/targets from a saved routine")
    exercises: list[PlanExerciseIn] | None = None
    weeks: list[int] | None = Field(None, description="Only these weeks (1-based); default every week")
    notes: str | None = None


class Progression(BaseModel):
    weight_increment_kg: float = Field(0, description="Added to every target load each non-deload week")
    weight_increment_pct: float = Field(0, description="Percent added per non-deload week (compounding)")
    deload_every: int | None = Field(None, description="Every Nth week is a deload, e.g. 4")
    deload_pct: float = Field(10, description="Load reduction in deload weeks, percent")
    round_to_kg: float = 2.5


def _plan_out(p: dict, fmt: str) -> Any:
    if fmt == "markdown":
        return pl.calendar_markdown(p)
    return p


@mcp.tool()
def list_plans(include_archived: bool = False) -> list[dict]:
    """List training plans with progress summary (sessions done/missed, adherence %, current week). One plan can be active."""
    return pl.list_plans(include_archived)


@mcp.tool()
def get_plan(plan_id: int | None = None, format: Literal["markdown", "json"] = "markdown",
             week: int | None = None) -> Any:
    """Show a plan (default: the active one). format=markdown returns a calendar grid (weeks × weekdays with
    ✅ done / ❌ missed / ⏭️ skipped / 👉 today / 🗓️ upcoming) plus the targets of one week (default the current
    week). format=json returns every session with exercises, status, linked workout ids and plan day ids."""
    p = pl.get_plan(plan_id)
    return pl.calendar_markdown(p, week) if format == "markdown" else p


@mcp.tool()
def todays_session(plan_id: int | None = None) -> dict:
    """Today's planned session in the active plan (or rest day) and the next session, each with target
    sets/reps/load, what was lifted last time and a suggested load (with reason) for every exercise."""
    return pl.todays_session(plan_id)


@mcp.tool()
def create_plan(name: str, weeks: int, schedule: list[ScheduleSlot], start_date: str | None = None,
                goal: str | None = None, notes: str | None = None, progression: Progression | None = None,
                activate: bool = True, create_missing_exercises: bool = False, include_past: bool = False,
                format: Literal["markdown", "json"] = "markdown") -> Any:
    """Create a multi-week training plan. start_date (YYYY-MM-DD, default today) snaps to that week's Monday.
    schedule lists one session per weekday; each uses a routine_id or explicit exercises with week-1 targets.
    progression raises loads week to week (with optional deloads). Activating makes it the current plan.
    Sessions on dates before today are not created unless include_past=true (e.g. to backfill a block already underway).
    Example schedule: [{"weekday": "Mon", "name": "Upper", "exercises": [{"exercise_name": "Bench Press (Barbell)",
    "sets": 3, "reps": "5", "weight_kg": 80}]}, {"weekday": "Thu", "name": "Lower", "routine_id": 2}]"""
    p = pl.create_plan({
        "name": name, "weeks": weeks, "start_date": start_date, "goal": goal, "notes": notes, "activate": activate,
        "include_past": include_past,
        "schedule": [s.model_dump() | {"exercises": [e.model_dump() for e in s.exercises] if s.exercises else None}
                     for s in schedule],
        "progression": progression.model_dump() if progression else {},
    }, create_missing=create_missing_exercises)
    return _plan_out(p, format)


@mcp.tool()
def update_plan(plan_id: int, name: str | None = None, goal: str | None = None, notes: str | None = None,
                weeks: int | None = None, active: bool | None = None, archived: bool | None = None) -> str:
    """Rename a plan, change goal/notes, shorten or extend it (weeks), make it the active plan, or archive it."""
    return pl.calendar_markdown(pl.update_plan(plan_id, name=name, goal=goal, notes=notes, weeks=weeks,
                                               active=active, archived=archived))


@mcp.tool()
def delete_plan(plan_id: int) -> str:
    """Permanently delete a plan and its sessions (logged workouts are kept, just unlinked)."""
    pl.delete_plan(plan_id)
    return f"deleted plan {plan_id}"


@mcp.tool()
def set_plan_session(plan_id: int, date: str, name: str | None = None,
                     exercises: list[PlanExerciseIn] | None = None, notes: str | None = None,
                     create_missing_exercises: bool = False) -> dict:
    """Add a session on a date (YYYY-MM-DD) inside the plan, or replace that date's session.
    Passing exercises replaces its targets; omit to keep them."""
    return pl.set_plan_day(plan_id, date, name, [e.model_dump() for e in exercises] if exercises is not None else None,
                           notes, create_missing=create_missing_exercises)


@mcp.tool()
def update_plan_session(plan_day_id: int, name: str | None = None, notes: str | None = None,
                        skipped: bool | None = None, move_to: str | None = None,
                        exercises: list[PlanExerciseIn] | None = None,
                        create_missing_exercises: bool = False) -> dict:
    """Edit one planned session: rename, add notes, mark skipped/unskipped, move it to another date
    (move_to=YYYY-MM-DD), or replace its exercise targets."""
    return pl.update_plan_day(plan_day_id, name, notes, skipped, move_to,
                              [e.model_dump() for e in exercises] if exercises is not None else None,
                              create_missing=create_missing_exercises)


@mcp.tool()
def delete_plan_session(plan_day_id: int) -> str:
    """Remove a planned session (turns that day into a rest day)."""
    pl.delete_plan_day(plan_day_id)
    return f"deleted plan session {plan_day_id}"


@mcp.tool()
def link_workout_to_session(workout_id: int, plan_day_id: int | None) -> dict:
    """Mark a logged workout as completing a planned session (plan_day_id=null to unlink)."""
    return pl.link_workout(workout_id, plan_day_id)


# ---------------------------------------------------------------- readiness + load suggestions

@mcp.tool()
def log_readiness(date: str | None = None, garmin_readiness: float | None = None, sleep_score: float | None = None,
                  sleep_hours: float | None = None, hrv_ms: float | None = None, hrv_low: float | None = None,
                  hrv_high: float | None = None, resting_hr: float | None = None, energy: int | None = None,
                  soreness: int | None = None, motivation: int | None = None, notes: str | None = None,
                  source: str | None = None) -> dict:
    """Store a day's readiness inputs (date YYYY-MM-DD, default today; only given fields change).
    From Garmin: training readiness score (0-100), sleep score + hours, last night's average HRV (ms) with the
    baseline balanced band (hrv_low/hrv_high), resting HR. Check-in: energy, soreness, motivation 1-5
    (soreness 5 = very sore). Returns the combined 0-100 score with band green/amber/red and advice."""
    fields = {k: v for k, v in {
        "garmin_readiness": garmin_readiness, "sleep_score": sleep_score, "sleep_hours": sleep_hours,
        "hrv_ms": hrv_ms, "hrv_low": hrv_low, "hrv_high": hrv_high, "resting_hr": resting_hr, "energy": energy,
        "soreness": soreness, "motivation": motivation, "notes": notes, "source": source}.items() if v is not None}
    return prog.save_readiness(date, fields)


@mcp.tool()
def get_readiness(date: str | None = None, days: int | None = None) -> Any:
    """Readiness for one day (default today) with score, band and the components behind it,
    or the last N days when days is given."""
    if days:
        return prog.list_readiness(days)
    return prog.get_readiness(date) or {"date": date or prog.today().isoformat(), "score": None, **prog.band(None)}


@mcp.tool()
def suggest_load(exercise_id: int | None = None, exercise_name: str | None = None, reps: str | None = None,
                 sets: int | None = None, weight_kg: float | None = None) -> dict:
    """Suggested load for the next session of one exercise, from the last session's working sets and RPE,
    the given targets (reps like '6-8', the plan's weight) and today's readiness. Includes the reason."""
    if not exercise_id:
        if not exercise_name:
            raise ValueError("give exercise_id or exercise_name")
        hits = svc.list_exercises(exercise_name)
        exact = [e for e in hits if e["name"].lower() == exercise_name.lower()]
        if not (exact or len(hits) == 1):
            raise ValueError(f"exercise {exercise_name!r} is ambiguous or unknown: {[e['name'] for e in hits[:8]]}")
        exercise_id = (exact or hits)[0]["id"]
    return prog.suggest(exercise_id, reps, sets, weight_kg)
