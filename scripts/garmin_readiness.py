#!/usr/bin/env python3
"""Copy last night's recovery data from Garmin into Ironbook's readiness log.

Talks MCP over stdio to a Garmin MCP server (Taxuspt/garmin_mcp, e.g. run in a container) and PUTs
sleep score, sleep hours, overnight HRV with its baseline band, resting HR and Garmin's morning
training readiness (when the watch provides it) to Ironbook's /api/readiness/{date}.

Usage: garmin_readiness.py [YYYY-MM-DD]
Env:   GARMIN_MCP_CMD  command that starts the Garmin MCP server on stdio (default ~/.local/bin/garmin-mcp-podman)
       IRONBOOK_URL    Ironbook base URL (default http://127.0.0.1:8711)
       IRONBOOK_TOKEN  Ironbook password, sent as a Bearer token (only when the server has one)
"""
from __future__ import annotations

import json
import os
import shlex
import subprocess
import sys
import urllib.request
from datetime import date

CMD = shlex.split(os.environ.get("GARMIN_MCP_CMD", os.path.expanduser("~/.local/bin/garmin-mcp-podman")))
# Optional KEY=VALUE overrides (e.g. IRONBOOK_URL / IRONBOOK_TOKEN for the cloud server), so the
# LaunchAgent needs no edit when the server moves.
_ENV_FILE = os.path.expanduser("~/.config/ironbook/sync.env")
if os.path.exists(_ENV_FILE):
    for _line in open(_ENV_FILE):
        _k, _, _v = _line.strip().partition("=")
        if _k and not _k.startswith("#") and _v:
            os.environ.setdefault(_k.strip(), _v.strip())
IRONBOOK = os.environ.get("IRONBOOK_URL", "http://127.0.0.1:8711").rstrip("/")
HEADERS = {"Content-Type": "application/json"}
if os.environ.get("IRONBOOK_TOKEN"):
    HEADERS["Authorization"] = "Bearer " + os.environ["IRONBOOK_TOKEN"]


class Mcp:
    def __init__(self, cmd: list[str]):
        self.p = subprocess.Popen(cmd, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, bufsize=1)
        self.n = 0
        self.rpc("initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                "clientInfo": {"name": "ironbook-readiness", "version": "1"}})
        self.send({"jsonrpc": "2.0", "method": "notifications/initialized"})

    def send(self, msg: dict) -> None:
        self.p.stdin.write(json.dumps(msg) + "\n")
        self.p.stdin.flush()

    def rpc(self, method: str, params: dict) -> dict:
        self.n += 1
        self.send({"jsonrpc": "2.0", "id": self.n, "method": method, "params": params})
        while True:
            line = self.p.stdout.readline()
            if not line:
                raise RuntimeError("Garmin MCP server exited")
            msg = json.loads(line)
            if msg.get("id") == self.n:
                if "error" in msg:
                    raise RuntimeError(msg["error"])
                return msg["result"]

    def tool(self, name: str, **args):
        res = self.rpc("tools/call", {"name": name, "arguments": args})
        text = "".join(c.get("text", "") for c in res.get("content", []))
        try:
            return json.loads(text)
        except ValueError:
            return None  # "No data found..." messages

    def close(self) -> None:
        self.p.stdin.close()
        self.p.wait(timeout=30)


def main() -> None:
    day = sys.argv[1] if len(sys.argv) > 1 else date.today().isoformat()
    g = Mcp(CMD)
    try:
        sleep = g.tool("get_sleep_summary", date=day) or {}
        hrv = g.tool("get_hrv_data", date=day) or {}
        ready = g.tool("get_morning_training_readiness", date=day) or {}
    finally:
        g.close()
    body = {
        "source": "garmin",
        "sleep_score": sleep.get("sleep_score"),
        "sleep_hours": sleep.get("sleep_hours"),
        "resting_hr": sleep.get("resting_heart_rate_bpm"),
        "hrv_ms": hrv.get("last_night_avg_hrv_ms") or sleep.get("avg_overnight_hrv"),
        "hrv_low": hrv.get("baseline_balanced_low_ms"),
        "hrv_high": hrv.get("baseline_balanced_upper_ms"),
        "garmin_readiness": ready.get("score") if isinstance(ready, dict) else None,
    }
    body = {k: v for k, v in body.items() if v is not None}
    if len(body) == 1:
        sys.exit(f"No Garmin recovery data for {day} yet (has the watch synced?)")
    req = urllib.request.Request(f"{IRONBOOK}/api/readiness/{day}", method="PUT", data=json.dumps(body).encode(),
                                 headers=HEADERS)
    with urllib.request.urlopen(req) as r:
        out = json.load(r)
    print(f"{day}: readiness {out['score']} ({out['band']}) · " + " · ".join(f"{c['name']} {c['detail']}" for c in out["components"]))


if __name__ == "__main__":
    main()
