# Ironbook

Self-hosted workout logger: mobile web app (installable PWA) + REST API + MCP server, one container.

- UI: `https://<host>.<tailnet>.ts.net` (via `tailscale serve`), also `http://<tailscale-ip>:8710`, `http://<host>:8710` and `http://<host>.<tailnet>.ts.net`; locally http://127.0.0.1:8711
- MCP (streamable HTTP, stateless): `https://<host>.<tailnet>.ts.net/mcp` (or http://127.0.0.1:8711/mcp on the host)
- REST docs: `/api/docs`
- Data: SQLite in Podman volume `ironbook-data` (`/data/ironbook.db`). Export: `/api/export`.

## Deploy / update
    ./deploy.sh                                              # build, (re)start container, apply tailscale serve

## Connect an agent
    claude mcp add --transport http ironbook https://<host>.<tailnet>.ts.net/mcp

Tools: list_exercises, create_exercise, list_workouts, get_workout, log_workout, update_workout,
delete_workout, exercise_history, personal_records, training_stats, list_routines, save_routine, delete_routine,
list_plans, get_plan, todays_session, create_plan, update_plan, delete_plan, set_plan_session,
update_plan_session, delete_plan_session, link_workout_to_session, log_readiness, get_readiness, suggest_load.

## Training plans
Multi-week plans with one session per weekday (from a routine or explicit targets), weekly load progression
(+kg/week, per-exercise overrides, % steps, periodic deloads) and a calendar with adherence. `get_plan` returns a
markdown calendar for agents. A workout logged on a planned day links to that session automatically.

Security: no app-level auth; access is limited to the tailnet (port bound to loopback, exposed only by tailscale serve).
MCP rejects Host headers not in IRONBOOK_ALLOWED_HOSTS (DNS-rebinding protection).

## Readiness and suggested loads
Each day gets a 0-100 readiness score from whatever is logged: Garmin sleep score, overnight HRV against its
baseline band, Garmin's morning training readiness, and an in-app check-in (energy, soreness, motivation).
Green (70+) progresses, amber (50-69) holds loads, red backs off ~10% with one set fewer.

Planned sessions show a suggested load per exercise (double progression on last session's working sets and
RPE, the plan's target, time since last done, and today's readiness) and start pre-filled with it.
After each working set the workout screen asks for RPE (toggle in Settings).

Pull last night's Garmin data into Ironbook (uses a stdio Garmin MCP server, by default `~/.local/bin/garmin-mcp-podman`):

    python3 scripts/garmin_readiness.py            # today
    python3 scripts/garmin_readiness.py 2026-12-05

## Warm-ups and plates
In a workout, an exercise's ••• menu → "Warm-up sets & plates" shows a warm-up ramp and the plates to load
(per side on a barbell, on the belt for weighted pull-ups/dips, per hand for dumbbells) and can add the
ramp as warm-up sets. Bar weight, available plates and dumbbell steps are in Settings, which also has a
standalone plate calculator.

## Muscle heatmap and hybrid load (Progress tab)
- **Muscle heatmap:** front/back body map shaded by working sets per muscle in a 7-day window (primary muscle = 1 set,
  secondary = ½; target 10-20 a week). Muscles per exercise are inferred from the name; override with the
  `set_exercise_muscles` MCP tool or `PUT /api/exercises/{id}/muscles`. MCP: `muscle_heatmap`.
- **Hybrid load:** lifting and Garmin cardio on one session-RPE scale (minutes × effort), weekly stacked bars, and the
  acute:chronic ratio (last 7 days vs the usual week of the 4 before) with a warning above 1.3 / 1.5.
  MCP: `hybrid_load`, `log_cardio`, `list_cardio`.
- Garmin cardio sync: `python3 scripts/garmin_cardio.py [days]` (default 14; 200 to backfill).
- Scheduled sync: `scripts/garmin_sync.py` runs readiness + cardio; `scripts/com.ironbook.garmin-sync.plist` runs it
  every 2 hours (interval, not clock times, so it can't silently miss a day). Log: ~/Library/Logs/ironbook-garmin-sync.log.

## Cloud (AWS Lightsail)

Since 2026-12-08 the live copy runs on a $5/mo Lightsail nano instance (`ironbook`, eu-central-1, static IP
`ironbook-ip` <server-ip>) at **https://<server-ip-with-dashes>.sslip.io**, behind Caddy (automatic Let's Encrypt).

- Accounts (`IRONBOOK_AUTH=users` in `/etc/ironbook/ironbook.env`): anyone can register at `/register`
  (`IRONBOOK_REGISTRATION=closed` turns that off). Each user has their own SQLite file (`users/<id>.db`; Stanimir's
  is the original `ironbook.db`), accounts and sessions are in `users.db`. Browsers get a 400-day session cookie;
  scripts and MCP clients send `Authorization: Bearer <API token>` (Settings → Account → API token).
  Admin: `sudo -u ironbook env $(sudo cat /etc/ironbook/ironbook.env | xargs) /opt/ironbook/venv/bin/python -m app.auth token <user>`.
  Unset = single user, no login (Air/tailnet).
- App: systemd `ironbook.service` (venv in `/opt/ironbook`, listens on 127.0.0.1:8000); DB `/var/lib/ironbook/ironbook.db`.
- Backups: Lightsail automatic daily snapshots (01:00 UTC, last 7) plus `/etc/cron.daily/ironbook-backup`
  (sqlite `.backup` copies of every database in `/var/lib/ironbook/backups`, last 14 days).
- Update: `./deploy-aws.sh` (SSH key `~/.ssh/ironbook-lightsail.pem`).
- Garmin sync on the Air reads `IRONBOOK_URL` / `IRONBOOK_TOKEN` from `~/.config/ironbook/sync.env`.
- MCP: `claude mcp add --transport http ironbook https://<server-ip-with-dashes>.sslip.io/mcp --header "Authorization: Bearer <API token>"`
- Friends (accounts mode): Friends tab with a feed of your and your friends' workouts and cardio (PR badges,
  reactions, comments), a weekly leaderboard (sessions, volume, cardio km, streak) and profiles (streak, 12-week
  activity grid, current plan and goal, best lifts, head-to-head lifts). Internal platform: every account is
  friends with every other one automatically (no requests). Reactions/comments live in users.db (app/social.py).
- Profile pictures: Settings → Account → Add photo. The browser crops to a 256 px square JPEG (~30 KB) before upload;
  files live in `/var/lib/ironbook/avatars/<user id>` (copied by the nightly backup), served at `/api/avatars/<id>` to signed-in users.
