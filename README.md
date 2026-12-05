# Ironbook

Self-hosted workout logger: mobile web app (installable PWA) + REST API + MCP server, one container.

- UI: https://air.tailb5958c.ts.net (via `tailscale serve`), also http://100.95.48.85:8710 (Tailscale IP) and http://air.tailb5958c.ts.net; locally http://127.0.0.1:8711
- MCP (streamable HTTP, stateless): `https://air.tailb5958c.ts.net/mcp`
- REST docs: `/api/docs`
- Data: SQLite in Podman volume `ironbook-data` (`/data/ironbook.db`). Export: `/api/export`.

## Deploy / update
    ./deploy.sh                                              # build, (re)start container, apply tailscale serve

## Connect an agent
    claude mcp add --transport http ironbook https://air.tailb5958c.ts.net/mcp

Tools: list_exercises, create_exercise, list_workouts, get_workout, log_workout, update_workout,
delete_workout, exercise_history, personal_records, training_stats, list_routines, save_routine, delete_routine.

Security: no app-level auth; access is limited to the tailnet (port bound to loopback, exposed only by tailscale serve).
MCP rejects Host headers not in IRONBOOK_ALLOWED_HOSTS (DNS-rebinding protection).
