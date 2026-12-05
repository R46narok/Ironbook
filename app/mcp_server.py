"""MCP tools exposing workout data to agents."""
from __future__ import annotations

import os
from typing import Any, Literal

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from pydantic import BaseModel, Field

from . import service as svc

_hosts = [h.strip() for h in os.environ.get(
    "IRONBOOK_ALLOWED_HOSTS", "localhost,localhost:*,127.0.0.1,127.0.0.1:*").split(",") if h.strip()]

mcp = FastMCP(
    "ironbook",
    instructions=(
        "Workout log (strength training). Weights are kilograms, durations seconds, times ISO 8601 UTC. "
        "Use list_exercises to find exercise ids/names before logging; log_workout accepts exercise names "
        "and matches them loosely. Warm-up sets are excluded from volume and records."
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
                ended_at: str | None = None, notes: str | None = None,
                create_missing_exercises: bool = False) -> dict:
    """Log a completed workout. started_at defaults to now (ISO 8601; include a UTC offset if known).
    Each exercise has exercise_id or exercise_name plus its sets in order.
    Example: exercises=[{"exercise_name": "Bench Press (Barbell)", "sets": [{"weight_kg": 80, "reps": 5}]}]"""
    return svc.save_workout(
        {"name": name, "started_at": started_at, "ended_at": ended_at, "notes": notes,
         "exercises": _dump(exercises)}, create_missing=create_missing_exercises)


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
