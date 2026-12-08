"""Optional password gate. Off unless IRONBOOK_PASSWORD is set (the tailnet-only Air install leaves it unset).

Browsers log in once at /login and get a long-lived HttpOnly cookie. Scripts and MCP clients send
`Authorization: Bearer <password>`.
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import os
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

PASSWORD = os.environ.get("IRONBOOK_PASSWORD", "")
COOKIE = "ib_auth"
MAX_AGE = 400 * 24 * 3600  # browsers cap cookie lifetime at 400 days
PUBLIC = ("/api/health", "/login", "/manifest.webmanifest", "/sw.js", "/static/")


def _token() -> str:
    return hmac.new(PASSWORD.encode(), b"ironbook-session-v1", hashlib.sha256).hexdigest()


def authorized(headers, cookies) -> bool:
    if not PASSWORD:
        return True
    if hmac.compare_digest(cookies.get(COOKIE, ""), _token()):
        return True
    auth = headers.get("authorization", "")
    return auth.startswith("Bearer ") and hmac.compare_digest(auth[7:].strip(), PASSWORD)


def _page(error: str = "") -> HTMLResponse:
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0f1115">
<link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/static/icon-180.png">
<title>Ironbook · Sign in</title><style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1115;color:#e8eaed;
font:16px -apple-system,system-ui,sans-serif}}form{{width:min(320px,85vw);display:grid;gap:12px}}
h1{{margin:0 0 8px;font-size:28px}}input,button{{font:inherit;padding:14px;border-radius:12px;border:1px solid #2a2f3a}}
input{{background:#171a21;color:inherit}}button{{background:#c6f432;color:#0f1115;font-weight:600;border:0}}
.err{{color:#ff6b6b;margin:0}}</style></head><body><form method="post" action="/login">
<h1>Ironbook</h1>{err}<input type="password" name="password" placeholder="Password" autocomplete="current-password" autofocus required>
<button type="submit">Sign in</button></form></body></html>""",
                        status_code=401 if error else 200, headers={"Cache-Control": "no-store"})


async def login(request: Request):
    if request.method == "GET":
        return _page()
    form = parse_qs((await request.body()).decode())
    if PASSWORD and hmac.compare_digest(form.get("password", [""])[0], PASSWORD):
        resp = RedirectResponse("/", status_code=303)
        resp.set_cookie(COOKIE, _token(), max_age=MAX_AGE, httponly=True, secure=True, samesite="lax")
        return resp
    await asyncio.sleep(1.5)  # slow down guessing
    return _page("Wrong password")


async def middleware(request, call_next):
    path = request.url.path
    if not PASSWORD or path.startswith(PUBLIC) or authorized(request.headers, request.cookies):
        return await call_next(request)
    if path.startswith(("/api/", "/mcp")):
        return JSONResponse({"detail": "Not signed in"}, status_code=401,
                            headers={"WWW-Authenticate": "Bearer"})
    return RedirectResponse("/login", status_code=303)
