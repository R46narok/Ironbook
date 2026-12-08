"""Ironbook: workout logger web app + REST API + MCP server (streamable HTTP at /mcp)."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, PlainTextResponse
from fastapi.staticfiles import StaticFiles

from . import auth
from . import load as ld
from . import plans as pl
from . import progress as prog
from . import service as svc
from . import social
from .db import init_db
from .mcp_server import mcp

STATIC = Path(__file__).parent / "static"
# Asset version for cache busting: changes whenever app.js/style.css change.
_V = str(int(max((STATIC / f).stat().st_mtime for f in ("app.js", "style.css"))))
INDEX_HTML = (STATIC / "index.html").read_text().replace("{{V}}", _V)

if not auth.ENABLED:
    init_db()
mcp_app = mcp.streamable_http_app()  # creates the session manager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Ironbook", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


app.middleware("http")(auth.middleware)
app.add_api_route("/login", auth.login, methods=["GET", "POST"], include_in_schema=False)
app.add_api_route("/register", auth.register, methods=["GET", "POST"], include_in_schema=False)
app.add_api_route("/logout", auth.logout, methods=["POST"], include_in_schema=False)


@app.get("/api/me")
def me(request: Request):
    user = getattr(request.state, "user", None)
    if not user:
        return {"accounts": False, "username": None}
    return {"accounts": True, "id": user["id"], "username": user["username"], "avatar": auth.avatar_url(user), "has_api_token": auth.has_api_token(user["id"])}


@app.post("/api/me/password")
def me_password(request: Request, body: dict):
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(404)
    try:
        auth.change_password(user["id"], body.get("current", ""), body.get("new", ""),
                             request.cookies.get(auth.COOKIE))
    except auth.AuthError as e:
        raise HTTPException(400, str(e)) from e
    return {"ok": True}


@app.post("/api/me/avatar")
async def me_avatar(request: Request):
    """Body: the image bytes (the app sends a ~256 px JPEG)."""
    user = _me(request)
    try:
        return auth.set_avatar(user["id"], await request.body())
    except auth.AuthError as e:
        raise HTTPException(400, str(e)) from e


@app.delete("/api/me/avatar", status_code=204)
def me_avatar_delete(request: Request):
    auth.clear_avatar(_me(request)["id"])


@app.get("/api/avatars/{uid}")
def avatar(request: Request, uid: int):
    _me(request)  # signed-in users only (everyone is friends)
    got = auth.read_avatar(uid)
    if not got:
        raise HTTPException(404)
    data, mime = got
    from fastapi.responses import Response
    return Response(data, media_type=mime, headers={"Cache-Control": "private, max-age=31536000, immutable"})


@app.post("/api/me/token")
def me_token(request: Request):
    """Make a new API token for scripts and MCP clients (replaces the old one). Shown once."""
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(404)
    return {"token": auth.new_api_token(user["id"])}


@app.middleware("http")
async def _revalidate_static(request: Request, call_next):
    resp = await call_next(request)
    if request.url.path.startswith("/static/"):
        resp.headers["Cache-Control"] = "no-cache"  # revalidate via ETag so updates show up at once
    return resp


@app.exception_handler(svc.NotFound)
async def _nf(_req: Request, exc: svc.NotFound):
    return JSONResponse({"detail": str(exc)}, status_code=404)


@app.exception_handler(svc.Invalid)
async def _inv(_req: Request, exc: svc.Invalid):
    return JSONResponse({"detail": str(exc)}, status_code=400)


def _me(request: Request) -> dict:
    user = getattr(request.state, "user", None)
    if not user:
        raise HTTPException(404, "friends need accounts")
    return user


@app.get("/api/social/friends")
def social_friends(request: Request):
    return social.friends(_me(request)["id"])


@app.get("/api/social/feed")
def social_feed(request: Request, days: int = 21, user: int | None = None):
    return social.feed(_me(request), days, user)


@app.get("/api/social/leaderboard")
def social_leaderboard(request: Request):
    return social.leaderboard(_me(request))


@app.get("/api/social/profile/{uid}")
def social_profile(request: Request, uid: int):
    return social.profile(_me(request), uid)


@app.post("/api/social/react")
def social_react(request: Request, body: dict):
    social.react(_me(request)["id"], int(body.get("owner") or 0), body.get("kind", ""), int(body.get("item") or 0),
                 body.get("emoji"))
    return {"ok": True}


@app.post("/api/social/comments", status_code=201)
def social_comment(request: Request, body: dict):
    social.comment(_me(request)["id"], int(body.get("owner") or 0), body.get("kind", ""), int(body.get("item") or 0),
                   body.get("text", ""))
    return {"ok": True}


@app.delete("/api/social/comments/{cid}", status_code=204)
def social_uncomment(request: Request, cid: int):
    social.delete_comment(_me(request)["id"], cid)


@app.get("/api/health")
def health():
    return {"ok": True}


# exercises
@app.get("/api/exercises")
def exercises(q: str | None = None, muscle_group: str | None = None, include_archived: bool = False):
    return svc.list_exercises(q, muscle_group, include_archived)


@app.post("/api/exercises", status_code=201)
def create_exercise(body: dict[str, Any]):
    return svc.create_exercise(body.get("name"), body.get("muscle_group") or "other",
                               body.get("equipment") or "other", body.get("kind") or "weight_reps",
                               body.get("notes"))


@app.patch("/api/exercises/{eid}")
def patch_exercise(eid: int, body: dict[str, Any]):
    return svc.update_exercise(eid, **body)


@app.get("/api/exercises/{eid}/history")
def exercise_history(eid: int, limit: int = 30):
    return svc.exercise_history(eid, limit)


@app.get("/api/exercises/{eid}/previous")
def previous(eid: int):
    return svc.previous_sets(eid)


# workouts
@app.get("/api/workouts")
def workouts(limit: int = 20, offset: int = 0, since: str | None = None, until: str | None = None,
             exercise_id: int | None = None):
    return svc.list_workouts(limit, offset, since, until, exercise_id)


@app.post("/api/workouts", status_code=201)
def create_workout(body: dict[str, Any]):
    return svc.save_workout(body)


@app.get("/api/workouts/{wid}")
def get_workout(wid: int):
    return svc.get_workout(wid)


@app.put("/api/workouts/{wid}")
def put_workout(wid: int, body: dict[str, Any]):
    return svc.save_workout(body, wid)


@app.delete("/api/workouts/{wid}", status_code=204)
def del_workout(wid: int):
    svc.delete_workout(wid)


# routines
@app.get("/api/routines")
def routines():
    return svc.list_routines()


@app.post("/api/routines", status_code=201)
def create_routine(body: dict[str, Any]):
    return svc.save_routine(body)


@app.get("/api/routines/{rid}")
def get_routine(rid: int):
    return svc.get_routine(rid)


@app.put("/api/routines/{rid}")
def put_routine(rid: int, body: dict[str, Any]):
    return svc.save_routine(body, rid)


@app.delete("/api/routines/{rid}", status_code=204)
def del_routine(rid: int):
    svc.delete_routine(rid)


# plans
@app.get("/api/plans")
def plans_list(include_archived: bool = False):
    return pl.list_plans(include_archived)


@app.post("/api/plans", status_code=201)
def plans_create(body: dict[str, Any]):
    return pl.create_plan(body)


@app.get("/api/plans/active")
def plans_active():
    try:
        return pl.get_plan()
    except svc.NotFound:
        return None


@app.get("/api/plans/today")
def plans_today():
    try:
        return pl.todays_session()
    except svc.NotFound:
        return None


@app.get("/api/plans/{pid}")
def plans_get(pid: int):
    return pl.get_plan(pid)


@app.get("/api/plans/{pid}/calendar", response_class=PlainTextResponse)
def plans_calendar(pid: int, week: int | None = None):
    return pl.calendar_markdown(pl.get_plan(pid), week)


@app.patch("/api/plans/{pid}")
def plans_patch(pid: int, body: dict[str, Any]):
    return pl.update_plan(pid, **body)


@app.delete("/api/plans/{pid}", status_code=204)
def plans_delete(pid: int):
    pl.delete_plan(pid)


@app.put("/api/plans/{pid}/days/{day}")
def plans_set_day(pid: int, day: str, body: dict[str, Any]):
    return pl.set_plan_day(pid, day, body.get("name"), body.get("exercises"), body.get("notes"))


@app.get("/api/plan-days/{did}")
def plan_day_get(did: int):
    return pl.session_for(pl.get_plan_day(did))


@app.patch("/api/plan-days/{did}")
def plan_day_patch(did: int, body: dict[str, Any]):
    return pl.update_plan_day(did, body.get("name"), body.get("notes"), body.get("skipped"),
                              body.get("move_to"), body.get("exercises"))


@app.delete("/api/plan-days/{did}", status_code=204)
def plan_day_delete(did: int):
    pl.delete_plan_day(did)


@app.put("/api/workouts/{wid}/plan-day")
def workout_link(wid: int, body: dict[str, Any]):
    return pl.link_workout(wid, body.get("plan_day_id"))


# readiness + suggestions
@app.get("/api/readiness")
def readiness_list(days: int = 14):
    return prog.list_readiness(days)


@app.get("/api/readiness/today")
def readiness_today():
    return prog.get_readiness() or {"date": prog.today().isoformat(), "score": None, **prog.band(None)}


@app.get("/api/readiness/{day}")
def readiness_get(day: str):
    return prog.get_readiness(day) or {"date": day, "score": None, **prog.band(None)}


@app.put("/api/readiness/{day}")
def readiness_put(day: str, body: dict[str, Any]):
    return prog.save_readiness(None if day == "today" else day, body)


@app.get("/api/suggest")
def suggest(exercise_id: int, reps: str | None = None, sets: int | None = None, weight_kg: float | None = None):
    return prog.suggest(exercise_id, reps, sets, weight_kg)


# stats
# muscle heatmap + hybrid load
@app.get("/api/muscles")
def muscles(days: int = 7, end: str | None = None):
    return ld.muscle_volume(days, end)


@app.get("/api/muscles/exercises")
def muscles_exercises():
    return ld.exercise_muscle_list()


@app.put("/api/exercises/{eid}/muscles")
def put_exercise_muscles(eid: int, body: dict[str, Any]):
    return ld.set_exercise_muscles(eid, body.get("primary"), body.get("secondary"), bool(body.get("reset")))


@app.get("/api/load")
def load(weeks: int = 12):
    return ld.hybrid_load(weeks)


@app.get("/api/cardio")
def cardio(days: int = 90):
    return ld.list_cardio(days)


@app.post("/api/cardio")
async def cardio_import(request: Request):
    body = await request.json()
    items = body if isinstance(body, list) else body.get("activities") or [body]
    return ld.import_cardio(items)


@app.delete("/api/cardio/{cid}", status_code=204)
def cardio_delete(cid: int):
    ld.delete_cardio(cid)


@app.get("/api/stats")
def stats(days: int = 30):
    return svc.stats(days)


@app.get("/api/records")
def records():
    return svc.personal_records()


@app.get("/api/export")
def export():
    return JSONResponse(svc.export_all(),
                        headers={"Content-Disposition": "attachment; filename=ironbook-export.json"})


# MCP: mounted at /mcp (the inner app serves its endpoint at "/").
app.mount("/mcp", mcp_app)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.get("/manifest.webmanifest")
def manifest():
    return FileResponse(STATIC / "manifest.webmanifest", media_type="application/manifest+json")


@app.get("/sw.js")
def sw():
    return FileResponse(STATIC / "sw.js", media_type="text/javascript",
                        headers={"Cache-Control": "no-cache"})


@app.get("/{path:path}")
def spa(path: str):
    if path.startswith(("api/", "mcp")):
        raise HTTPException(404)
    return HTMLResponse(INDEX_HTML, headers={"Cache-Control": "no-cache"})


class McpSlash:
    """Serve /mcp without a redirect to /mcp/ (some MCP clients don't follow redirects on POST)."""

    def __init__(self, inner):
        self.inner = inner

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http" and scope["path"] == "/mcp":
            scope = dict(scope, path="/mcp/", raw_path=b"/mcp/")
        await self.inner(scope, receive, send)


asgi = McpSlash(app)

if __name__ == "__main__":
    import uvicorn

    uvicorn.run(asgi, host=os.environ.get("HOST", "0.0.0.0"), port=int(os.environ.get("PORT", "8000")), proxy_headers=True,
                forwarded_allow_ips="*")
