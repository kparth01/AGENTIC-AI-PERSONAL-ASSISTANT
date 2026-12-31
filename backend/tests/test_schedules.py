"""v10: scheduled tasks run on time (Singapore), once each, and post their result to Telegram."""
import time
from datetime import datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import update

import app.cron_tick as cron_tick
import app.main as main
from app.config import settings
from app.db import Chat, Schedule, SessionLocal, utcnow
from app.llm.base import LLMResponse, ToolCall
from app.scheduler import Cron, CronError, Schedules, describe, next_run_utc
from app.tools.schedule_tools import make_schedule_tools
from conftest import FakeLLM
from test_harness import make_agent


def test_weekdays_at_nine_singapore():
    # Friday 2027-01-08 10:00 SGT (02:00 UTC) -> Monday 09:00 SGT = 01:00 UTC.
    assert next_run_utc("0 9 * * 1-5", "Asia/Singapore", datetime(2027, 1, 8, 2, 0)) == datetime(2027, 1, 11, 1, 0)
    # Thursday 08:59 SGT -> the same day at 09:00.
    assert next_run_utc("0 9 * * mon-fri", "Asia/Singapore", datetime(2027, 1, 7, 0, 59)) == datetime(2027, 1, 7, 1, 0)


def test_cron_fields():
    c = Cron("*/15 8-9 * * *")
    assert c.next_after(datetime(2027, 1, 1, 8, 50)) == datetime(2027, 1, 1, 9, 0)
    assert c.next_after(datetime(2027, 1, 1, 9, 45)) == datetime(2027, 1, 2, 8, 0)
    # Day-of-month and day-of-week both set: either matches (1st of the month, or a Sunday).
    both = Cron("0 0 1 * 0")
    assert both.next_after(datetime(2027, 1, 1, 0, 0)) == datetime(2027, 1, 3, 0, 0)
    assert Cron("0 0 * * 7").next_after(datetime(2027, 1, 1)) == datetime(2027, 1, 3)  # 7 = Sunday
    assert Cron("30 6 29 2 *").next_after(datetime(2027, 3, 1)) == datetime(2028, 2, 29, 6, 30)
    for bad in ("0 9 * *", "61 * * * *", "0 25 * * *", "x * * * *", "0 0 31 2 *"):
        with pytest.raises(CronError):
            Cron(bad).next_after(datetime(2027, 1, 1))
    assert describe("0 9 * * 1-5") == "weekdays at 09:00"
    assert describe("30 19 * * *") == "every day at 19:30"
    assert describe("0 8 * * 1") == "every Monday at 08:00"


def test_each_occurrence_runs_once_and_late_runs_are_skipped():
    store = Schedules("Asia/Singapore")
    a = store.create("AI news", "Send me AI news", "0 9 * * *", session_id="s-a")
    b = store.create("Old", "Something", "0 9 * * *", session_id="s-b")
    now = utcnow()
    with SessionLocal() as db:
        db.execute(update(Schedule).where(Schedule.schedule_id == a["scheduleId"])
                   .values(next_run_at=now - timedelta(minutes=3)))
        db.execute(update(Schedule).where(Schedule.schedule_id == b["scheduleId"])
                   .values(next_run_at=now - timedelta(hours=5)))
        db.commit()
    claimed = {s["scheduleId"]: run for s, run in store.claim_due(now)}
    assert claimed == {a["scheduleId"]: True, b["scheduleId"]: False}
    assert store.claim_due(now) == []  # already advanced: a second ticker gets nothing
    assert store.get(a["scheduleId"])["nextRunAt"] > now.isoformat()
    assert "skipped" in store.get(b["scheduleId"])["lastStatus"]
    paused = store.set_enabled(a["scheduleId"], False)
    assert paused["enabled"] is False and paused["nextRunAt"] is None
    assert store.delete(b["scheduleId"]) and store.get(b["scheduleId"]) is None


async def test_assistant_saves_a_schedule_from_telegram():
    call = LLMResponse(text="", stop_reason="tool_use", input_tokens=200, tool_calls=[ToolCall(
        id="c1", name="schedule_task",
        arguments={"title": "AI news", "task": "Search the web for today's top AI news and send 5 bullets.",
                   "cron": "0 9 * * 1-5"})])
    llm = FakeLLM([call, LLMResponse(text="Done: weekdays at 09:00 Singapore time.", input_tokens=300)])
    agent = make_agent(llm)
    store = Schedules("Asia/Singapore")
    agent.tools.extend(make_schedule_tools(store, lambda t: agent.short_term.create_session(topic=t).session_id))
    state = agent.short_term.create_session(channel="telegram", external_id="555")
    result = await agent.run_turn(state.session_id, "every weekday at 9 send me AI news", channel="telegram")
    assert "09:00" in result.reply
    [s] = store.list()
    assert s["cron"] == "0 9 * * 1-5" and s["when"] == "weekdays at 09:00" and s["deliverTo"] == "555"
    assert s["sessionId"] != state.session_id  # results go to the schedule's own chat


class FakeTelegram:
    enabled = True

    def __init__(self):
        self.sent = []

    async def send_result(self, chat_id, header, result):
        self.sent.append((chat_id, header, result.reply))
        return True

    async def start(self):
        pass

    async def stop(self):
        pass

    def mode(self):
        return "fake"


def test_cron_tick_runs_due_task_and_posts_to_telegram(monkeypatch):
    llm = FakeLLM([LLMResponse(text="Top AI news: ...", input_tokens=100)])
    monkeypatch.setattr(main, "make_llm", lambda s: llm)
    monkeypatch.setattr(settings, "app_access_key", "")
    monkeypatch.setattr(settings, "telegram_allowed_user_ids", ["4242"])
    fake = FakeTelegram()
    monkeypatch.setattr(main, "TelegramBot", lambda *a, **k: fake)
    with TestClient(main.app) as c:
        agent = c.app.state.agent
        session = agent.short_term.create_session(topic="Scheduled: AI news").session_id
        s = agent.schedules.create("AI news", "Send me AI news", "0 9 * * 1-5", session_id=session)
        assert c.post("/cron/tick").json() == {"started": 0}  # not due yet
        with SessionLocal() as db:
            db.execute(update(Schedule).values(next_run_at=utcnow() - timedelta(minutes=1)))
            db.commit()
        assert c.post("/cron/tick").json() == {"started": 1}
        for _ in range(100):
            if agent.schedules.get(s["scheduleId"])["lastStatus"]:
                break
            time.sleep(0.05)
        assert agent.schedules.get(s["scheduleId"])["lastStatus"] == "sent to Telegram 4242"
        assert fake.sent == [("4242", "⏰ AI news", "Top AI news: ...")]
        assert c.post("/cron/tick").json() == {"started": 0}  # ran once
        # The run is in the schedule's chat, and schedule tools were off during it.
        assert agent.short_term.load(session).transcript[-1]["content"] == "Top AI news: ..."
        run_call = [x for x in llm.calls if x["tools"] is not None][-1]
        assert not any(t["name"].endswith("schedule") or t["name"] == "schedule_task" for t in run_call["tools"])
        assert "nobody is here to answer" in run_call["messages"][-1]["content"]
        # Web UI routes: list, pause, delete.
        listed = c.get("/schedules").json()
        assert listed["timezone"] == "Asia/Singapore" and listed["schedules"][0]["title"] == "AI news"
        assert c.patch(f"/schedules/{s['scheduleId']}", json={"enabled": False}).json()["enabled"] is False
        assert c.delete(f"/schedules/{s['scheduleId']}").json() == {"deleted": True}


def test_cron_job_wakes_the_api_only_when_something_is_due(monkeypatch):
    posts = []

    class R:
        status_code, text = 200, '{"started": 1}'

    monkeypatch.setattr(cron_tick.httpx, "post", lambda url, timeout: posts.append(url) or R())
    monkeypatch.setenv("API_URL", "https://api.example/")
    assert cron_tick.main() == 0 and posts == []
    store = Schedules("Asia/Singapore")
    store.create("x", "y", "* * * * *", session_id="s")
    with SessionLocal() as db:
        db.execute(update(Schedule).values(next_run_at=utcnow() - timedelta(minutes=1)))
        db.commit()
    assert cron_tick.main() == 0 and posts == ["https://api.example/cron/tick"]


# ---- the 31 Dec bug: "4:30 PM" was saved as 04:30 by the model's cron ---------------------------------
from app.scheduler import build_cron, local_text, parse_time  # noqa: E402


def test_times_are_parsed_by_code_and_ambiguous_ones_refused():
    assert parse_time("4:30 PM") == (16, 30)
    assert parse_time("4:30pm") == (16, 30)
    assert parse_time("9am") == (9, 0)
    assert parse_time("12:15 am") == (0, 15)
    assert parse_time("12 pm") == (12, 0)
    assert parse_time("16:30") == (16, 30)
    assert parse_time("04:30") == (4, 30)  # a leading zero means 24-hour
    with pytest.raises(CronError, match="AM or PM"):
        parse_time("4:30")
    with pytest.raises(CronError):
        parse_time("25:00")
    assert build_cron("4:30 PM", "daily") == ("30 16 * * *", False)
    assert build_cron("9am", "weekdays") == ("0 9 * * 1-5", False)
    assert build_cron("19:00", "mon,wed,fri") == ("0 19 * * 1,3,5", False)


def test_one_off_runs_today_or_tomorrow_and_switches_itself_off():
    at_1615_sgt = datetime(2026, 12, 31, 8, 15)  # 16:15 in Singapore
    assert build_cron("4:30 PM", "once", tz_name="Asia/Singapore", now_utc=at_1615_sgt) == ("30 16 31 12 *", True)
    assert build_cron("9am", "once", tz_name="Asia/Singapore", now_utc=at_1615_sgt) == ("0 9 1 1 *", True)
    with pytest.raises(CronError, match="passed"):
        build_cron("10:00 am", "once", "2026-12-30", "Asia/Singapore", now_utc=at_1615_sgt)
    store = Schedules("Asia/Singapore")
    s = store.create("Test", "Say hi", "30 16 31 12 *", session_id="s1", once=True)
    with SessionLocal() as db:
        db.execute(update(Schedule).values(next_run_at=utcnow() - timedelta(minutes=1)))
        db.commit()
    assert [x["scheduleId"] for x, run in store.claim_due()] == [s["scheduleId"]]
    assert store.get(s["scheduleId"])["enabled"] is False  # won't come back next year
    assert local_text(datetime(2026, 12, 31, 8, 30), "Asia/Singapore", at_1615_sgt) == "today 16:30 (in 15 min)"


async def test_four_thirty_pm_on_telegram_is_saved_as_16_30():
    asked = LLMResponse(text="", stop_reason="tool_use", input_tokens=200, tool_calls=[ToolCall(
        id="c1", name="schedule_task", arguments={"title": "Test", "task": "Send a test message.",
                                                   "time": "4:30"})])
    fixed = LLMResponse(text="", stop_reason="tool_use", input_tokens=200, tool_calls=[ToolCall(
        id="c2", name="schedule_task", arguments={"title": "Test", "task": "Send a test message.",
                                                   "time": "4:30 PM", "days": "daily"})])
    llm = FakeLLM([asked, fixed, LLMResponse(text="Saved: daily at 16:30.", input_tokens=300)])
    agent = make_agent(llm)
    store = Schedules("Asia/Singapore")
    agent.tools.extend(make_schedule_tools(store, lambda t: agent.short_term.create_session(topic=t).session_id))
    state = agent.short_term.create_session(channel="telegram", external_id="555")
    await agent.run_turn(state.session_id, "Create a scheduler for 4:30 PM", channel="telegram")
    first = [m for m in llm.calls[1]["messages"] if m["role"] == "tool"][-1]
    assert first["is_error"] and "AM or PM" in first["content"]  # the bare 4:30 was refused, not guessed
    [s] = store.list()
    assert s["cron"] == "30 16 * * *" and s["when"] == "every day at 16:30"
    saved = [m for m in llm.calls[2]["messages"] if m["role"] == "tool"][-1]["content"]
    assert "every day at 16:30 Asia/Singapore time" in saved and "next run" in saved
