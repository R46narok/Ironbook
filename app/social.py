"""Friends and shared features (accounts mode only).

Friendships, reactions and comments live in users.db. A friend's training data is read from their own
database file by pointing the request at it for the duration of one read (db.use_db), so every existing
query works unchanged. Only accepted friends (and yourself) can be read.
"""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timedelta, timezone

from . import auth, db
from . import load as ld
from . import plans as pl
from . import service as svc

REACTIONS = ("💪", "🔥", "👏", "🤯")
SOCIAL_SCHEMA = """
CREATE TABLE IF NOT EXISTS friendships (
    requester_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    addressee_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    status TEXT NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'accepted')),
    created_at TEXT NOT NULL,
    PRIMARY KEY (requester_id, addressee_id)
);
CREATE TABLE IF NOT EXISTS reactions (
    owner_id INTEGER NOT NULL, kind TEXT NOT NULL, item_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    emoji TEXT NOT NULL, created_at TEXT NOT NULL,
    PRIMARY KEY (owner_id, kind, item_id, user_id)
);
CREATE TABLE IF NOT EXISTS comments (
    id INTEGER PRIMARY KEY,
    owner_id INTEGER NOT NULL, kind TEXT NOT NULL, item_id INTEGER NOT NULL,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    text TEXT NOT NULL, created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_comments_item ON comments(owner_id, kind, item_id);
"""


def _conn():
    c = auth._conn()
    c.executescript(SOCIAL_SCHEMA)
    return c


def _now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ---------------------------------------------------------------- friends

def _user_by_name(c, username: str):
    return c.execute("SELECT id, username, db_file FROM users WHERE username=?", ((username or "").strip(),)).fetchone()


def friends(me: int) -> dict:
    with _conn() as c:
        rows = c.execute(
            """SELECT f.*, ur.username AS r_name, ua.username AS a_name FROM friendships f
               JOIN users ur ON ur.id=f.requester_id JOIN users ua ON ua.id=f.addressee_id
               WHERE f.requester_id=? OR f.addressee_id=? ORDER BY f.created_at DESC""", (me, me)).fetchall()
    out = {"friends": [], "incoming": [], "outgoing": []}
    for r in rows:
        mine = r["requester_id"] == me
        other = {"id": r["addressee_id"] if mine else r["requester_id"],
                 "username": r["a_name"] if mine else r["r_name"], "since": r["created_at"]}
        out["friends" if r["status"] == "accepted" else "outgoing" if mine else "incoming"].append(other)
    out["friends"].sort(key=lambda f: f["username"].lower())
    return out


def friend_ids(me: int) -> list[int]:
    return [f["id"] for f in friends(me)["friends"]]


def request(me: int, username: str) -> dict:
    with _conn() as c:
        u = _user_by_name(c, username)
        if not u:
            raise svc.NotFound(f"no user called {username!r}")
        if u["id"] == me:
            raise svc.Invalid("that's you")
        theirs = c.execute("SELECT status FROM friendships WHERE requester_id=? AND addressee_id=?", (u["id"], me)).fetchone()
        if theirs:  # they already asked: accept
            c.execute("UPDATE friendships SET status='accepted' WHERE requester_id=? AND addressee_id=?", (u["id"], me))
        elif not c.execute("SELECT 1 FROM friendships WHERE requester_id=? AND addressee_id=?", (me, u["id"])).fetchone():
            c.execute("INSERT INTO friendships VALUES (?,?, 'pending', ?)", (me, u["id"], _now()))
    return friends(me)


def accept(me: int, other: int) -> dict:
    with _conn() as c:
        if not c.execute("UPDATE friendships SET status='accepted' WHERE requester_id=? AND addressee_id=?",
                         (other, me)).rowcount:
            raise svc.NotFound("no such friend request")
    return friends(me)


def remove(me: int, other: int) -> dict:
    """Decline a request, cancel your own, or unfriend."""
    with _conn() as c:
        c.execute("DELETE FROM friendships WHERE (requester_id=? AND addressee_id=?) OR (requester_id=? AND addressee_id=?)",
                  (me, other, other, me))
    return friends(me)


# ---------------------------------------------------------------- reading someone's data

def _visible(me: int, uid: int) -> dict:
    if uid != me and uid not in friend_ids(me):
        raise svc.NotFound("not your friend")
    with auth._conn() as c:
        u = c.execute("SELECT id, username, db_file FROM users WHERE id=?", (uid,)).fetchone()
    if not u:
        raise svc.NotFound("no such user")
    return dict(u)


@contextmanager
def as_user(user: dict):
    token = db.use_db(auth.user_db_path(user))
    try:
        yield
    finally:
        db.reset_db(token)


def _monday(d: date) -> date:
    return d - timedelta(days=d.weekday())


def _local_day(iso: str) -> date:
    return date.fromisoformat(svc.local_date(iso))


def _activity_days(days: int = 400) -> tuple[list[dict], list[dict]]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.tx() as c:
        w = [dict(r) for r in c.execute("SELECT id, name, started_at, ended_at FROM workouts WHERE started_at >= ?", (since,))]
        cd = [dict(r) for r in c.execute("SELECT id, sport, started_at, duration_s, distance_m FROM cardio WHERE started_at >= ?", (since,))]
    return w, cd


def _streak(workouts: list[dict], cardio: list[dict]) -> dict:
    """Consecutive weeks with at least one session (this week counts once it has one)."""
    weeks = {_monday(_local_day(x["started_at"])) for x in workouts + cardio}
    this = _monday(pl.today())
    wk = this if this in weeks else this - timedelta(days=7)
    n = 0
    while wk in weeks:
        n += 1
        wk -= timedelta(days=7)
    days = {_local_day(x["started_at"]) for x in workouts + cardio}
    return {"weeks": n, "active_this_week": this in weeks,
            "days_last_30": sum(1 for d in days if (pl.today() - d).days < 30)}


def _week_totals() -> dict:
    start = _monday(pl.today())
    since = datetime.combine(start, datetime.min.time(), tzinfo=svc.local_tz()).astimezone(timezone.utc)
    since_iso = since.strftime("%Y-%m-%dT%H:%M:%SZ")
    with db.tx() as c:
        workouts = c.execute("SELECT COUNT(*) FROM workouts WHERE started_at >= ?", (since_iso,)).fetchone()[0]
        vol = c.execute(
            """SELECT COUNT(*) AS sets, COALESCE(SUM(COALESCE(s.weight_kg,0)*COALESCE(s.reps,0)),0) AS vol
               FROM sets s JOIN workout_exercises we ON we.id=s.workout_exercise_id JOIN workouts w ON w.id=we.workout_id
               WHERE w.started_at >= ? AND s.set_type != 'warmup'""", (since_iso,)).fetchone()
        cardio = c.execute("SELECT COUNT(*), COALESCE(SUM(distance_m),0), COALESCE(SUM(duration_s),0) FROM cardio "
                           "WHERE started_at >= ?", (since_iso,)).fetchone()
    return {"week_start": start.isoformat(), "workouts": workouts, "sets": vol["sets"], "volume_kg": round(vol["vol"]),
            "cardio_sessions": cardio[0], "cardio_km": round(cardio[1] / 1000, 1), "cardio_min": round(cardio[2] / 60),
            "sessions": workouts + cardio[0]}


def _plan_summary() -> dict | None:
    try:
        p = pl.get_plan(include_exercises=False)
    except svc.NotFound:
        return None
    s = p["summary"]
    return {"name": p["name"], "goal": p.get("goal"), "weeks": p["weeks"], "current_week": s["current_week"],
            "adherence_pct": s["adherence_pct"], "done": s["done"], "sessions": s["sessions"],
            "today": (p.get("today") or {}).get("name"), "next": (p.get("next_session") or {}).get("name"),
            "next_date": (p.get("next_session") or {}).get("date")}


def _workout_card(w: dict, prs: dict[int, list[str]]) -> dict:
    top = sorted(w["exercises"], key=lambda e: -sum((s["weight_kg"] or 0) * (s["reps"] or 0) for s in e["sets"]))
    best = []
    for e in w["exercises"]:
        work = [s for s in e["sets"] if s["set_type"] != "warmup"]
        if work:
            s = max(work, key=lambda s: (s["weight_kg"] or 0, s["reps"] or 0))
            best.append({"name": e["name"], "weight_kg": s["weight_kg"], "reps": s["reps"], "duration_s": s["duration_s"],
                         "sets": len(work)})
    best.sort(key=lambda b: -(b["weight_kg"] or 0))
    return {"kind": "w", "id": w["id"], "at": w["started_at"], "name": w["name"], "notes": w["notes"],
            "duration_min": w["duration_min"], "volume_kg": w["total_volume_kg"], "sets": w["total_sets"],
            "exercises": [e["name"] for e in top], "best_sets": best[:4], "prs": prs.get(w["id"], [])}


def _pr_index() -> tuple[dict[int, list[str]], list[dict]]:
    """Workout id -> exercises whose all-time best e1RM or heaviest weight was set there; and the top lifts."""
    recs = svc.personal_records()
    by_w: dict[int, list[str]] = {}
    for r in recs:
        hits = {r[k]["workout_id"] for k in ("best_e1rm", "heaviest_weight") if r.get(k)}
        for wid in hits:
            by_w.setdefault(wid, []).append(r["name"])
    # Epley is meaningless for very high-rep sets (e.g. 35 kg x 200), so rank lifts on sets of 12 reps or fewer.
    top = sorted((r for r in recs if r.get("best_e1rm") and (r["best_e1rm"].get("reps") or 0) <= 12),
                 key=lambda r: -r["best_e1rm"]["value"])
    lifts = [{"exercise": r["name"], "e1rm_kg": r["best_e1rm"]["value"], "weight_kg": r["best_e1rm"].get("weight_kg"),
              "reps": r["best_e1rm"].get("reps"), "date": r["best_e1rm"]["date"]} for r in top]
    return by_w, lifts


def _items_for(user: dict, days: int) -> list[dict]:
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%SZ")
    with as_user(user):
        prs, _ = _pr_index()
        items = [_workout_card(w, prs) for w in svc.list_workouts(limit=60, since=since)]
        for a in ld.list_cardio(days):
            items.append({"kind": "c", "id": a["id"], "at": a["started_at"], "name": a.get("name") or a["sport"].title(),
                          "sport": a["sport"], "duration_min": round((a["duration_s"] or 0) / 60),
                          "distance_km": round(a["distance_m"] / 1000, 2) if a.get("distance_m") else None,
                          "avg_hr": a.get("avg_hr"), "notes": a.get("notes")})
    for it in items:
        it["user"] = {"id": user["id"], "username": user["username"]}
    return items


def _attach_social(me: int, items: list[dict]) -> list[dict]:
    if not items:
        return items
    with _conn() as c:
        reacts = c.execute("SELECT r.*, u.username FROM reactions r JOIN users u ON u.id=r.user_id").fetchall()
        comms = c.execute("SELECT cm.*, u.username FROM comments cm JOIN users u ON u.id=cm.user_id ORDER BY cm.id").fetchall()
    rk: dict = {}
    for r in reacts:
        rk.setdefault((r["owner_id"], r["kind"], r["item_id"]), []).append(r)
    ck: dict = {}
    for cm in comms:
        ck.setdefault((cm["owner_id"], cm["kind"], cm["item_id"]), []).append(cm)
    for it in items:
        key = (it["user"]["id"], it["kind"], it["id"])
        rs = rk.get(key, [])
        counts: dict[str, int] = {}
        for r in rs:
            counts[r["emoji"]] = counts.get(r["emoji"], 0) + 1
        it["reactions"] = [{"emoji": e, "count": n} for e, n in counts.items()]
        it["reacted_by"] = [r["username"] for r in rs]
        it["my_reaction"] = next((r["emoji"] for r in rs if r["user_id"] == me), None)
        it["comments"] = [{"id": cm["id"], "username": cm["username"], "text": cm["text"], "at": cm["created_at"],
                           "mine": cm["user_id"] == me} for cm in ck.get(key, [])]
    return items


def feed(me: dict, days: int = 21, user_id: int | None = None) -> list[dict]:
    days = max(1, min(int(days), 90))
    ids = [user_id] if user_id else [me["id"], *friend_ids(me["id"])]
    items: list[dict] = []
    for uid in ids:
        items += _items_for(_visible(me["id"], uid), days)
    items.sort(key=lambda x: x["at"], reverse=True)
    return _attach_social(me["id"], items[:150])


def _check_item(me: int, owner: int, kind: str, item_id: int) -> None:
    if kind not in ("w", "c"):
        raise svc.Invalid("kind must be w or c")
    user = _visible(me, owner)
    with as_user(user), db.tx() as c:
        table = "workouts" if kind == "w" else "cardio"
        if not c.execute(f"SELECT 1 FROM {table} WHERE id=?", (item_id,)).fetchone():
            raise svc.NotFound("no such activity")


def react(me: int, owner: int, kind: str, item_id: int, emoji: str | None) -> None:
    _check_item(me, owner, kind, item_id)
    with _conn() as c:
        c.execute("DELETE FROM reactions WHERE owner_id=? AND kind=? AND item_id=? AND user_id=?", (owner, kind, item_id, me))
        if emoji:
            if emoji not in REACTIONS:
                raise svc.Invalid(f"reaction must be one of {REACTIONS}")
            c.execute("INSERT INTO reactions VALUES (?,?,?,?,?,?)", (owner, kind, item_id, me, emoji, _now()))


def comment(me: int, owner: int, kind: str, item_id: int, text: str) -> None:
    text = (text or "").strip()
    if not text:
        raise svc.Invalid("comment is empty")
    _check_item(me, owner, kind, item_id)
    with _conn() as c:
        c.execute("INSERT INTO comments(owner_id, kind, item_id, user_id, text, created_at) VALUES (?,?,?,?,?,?)",
                  (owner, kind, item_id, me, text[:500], _now()))


def delete_comment(me: int, comment_id: int) -> None:
    with _conn() as c:
        if not c.execute("DELETE FROM comments WHERE id=? AND (user_id=? OR owner_id=?)", (comment_id, me, me)).rowcount:
            raise svc.NotFound("no such comment")


# ---------------------------------------------------------------- leaderboard & profiles

def _summary(user: dict) -> dict:
    with as_user(user):
        w, cd = _activity_days()
        return {"user": {"id": user["id"], "username": user["username"]}, "week": _week_totals(), "streak": _streak(w, cd)}


def leaderboard(me: dict) -> dict:
    rows = [_summary(_visible(me["id"], uid)) for uid in [me["id"], *friend_ids(me["id"])]]
    boards = {}
    for key, label, get in (
        ("sessions", "Sessions this week", lambda r: r["week"]["sessions"]),
        ("volume_kg", "Volume this week (kg)", lambda r: r["week"]["volume_kg"]),
        ("cardio_km", "Cardio this week (km)", lambda r: r["week"]["cardio_km"]),
        ("streak", "Weekly streak", lambda r: r["streak"]["weeks"]),
    ):
        ranked = sorted(rows, key=lambda r: -get(r))
        boards[key] = {"label": label, "rows": [{**r["user"], "value": get(r), "me": r["user"]["id"] == me["id"]} for r in ranked]}
    return {"week_start": rows[0]["week"]["week_start"], "boards": boards}


def profile(me: dict, uid: int) -> dict:
    user = _visible(me["id"], uid)
    with as_user(user):
        w, cd = _activity_days()
        prs, lifts = _pr_index()
        out = {"user": {"id": user["id"], "username": user["username"]}, "me": uid == me["id"],
               "week": _week_totals(), "streak": _streak(w, cd), "plan": _plan_summary(),
               "all_time_workouts": svc.stats(1)["all_time_workouts"], "top_lifts": lifts[:8],
               "calendar": sorted({svc.local_date(x["started_at"]) for x in w + cd if
                                   (datetime.now(timezone.utc) - datetime.fromisoformat(x["started_at"].replace("Z", "+00:00"))).days < 84})}
    if uid != me["id"]:  # head-to-head on lifts you both do
        with as_user(me):
            _, mine = _pr_index()
        mine_by = {m["exercise"].lower(): m for m in mine}
        out["head_to_head"] = [{"exercise": l["exercise"], "them": l["e1rm_kg"], "me": mine_by[l["exercise"].lower()]["e1rm_kg"]}
                               for l in lifts if l["exercise"].lower() in mine_by][:8]
    return out
