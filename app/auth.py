"""Accounts: register / sign in, sessions, per-user API tokens, and a separate database per user.

Off unless IRONBOOK_AUTH=users (the tailnet-only Air install leaves it off and keeps one database).

- Accounts live in users.db next to IRONBOOK_DB; each user's workouts, plans, etc. live in their own
  SQLite file (users/<id>.db, or the file named in users.db_file), so data can never mix between users.
- Browsers sign in at /login and get a long-lived HttpOnly session cookie.
- Scripts and MCP clients send `Authorization: Bearer <api token>` (made in Settings → Account).

Admin CLI (run on the server):  python -m app.auth create <username> [--db-file NAME]   (password from stdin)
                                python -m app.auth token <username> [label]             (new API token; replaces only that label's)
"""
from __future__ import annotations

import asyncio
import hashlib
import hmac
import html
import os
import re
import secrets
import sqlite3
import sys
from datetime import datetime, timezone
from urllib.parse import parse_qs

from starlette.requests import Request
from starlette.responses import HTMLResponse, JSONResponse, RedirectResponse

from . import db

ENABLED = os.environ.get("IRONBOOK_AUTH", "").lower() == "users"
REGISTRATION = os.environ.get("IRONBOOK_REGISTRATION", "open").lower() == "open"
DATA_DIR = os.path.dirname(db.DB_PATH) or "."
USERS_DB = os.path.join(DATA_DIR, "users.db")
COOKIE = "ib_session"
MAX_AGE = 400 * 24 * 3600  # browsers cap cookie lifetime at 400 days
PUBLIC = ("/api/health", "/login", "/register", "/manifest.webmanifest", "/sw.js", "/static/")
USERNAME_RE = re.compile(r"^[A-Za-z0-9_.-]{3,32}$")
MIN_PASSWORD = 8

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    password_hash TEXT NOT NULL,
    db_file TEXT,                       -- data file relative to DATA_DIR; NULL = users/<id>.db
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS sessions (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS api_tokens (
    token_hash TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL
);
"""


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _conn() -> sqlite3.Connection:
    os.makedirs(DATA_DIR, exist_ok=True)
    c = sqlite3.connect(USERS_DB, timeout=10)
    c.row_factory = sqlite3.Row
    c.execute("PRAGMA foreign_keys=ON")
    c.executescript(SCHEMA)
    if "avatar_v" not in {r[1] for r in c.execute("PRAGMA table_info(users)")}:
        c.execute("ALTER TABLE users ADD COLUMN avatar_v INTEGER")  # set when a profile picture exists (cache buster)
    if "label" not in {r[1] for r in c.execute("PRAGMA table_info(api_tokens)")}:
        c.execute("ALTER TABLE api_tokens ADD COLUMN label TEXT NOT NULL DEFAULT 'app'")
    return c


def _sha(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def hash_password(pw: str) -> str:
    salt = secrets.token_bytes(16)
    dk = hashlib.scrypt(pw.encode(), salt=salt, n=2 ** 14, r=8, p=1, dklen=32)
    return f"scrypt${salt.hex()}${dk.hex()}"


def check_password(pw: str, stored: str) -> bool:
    try:
        _, salt, dk = stored.split("$")
        got = hashlib.scrypt(pw.encode(), salt=bytes.fromhex(salt), n=2 ** 14, r=8, p=1, dklen=32)
        return hmac.compare_digest(got.hex(), dk)
    except (ValueError, TypeError):
        return False


def user_db_path(user: sqlite3.Row | dict) -> str:
    return os.path.join(DATA_DIR, user["db_file"] or os.path.join("users", f"{user['id']}.db"))


# ---------------------------------------------------------------- profile pictures

AVATAR_DIR = os.path.join(DATA_DIR, "avatars")
AVATAR_MAX = 400_000  # bytes; the app uploads ~256 px JPEGs of 20-60 KB
AVATAR_TYPES = {b"\xff\xd8\xff": "image/jpeg", b"RIFF": "image/webp", b"\x89PNG": "image/png"}


def avatar_url(user) -> str | None:
    v = user["avatar_v"] if "avatar_v" in user.keys() else None
    return f"/api/avatars/{user['id']}?v={v}" if v else None


def public(user) -> dict:
    return {"id": user["id"], "username": user["username"], "avatar": avatar_url(user)}


def _avatar_type(data: bytes) -> str | None:
    for magic, mime in AVATAR_TYPES.items():
        if data.startswith(magic) and (mime != "image/webp" or data[8:12] == b"WEBP"):
            return mime
    return None


def set_avatar(user_id: int, data: bytes) -> dict:
    if not data:
        raise AuthError("No image received.")
    if len(data) > AVATAR_MAX:
        raise AuthError("Image too large.")
    if not _avatar_type(data):
        raise AuthError("Use a JPEG, PNG or WebP image.")
    os.makedirs(AVATAR_DIR, exist_ok=True)
    tmp = os.path.join(AVATAR_DIR, f".{user_id}.tmp")
    with open(tmp, "wb") as f:
        f.write(data)
    os.replace(tmp, os.path.join(AVATAR_DIR, str(user_id)))
    with _conn() as c:
        c.execute("UPDATE users SET avatar_v=? WHERE id=?", (int(datetime.now().timestamp()), user_id))
        return public(c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone())


def clear_avatar(user_id: int) -> None:
    try:
        os.remove(os.path.join(AVATAR_DIR, str(user_id)))
    except FileNotFoundError:
        pass
    with _conn() as c:
        c.execute("UPDATE users SET avatar_v=NULL WHERE id=?", (user_id,))


def read_avatar(user_id: int) -> tuple[bytes, str] | None:
    try:
        with open(os.path.join(AVATAR_DIR, str(int(user_id))), "rb") as f:
            data = f.read()
    except FileNotFoundError:
        return None
    return data, _avatar_type(data) or "application/octet-stream"


# ---------------------------------------------------------------- accounts

class AuthError(Exception):
    pass


def create_user(username: str, password: str, db_file: str | None = None) -> dict:
    username = (username or "").strip()
    if not USERNAME_RE.match(username):
        raise AuthError("Username: 3-32 letters, digits, dot, dash or underscore.")
    if len(password or "") < MIN_PASSWORD:
        raise AuthError(f"Password must be at least {MIN_PASSWORD} characters.")
    with _conn() as c:
        if c.execute("SELECT 1 FROM users WHERE username=?", (username,)).fetchone():
            raise AuthError("That username is taken.")
        uid = c.execute("INSERT INTO users(username, password_hash, db_file, created_at) VALUES (?,?,?,?)",
                        (username, hash_password(password), db_file, _now())).lastrowid
        row = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone()
    db.init_db(user_db_path(row))  # create their database (seeded exercise library) up front
    return dict(row)


def authenticate(username: str, password: str) -> dict | None:
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE username=?", ((username or "").strip(),)).fetchone()
    if row and check_password(password or "", row["password_hash"]):
        return dict(row)
    return None


def new_session(user_id: int) -> str:
    token = secrets.token_urlsafe(32)
    with _conn() as c:
        c.execute("INSERT INTO sessions VALUES (?,?,?)", (_sha(token), user_id, _now()))
    return token


def end_session(token: str) -> None:
    with _conn() as c:
        c.execute("DELETE FROM sessions WHERE token_hash=?", (_sha(token),))


def new_api_token(user_id: int, label: str = "app") -> str:
    """Replace the user's API token with this label (Settings uses "app") and return the new one."""
    token = "ib_" + secrets.token_urlsafe(30)
    with _conn() as c:
        c.execute("DELETE FROM api_tokens WHERE user_id=? AND label=?", (user_id, label))
        c.execute("INSERT INTO api_tokens(token_hash, user_id, created_at, label) VALUES (?,?,?,?)",
                  (_sha(token), user_id, _now(), label))
    return token


def has_api_token(user_id: int) -> bool:
    with _conn() as c:
        return bool(c.execute("SELECT 1 FROM api_tokens WHERE user_id=? AND label='app'", (user_id,)).fetchone())


def change_password(user_id: int, current: str, new: str, keep_session: str | None) -> None:
    with _conn() as c:
        row = c.execute("SELECT * FROM users WHERE id=?", (user_id,)).fetchone()
        if not row or not check_password(current or "", row["password_hash"]):
            raise AuthError("Current password is wrong.")
        if len(new or "") < MIN_PASSWORD:
            raise AuthError(f"Password must be at least {MIN_PASSWORD} characters.")
        c.execute("UPDATE users SET password_hash=? WHERE id=?", (hash_password(new), user_id))
        # Sign out every other browser.
        c.execute("DELETE FROM sessions WHERE user_id=? AND token_hash!=?", (user_id, _sha(keep_session or "")))


def user_for(request: Request) -> dict | None:
    auth = request.headers.get("authorization", "")
    with _conn() as c:
        if auth.startswith("Bearer "):
            row = c.execute("SELECT u.* FROM api_tokens t JOIN users u ON u.id=t.user_id WHERE t.token_hash=?",
                            (_sha(auth[7:].strip()),)).fetchone()
            if row:
                return dict(row)
        token = request.cookies.get(COOKIE)
        if token:
            row = c.execute("SELECT u.* FROM sessions s JOIN users u ON u.id=s.user_id WHERE s.token_hash=?",
                            (_sha(token),)).fetchone()
            if row:
                return dict(row)
    return None


# ---------------------------------------------------------------- pages and middleware

def _page(mode: str = "login", error: str = "", username: str = "") -> HTMLResponse:
    reg = mode == "register"
    err = f'<p class="err">{html.escape(error)}</p>' if error else ""
    other = ('Have an account? <a href="/login">Sign in</a>' if reg else
             ('New here? <a href="/register">Create an account</a>' if REGISTRATION else ""))
    confirm = ('<input type="password" name="password2" placeholder="Repeat password" '
               'autocomplete="new-password" required>' if reg else "")
    hint = f'<p class="hint">At least {MIN_PASSWORD} characters.</p>' if reg else ""
    return HTMLResponse(f"""<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1"><meta name="theme-color" content="#0f1115">
<link rel="manifest" href="/manifest.webmanifest"><link rel="apple-touch-icon" href="/static/icon-180.png">
<title>Ironbook · {'Create account' if reg else 'Sign in'}</title><style>
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:#0f1115;color:#e8eaed;
font:16px -apple-system,system-ui,sans-serif}}form{{width:min(320px,85vw);display:grid;gap:12px}}
h1{{margin:0 0 8px;font-size:28px}}input,button{{font:inherit;padding:14px;border-radius:12px;border:1px solid #2a2f3a}}
input{{background:#171a21;color:inherit}}button{{background:#c6f432;color:#0f1115;font-weight:600;border:0}}
.err{{color:#ff6b6b;margin:0}}.hint,.alt{{color:#9aa0a6;margin:0;font-size:14px}}.alt{{text-align:center;margin-top:8px}}
a{{color:#c6f432}}</style></head><body><form method="post" action="/{mode}">
<h1>Ironbook</h1>{err}
<input name="username" placeholder="Username" autocomplete="username" autocapitalize="none" autocorrect="off"
 value="{html.escape(username)}" required {'' if username else 'autofocus'}>
<input type="password" name="password" placeholder="Password" autocomplete="{'new-password' if reg else 'current-password'}"
 required {'autofocus' if username else ''}>{confirm}{hint}
<button type="submit">{'Create account' if reg else 'Sign in'}</button><p class="alt">{other}</p></form></body></html>""",
                        status_code=400 if error else 200, headers={"Cache-Control": "no-store"})


def _signed_in(user_id: int) -> RedirectResponse:
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(COOKIE, new_session(user_id), max_age=MAX_AGE, httponly=True, secure=True, samesite="lax")
    return resp


async def _form(request: Request) -> dict:
    return {k: v[0] for k, v in parse_qs((await request.body()).decode()).items()}


async def login(request: Request):
    if not ENABLED:
        return RedirectResponse("/", status_code=303)
    if request.method == "GET":
        return _page("login")
    f = await _form(request)
    user = await asyncio.to_thread(authenticate, f.get("username", ""), f.get("password", ""))
    if user:
        return _signed_in(user["id"])
    await asyncio.sleep(1.5)  # slow down guessing
    return _page("login", "Wrong username or password.", f.get("username", ""))


async def register(request: Request):
    if not ENABLED:
        return RedirectResponse("/", status_code=303)
    if not REGISTRATION:
        return _page("login", "Registration is closed.")
    if request.method == "GET":
        return _page("register")
    f = await _form(request)
    if f.get("password") != f.get("password2"):
        return _page("register", "The passwords don't match.", f.get("username", ""))
    try:
        user = await asyncio.to_thread(create_user, f.get("username", ""), f.get("password", ""))
    except AuthError as e:
        return _page("register", str(e), f.get("username", ""))
    return _signed_in(user["id"])


async def logout(request: Request):
    token = request.cookies.get(COOKIE)
    if token:
        end_session(token)
    resp = RedirectResponse("/login", status_code=303)
    resp.delete_cookie(COOKIE, secure=True, httponly=True, samesite="lax")
    return resp


async def middleware(request: Request, call_next):
    if not ENABLED:
        return await call_next(request)
    path = request.url.path
    user = await asyncio.to_thread(user_for, request)
    if user is None:
        if path.startswith(PUBLIC) or path == "/logout":
            return await call_next(request)
        if path.startswith(("/api/", "/mcp")):
            return JSONResponse({"detail": "Not signed in"}, status_code=401, headers={"WWW-Authenticate": "Bearer"})
        return RedirectResponse("/login", status_code=303)
    request.state.user = user
    token = db.use_db(user_db_path(user))
    try:
        return await call_next(request)
    finally:
        db.reset_db(token)


# ---------------------------------------------------------------- admin CLI

def _cli(argv: list[str]) -> None:
    if len(argv) >= 2 and argv[0] == "create":
        db_file = argv[argv.index("--db-file") + 1] if "--db-file" in argv else None
        pw = sys.stdin.readline().rstrip("\n")
        u = create_user(argv[1], pw, db_file)
        print(f"created user {u['username']} (id {u['id']}) -> {user_db_path(u)}")
    elif len(argv) in (2, 3) and argv[0] == "token":
        with _conn() as c:
            row = c.execute("SELECT id FROM users WHERE username=?", (argv[1],)).fetchone()
        if not row:
            sys.exit("no such user")
        print(new_api_token(row["id"], argv[2] if len(argv) == 3 else "cli"))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    _cli(sys.argv[1:])
