"""Ironbook: workout logger web app + REST API + MCP server (streamable HTTP at /mcp)."""
from __future__ import annotations

import os
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from . import service as svc
from .db import init_db
from .mcp_server import mcp

STATIC = Path(__file__).parent / "static"
# Asset version for cache busting: changes whenever app.js/style.css change.
_V = str(int(max((STATIC / f).stat().st_mtime for f in ("app.js", "style.css"))))
INDEX_HTML = (STATIC / "index.html").read_text().replace("{{V}}", _V)

init_db()
mcp_app = mcp.streamable_http_app()  # creates the session manager


@asynccontextmanager
async def lifespan(_app: FastAPI):
    async with mcp.session_manager.run():
        yield


app = FastAPI(title="Ironbook", lifespan=lifespan, docs_url="/api/docs", openapi_url="/api/openapi.json")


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


# stats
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

    uvicorn.run(asgi, host="0.0.0.0", port=int(os.environ.get("PORT", "8000")), proxy_headers=True,
                forwarded_allow_ips="*")
