"""schedule_task / list_schedules / pause_schedule / resume_schedule / delete_schedule."""
from __future__ import annotations

from sqlalchemy import select

from ..db import Chat, SessionLocal
from ..scheduler import CronError, Schedules, build_cron
from .registry import Tool, ToolContext, ToolOutput, schema


def _telegram_chat_of(session_id: str) -> str:
    with SessionLocal() as db:
        chat = db.scalar(select(Chat).where(Chat.session_id == session_id))
        return chat.external_id or "" if chat is not None and chat.channel == "telegram" else ""


def _line(s: dict) -> str:
    state = f"next run {s['nextRunLocal']}" if s["enabled"] else ("done" if s["once"] and s["lastRunAt"] else "paused")
    where = s["deliverTo"] or "the owner's Telegram"
    last = f", last result: {s['lastStatus']}" if s["lastStatus"] else ""
    return f"- [{s['scheduleId']}] {s['title']}: {s['when']} {s['timezone']} time, to {where}, {state}{last}"


def make_schedule_tools(schedules: Schedules, new_session) -> list[Tool]:
    """new_session(title) -> session_id of a fresh chat that will hold the schedule's results."""

    def schedule_task(ctx: ToolContext, title: str, task: str, time: str = "", days: str = "daily", date: str = "",
                      cron: str = "", deliver_to: str = "") -> ToolOutput:
        deliver_to = deliver_to.strip() or _telegram_chat_of(ctx.session_id)
        try:
            once = False
            if not cron.strip():
                if not time.strip():
                    raise CronError("Give the time (e.g. 16:30).")
                cron, once = build_cron(time, days, date, schedules.tz)
            s = schedules.create(title, task, cron, new_session(title), deliver_to=deliver_to, once=once)
        except CronError as exc:
            return ToolOutput(f"Not saved: {exc}", is_error=True)
        return ToolOutput("Saved.\n" + _line(s) + "\nTell the owner exactly this time and first run, in these "
                          "words; don't restate it differently. Each run's result also appears in a web chat named "
                          "after the schedule.")

    def list_schedules(ctx: ToolContext) -> str:
        items = schedules.list()
        return "\n".join(_line(s) for s in items) if items else "No scheduled tasks."

    def _toggle(schedule_id: str, enabled: bool) -> ToolOutput:
        s = schedules.set_enabled(schedule_id.strip().strip("[]"), enabled)
        if s is None:
            return ToolOutput(f"No schedule {schedule_id}. Call list_schedules for the ids.", is_error=True)
        return ToolOutput(("Resumed.\n" if enabled else "Paused.\n") + _line(s))

    def pause_schedule(ctx: ToolContext, schedule_id: str) -> ToolOutput:
        return _toggle(schedule_id, False)

    def resume_schedule(ctx: ToolContext, schedule_id: str) -> ToolOutput:
        return _toggle(schedule_id, True)

    def delete_schedule(ctx: ToolContext, schedule_id: str) -> ToolOutput:
        if not schedules.delete(schedule_id.strip().strip("[]")):
            return ToolOutput(f"No schedule {schedule_id}. Call list_schedules for the ids.", is_error=True)
        return ToolOutput(f"Deleted schedule {schedule_id}.")

    sid = {"schedule_id": {"type": "string", "description": "The id shown by list_schedules, e.g. 3f9a1c2b."}}
    return [
        Tool("schedule_task",
             "Save a scheduled task, e.g. 'every weekday at 9am send me AI news' or a one-off 'at 4:30 PM today'. "
             "At each time the task runs with all your tools and the reply is posted to the owner's Telegram (or a "
             f"Telegram channel). Times are the owner's local time ({schedules.tz}). Pass the time as the owner "
             "said it, with AM/PM, or as 24-hour HH:MM (4:30 PM = 16:30). If the owner gave no AM/PM and it isn't "
             "obvious, ask first. Write `task` as a complete instruction for your future self, who won't see "
             "this chat.",
             schema({"title": {"type": "string", "description": "Short name, e.g. 'AI news'."},
                     "task": {"type": "string", "description": "What to do at each run, fully spelled out."},
                     "time": {"type": "string", "description": "Local time: '16:30', '4:30 PM' or '9am'."},
                     "days": {"type": "string", "description": "daily (default), weekdays, weekends, day names "
                              "like 'mon,wed,fri', or once (a single run: today, or tomorrow if the time "
                              "has passed, or on `date`)."},
                     "date": {"type": "string", "description": "For days=once only: YYYY-MM-DD."},
                     "cron": {"type": "string", "description": "Advanced, instead of time/days: a 5-field cron in "
                              "local time. Only for patterns time/days can't express."},
                     "deliver_to": {"type": "string", "description": "Optional Telegram channel (@name) or chat id. "
                                    "Default: the owner's own Telegram chat."}},
                    ["title", "task"]),
             schedule_task),
        Tool("list_schedules", "List the owner's scheduled tasks with ids, times and last result.", schema(),
             list_schedules),
        Tool("pause_schedule", "Pause a scheduled task (it stays saved).", schema(sid, ["schedule_id"]),
             pause_schedule),
        Tool("resume_schedule", "Resume a paused scheduled task.", schema(sid, ["schedule_id"]), resume_schedule),
        Tool("delete_schedule", "Delete a scheduled task for good.", schema(sid, ["schedule_id"]), delete_schedule),
    ]
