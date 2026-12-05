#!/usr/bin/env python3
"""Copy recent Garmin cardio activities (runs, rides, swims...) into Ironbook for the hybrid load view.

Uses the same Garmin MCP server as garmin_readiness.py. Strength activities recorded on the watch are
skipped (Ironbook already has the lifting). Re-running is safe: activities are keyed by Garmin id.

Usage: garmin_cardio.py [days]      (default 14; use e.g. 180 once to backfill)
Env:   GARMIN_MCP_CMD, IRONBOOK_URL  (see garmin_readiness.py)
"""
from __future__ import annotations

import json
import os
import sys
import urllib.request
from datetime import date, timedelta

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from garmin_readiness import CMD, IRONBOOK, Mcp  # noqa: E402

SKIP = ("strength", "training", "yoga", "pilates", "breathwork", "meditation", "fitness_equipment")


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 14
    end = date.today()
    start = end - timedelta(days=days)
    g = Mcp(CMD)
    out = []
    try:
        page = 0
        while True:
            res = g.tool("get_activities_by_date", start_date=start.isoformat(), end_date=end.isoformat(),
                         page=page, page_size=100) or {}
            for a in res.get("activities", []):
                t = (a.get("type") or "").lower()
                if any(k in t for k in SKIP) or not a.get("duration_seconds"):
                    continue
                d = g.tool("get_activity", activity_id=a["id"]) or {}
                out.append({
                    "source": "garmin", "external_id": str(a["id"]), "sport": t, "name": a.get("name"),
                    "started_at": (d.get("start_time_gmt") or "").split(".")[0] + "Z" if d.get("start_time_gmt") else None,
                    "duration_s": d.get("duration_seconds") or a.get("duration_seconds"),
                    "distance_m": d.get("distance_meters") or a.get("distance_meters"),
                    "avg_hr": d.get("avg_hr_bpm") or a.get("avg_hr_bpm"), "max_hr": d.get("max_hr_bpm") or a.get("max_hr_bpm"),
                    "training_load": d.get("training_load"),
                })
            if not res.get("has_more"):
                break
            page = res.get("next_page", page + 1)
    finally:
        g.close()
    out = [a for a in out if a["started_at"]]
    if not out:
        print(f"No Garmin cardio between {start} and {end}.")
        return
    req = urllib.request.Request(f"{IRONBOOK}/api/cardio", method="POST", data=json.dumps(out).encode(),
                                 headers={"Content-Type": "application/json"})
    with urllib.request.urlopen(req) as r:
        res = json.load(r)
    print(f"{start} → {end}: {len(out)} activities ({res['added']} new, {res['updated']} updated)")


if __name__ == "__main__":
    main()
