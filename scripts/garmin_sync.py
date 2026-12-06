#!/usr/bin/env python3
"""One Garmin → Ironbook sync pass: last night's readiness (sleep, HRV, resting HR) and the last 14 days of cardio.

Meant to run every couple of hours from launchd (com.ironbook.garmin-sync, StartInterval) rather than at fixed
clock times: interval jobs also catch up after the Mac was asleep, and a watch that syncs late still gets picked
up on the next pass. Every step is an upsert, so running it often is harmless.
"""
from __future__ import annotations

import os
import subprocess
import sys
from datetime import datetime

HERE = os.path.dirname(os.path.abspath(__file__))


def step(name: str, *args: str) -> bool:
    r = subprocess.run([sys.executable, os.path.join(HERE, name), *args], capture_output=True, text=True, timeout=600)
    out = (r.stdout + r.stderr).strip().splitlines()
    print(f"  {name}: {'ok' if r.returncode == 0 else f'exit {r.returncode}'} · {out[-1] if out else ''}")
    return r.returncode == 0


def main() -> None:
    print(f"{datetime.now():%Y-%m-%d %H:%M} sync")
    ok = step("garmin_readiness.py")
    ok = step("garmin_cardio.py", "14") and ok
    sys.stdout.flush()
    sys.exit(0 if ok else 1)


if __name__ == "__main__":
    main()
