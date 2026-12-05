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
update_plan_session, delete_plan_session, link_workout_to_session.

## Training plans
Multi-week plans with one session per weekday (from a routine or explicit targets), weekly load progression
(+kg/week, per-exercise overrides, % steps, periodic deloads) and a calendar with adherence. `get_plan` returns a
markdown calendar for agents. A workout logged on a planned day links to that session automatically.

Security: no app-level auth; access is limited to the tailnet (port bound to loopback, exposed only by tailscale serve).
MCP rejects Host headers not in IRONBOOK_ALLOWED_HOSTS (DNS-rebinding protection).
