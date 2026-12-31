"""Run by the Railway cron job every few minutes: wake the API only if a scheduled task is due.

It reads the schedules table directly (cheap, no API wake-up) and calls POST {API_URL}/cron/tick only
when something is due, so the API sleeps the rest of the time.
"""
from __future__ import annotations

import os
import sys
import time

import httpx

from .scheduler import any_due, summary


def main() -> int:
    for line in summary():  # what the scheduler sees, for the logs (no secrets)
        print(line)
    if not any_due():
        print("nothing due")
        return 0
    url = os.environ.get("API_URL", "").rstrip("/") + "/cron/tick"
    for attempt in range(4):  # the API may take a few seconds to wake up
        try:
            r = httpx.post(url, timeout=60)
            print(f"tick: HTTP {r.status_code} {r.text[:200]}")
            if r.status_code < 500:
                return 0
        except httpx.HTTPError as exc:
            print(f"tick failed: {exc}")
        time.sleep(10 * (attempt + 1))
    return 1


if __name__ == "__main__":
    sys.exit(main())
