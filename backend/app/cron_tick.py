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


def selftest(token: str) -> None:
    """One end-to-end check, switched on by SCHEDULER_SELFTEST=<token> on this service and run once per token:
    create a 'Scheduler test' schedule due next minute for the owner's Telegram chat; on later runs, report how
    it went and delete it."""
    import json
    from datetime import timedelta
    from zoneinfo import ZoneInfo

    from sqlalchemy import select

    from .config import settings
    from .db import AppSetting, Chat, SessionLocal, utcnow
    from .harness.memory import ShortTermMemory
    from .scheduler import Schedules

    key = f"selftest:{token}"[:64]
    store = Schedules(settings.owner_timezone)
    with SessionLocal() as db:
        done = db.get(AppSetting, key)
        chat = db.scalar(select(Chat).where(Chat.channel == "telegram").order_by(Chat.updated_at.desc()).limit(1))
    if done is not None:
        test = store.get(done.value)
        if test and test["lastStatus"]:
            print(f"selftest result: {test['lastStatus']}")
            store.delete(test["scheduleId"])
        elif test:
            print(f"selftest waiting: next={test['nextRunAt']}")
        return
    if chat is None or not chat.external_id:
        print("selftest: no Telegram chat found")
        return
    # The conversation where the earlier schedules were made (shortened), to see what was asked and answered.
    for m in json.loads(chat.messages or "[]")[-12:]:
        print(f"  chat {m.get('role')}: {str(m.get('content', ''))[:300]!r}")
    local = (utcnow() + timedelta(minutes=2)).replace(tzinfo=ZoneInfo("UTC")).astimezone(ZoneInfo(settings.owner_timezone))
    cron = f"{local.minute} {local.hour} {local.day} {local.month} *"
    session = ShortTermMemory().create_session(topic="Scheduled: Scheduler test").session_id
    test = store.create("Scheduler test", "Reply with one short line: the scheduler test worked and the current time "
                        "in Singapore.", cron, session, deliver_to=chat.external_id, once=True)
    with SessionLocal() as db:
        db.add(AppSetting(key=key, value=test["scheduleId"]))
        db.commit()
    print(f"selftest created [{test['scheduleId']}] cron={cron!r} next={test['nextRunAt']} to=chat {chat.external_id}")


def main() -> int:
    if os.environ.get("SCHEDULER_SELFTEST"):
        try:
            selftest(os.environ["SCHEDULER_SELFTEST"])
        except Exception as exc:  # noqa: BLE001 - never block the normal tick
            print(f"selftest error: {type(exc).__name__}: {exc}")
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
