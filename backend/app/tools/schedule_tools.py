"""schedule_task / list_schedules / pause_schedule / resume_schedule / delete_schedule."""
from __future__ import annotations

from sqlalchemy import select

from ..db import Chat, SessionLocal
from ..scheduler import CronError, Schedules
from .registry import Tool, ToolContext, ToolOutput, schema


def _telegram_chat_of(session_id: str) -> str:
    with SessionLocal() as db:
        chat = db.scalar(select(Chat).where(Chat.session_id == session_id))
        return chat.external_id or "" if chat is not None and chat.channel == "telegram" else ""


def _line(s: dict) -> str:
    state = f"next {s['nextRunAt'][:16].replace('T', ' ')} UTC" if s["enabled"] else "paused"
    where = s["deliverTo"] or "your Telegram"
    last = f", last: {s['lastStatus']}" if s["lastStatus"] else ""
    return f"- [{s['scheduleId']}] {s['title']}: {s['when']} ({s['timezone']}), to {where}, {state}{last}"


def make_schedule_tools(schedules: Schedules, new_session) -> list[Tool]:
    """new_session(title) -> session_id of a fresh chat that will hold the schedule's results."""

    def schedule_task(ctx: ToolContext, title: str, task: str, cron: str, deliver_to: str = "") -> ToolOutput:
        deliver_to = deliver_to.strip() or _telegram_chat_of(ctx.session_id)
        try:
            s = schedules.create(title, task, cron, new_session(title), deliver_to=deliver_to)
        except CronError as exc:
            return ToolOutput(f"Couldn't save the schedule: {exc}", is_error=True)
        return ToolOutput("Saved.\n" + _line(s) + "\nTell the owner when it runs first, in their time zone. "
                          "Each run's result also appears in a web chat named after the schedule.")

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
             "Save a recurring task, e.g. 'every weekday at 9 send me AI news'. At each time the task prompt runs "
             "with all your tools and the reply is posted to the owner's Telegram (or a Telegram channel). "
             f"Times are in the owner's time zone ({schedules.tz}). Convert the request to a 5-field cron: "
             "minute hour day-of-month month day-of-week (0=Sunday), e.g. weekdays at 9:00 = '0 9 * * 1-5', "
             "every Monday 8:30 = '30 8 * * 1', daily 7pm = '0 19 * * *'. Write `task` as a complete instruction "
             "for your future self, who won't see this chat.",
             schema({"title": {"type": "string", "description": "Short name, e.g. 'AI news'."},
                     "task": {"type": "string", "description": "What to do at each run, fully spelled out."},
                     "cron": {"type": "string", "description": "5-field cron in the owner's time zone."},
                     "deliver_to": {"type": "string", "description": "Optional Telegram channel (@name) or chat id. "
                                    "Default: the owner's own Telegram chat."}},
                    ["title", "task", "cron"]),
             schedule_task),
        Tool("list_schedules", "List the owner's scheduled tasks with ids, times and last result.", schema(),
             list_schedules),
        Tool("pause_schedule", "Pause a scheduled task (it stays saved).", schema(sid, ["schedule_id"]),
             pause_schedule),
        Tool("resume_schedule", "Resume a paused scheduled task.", schema(sid, ["schedule_id"]), resume_schedule),
        Tool("delete_schedule", "Delete a scheduled task for good.", schema(sid, ["schedule_id"]), delete_schedule),
    ]
