"""Scheduled tasks: "every weekday at 9, send me AI news".

A schedule is a prompt plus a 5-field cron expression in the owner's time zone. When it is due, the agent
runs the prompt in the schedule's own chat and the reply is posted to Telegram (the owner's chat, or a
channel the bot administers). Due schedules are run by the API's own minute loop while it is awake, and by
POST /cron/tick, which a small Railway cron job calls only when the database says something is due, so a
sleeping API is woken just for real work.
"""
from __future__ import annotations

import logging
import re
import uuid
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from sqlalchemy import select, update

from .db import Schedule, SessionLocal, utcnow

logger = logging.getLogger(__name__)

# A run that is this late (service down, limit hit) is skipped rather than run at a strange hour.
MISSED_GRACE = timedelta(hours=2)
MAX_SCHEDULES = 50

# ---- cron ---------------------------------------------------------------------------

_NAMES = {
    "jan": 1, "feb": 2, "mar": 3, "apr": 4, "may": 5, "jun": 6, "jul": 7, "aug": 8, "sep": 9, "oct": 10,
    "nov": 11, "dec": 12, "sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6,
}
_ALIASES = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@weekly": "0 0 * * 0", "@monthly": "0 0 1 * *",
            "@weekdays": "0 9 * * 1-5"}
_BOUNDS = [(0, 59), (0, 23), (1, 31), (1, 12), (0, 7)]


class CronError(ValueError):
    pass


def _field(text: str, lo: int, hi: int) -> set[int]:
    values: set[int] = set()
    for part in text.lower().split(","):
        step = 1
        if "/" in part:
            part, step_s = part.split("/", 1)
            if not step_s.isdigit() or int(step_s) < 1:
                raise CronError(f"bad step in {text!r}")
            step = int(step_s)
        if part in ("*", ""):
            start, end = lo, hi
        elif "-" in part:
            a, b = part.split("-", 1)
            start, end = _num(a), _num(b)
        else:
            start = _num(part)
            end = hi if step > 1 else start
        if not (lo <= start <= hi and lo <= end <= hi) or start > end:
            raise CronError(f"{text!r} is outside {lo}-{hi}")
        values.update(range(start, end + 1, step))
    return values


def _num(s: str) -> int:
    s = s.strip()
    if s in _NAMES:
        return _NAMES[s]
    if not s.isdigit():
        raise CronError(f"{s!r} is not a number")
    return int(s)


class Cron:
    """Standard 5-field cron: minute hour day-of-month month day-of-week (0 or 7 = Sunday)."""

    def __init__(self, expr: str):
        expr = _ALIASES.get(expr.strip().lower(), expr.strip())
        fields = expr.split()
        if len(fields) != 5:
            raise CronError("a schedule needs 5 fields: minute hour day-of-month month day-of-week")
        self.expr = " ".join(fields)
        self.minutes, self.hours, self.days, self.months, dows = (_field(f, lo, hi)
                                                                  for f, (lo, hi) in zip(fields, _BOUNDS))
        self.dows = {d % 7 for d in dows}
        self.any_day, self.any_dow = fields[2] == "*", fields[4] == "*"

    def _day_ok(self, d: datetime) -> bool:
        dom, dow = d.day in self.days, (d.weekday() + 1) % 7 in self.dows
        if self.any_day and self.any_dow:
            return True
        if self.any_day:
            return dow
        if self.any_dow:
            return dom
        return dom or dow  # cron's rule: either matches when both are restricted

    def next_after(self, after: datetime) -> datetime:
        """The first matching minute strictly after `after` (naive local time)."""
        t = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        limit = t + timedelta(days=366 * 5)
        while t < limit:
            if t.month not in self.months:
                t = (t.replace(day=1, hour=0, minute=0) + timedelta(days=32)).replace(day=1)
            elif not self._day_ok(t):
                t = t.replace(hour=0, minute=0) + timedelta(days=1)
            elif t.hour not in self.hours:
                t = t.replace(minute=0) + timedelta(hours=1)
            elif t.minute not in self.minutes:
                t += timedelta(minutes=1)
            else:
                return t
        raise CronError("that schedule never runs")


def next_run_utc(expr: str, tz_name: str, after_utc: datetime | None = None) -> datetime:
    """Next run as a naive UTC datetime (how the database stores times)."""
    tz = ZoneInfo(tz_name)
    after = (after_utc or utcnow()).replace(tzinfo=timezone.utc).astimezone(tz).replace(tzinfo=None)
    local = Cron(expr).next_after(after)
    return local.replace(tzinfo=tz).astimezone(timezone.utc).replace(tzinfo=None)


def describe(expr: str) -> str:
    """Short human wording for common shapes; falls back to the expression."""
    try:
        c = Cron(expr)
    except CronError:
        return expr
    f = c.expr.split()
    if len(c.minutes) == 1 and len(c.hours) == 1:
        at = f"{next(iter(c.hours)):02d}:{next(iter(c.minutes)):02d}"
        if c.any_day and c.any_dow and f[3] == "*":
            return f"every day at {at}"
        if c.any_day and f[3] == "*" and c.dows == {1, 2, 3, 4, 5}:
            return f"weekdays at {at}"
        if c.any_day and f[3] == "*" and len(c.dows) == 1:
            day = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"][next(iter(c.dows))]
            return f"every {day} at {at}"
    return f"cron {c.expr}"


# ---- plain-language times ----------------------------------------------------------------

_DAYS = {"daily": "*", "every day": "*", "weekdays": "1-5", "weekends": "0,6", "once": "*"}
_DAY_NAMES = {"sun": 0, "mon": 1, "tue": 2, "wed": 3, "thu": 4, "fri": 5, "sat": 6}


def parse_time(text: str) -> tuple[int, int]:
    """'16:30', '4:30 PM', '9am', '09:00' -> (hour, minute). A bare '4:30' is ambiguous and refused."""
    m = re.fullmatch(r"\s*(\d{1,2})(?:[:.](\d{2}))?\s*([ap])?\.?\s*(?:m\.?)?\s*", text.lower())
    if not m:
        raise CronError(f"Can't read the time {text!r}; use 24-hour HH:MM like 16:30.")
    raw_hour, minute, ampm = m.group(1), int(m.group(2) or 0), m.group(3)
    hour = int(raw_hour)
    if minute > 59:
        raise CronError(f"{text!r} has an invalid minute.")
    if ampm:
        if not 1 <= hour <= 12:
            raise CronError(f"{text!r} isn't a valid 12-hour time.")
        hour = hour % 12 + (12 if ampm == "p" else 0)
    elif 1 <= hour <= 12 and not raw_hour.startswith("0"):
        raise CronError(f"{text!r} could be AM or PM. Ask the owner which, or pass 24-hour time "
                        f"({hour:02d}:{minute:02d} or {hour % 12 + 12:02d}:{minute:02d}).")
    elif hour > 23:
        raise CronError(f"{text!r} isn't a valid time.")
    return hour, minute


def build_cron(time_text: str, days: str = "daily", date_text: str = "", tz_name: str = "Asia/Singapore",
               now_utc: datetime | None = None) -> tuple[str, bool]:
    """Turn a time and days into (cron, once). days: daily, weekdays, weekends, mon,wed,fri or once."""
    hour, minute = parse_time(time_text)
    key = (days or "daily").strip().lower()
    if key == "once":
        tz = ZoneInfo(tz_name)
        now_local = (now_utc or utcnow()).replace(tzinfo=timezone.utc).astimezone(tz).replace(tzinfo=None)
        if date_text.strip():
            try:
                day = datetime.strptime(date_text.strip(), "%Y-%m-%d")
            except ValueError as exc:
                raise CronError("date must be YYYY-MM-DD.") from exc
            when = day.replace(hour=hour, minute=minute)
            if when <= now_local:
                raise CronError(f"{when:%d %b %Y %H:%M} has already passed in {tz_name}.")
        else:  # the next time that clock time comes round: today, or tomorrow if it has passed
            when = now_local.replace(hour=hour, minute=minute, second=0, microsecond=0)
            if when <= now_local:
                when += timedelta(days=1)
        return f"{minute} {hour} {when.day} {when.month} *", True
    if key in _DAYS:
        dow = _DAYS[key]
    else:
        parts = [p.strip()[:3] for p in re.split(r"[,\s]+", key) if p.strip()]
        if not parts or any(p not in _DAY_NAMES for p in parts):
            raise CronError("days must be daily, weekdays, weekends, once, or day names like mon,wed,fri.")
        dow = ",".join(str(_DAY_NAMES[p]) for p in parts)
    return f"{minute} {hour} * * {dow}", False


def local_text(dt_utc: datetime | None, tz_name: str, now_utc: datetime | None = None) -> str:
    """'today 16:30 (in 12 min)' / 'Mon 04 Jan 09:00 (in 3 days)' in the owner's time zone."""
    if dt_utc is None:
        return "not scheduled"
    tz = ZoneInfo(tz_name)
    now = now_utc or utcnow()
    local = dt_utc.replace(tzinfo=timezone.utc).astimezone(tz)
    today = now.replace(tzinfo=timezone.utc).astimezone(tz).date()
    day = ("today" if local.date() == today else "tomorrow" if local.date() == today + timedelta(days=1)
           else local.strftime("%a %d %b"))
    mins = max(0, int((dt_utc - now).total_seconds() // 60))
    until = f"{mins} min" if mins < 120 else f"{mins // 60} h" if mins < 48 * 60 else f"{mins // 1440} days"
    return f"{day} {local:%H:%M} (in {until})"


# ---- store --------------------------------------------------------------------------


def _iso(dt: datetime | None) -> str | None:
    return dt.isoformat() + "Z" if dt else None


def schedule_dict(s: Schedule) -> dict:
    return {"scheduleId": s.schedule_id, "title": s.title, "prompt": s.prompt, "cron": s.cron,
            "when": (f"once at {s.cron.split()[1].zfill(2)}:{s.cron.split()[0].zfill(2)}" if s.once
                     else describe(s.cron)), "once": bool(s.once), "timezone": s.timezone, "enabled": s.enabled,
            "nextRunLocal": local_text(s.next_run_at, s.timezone) if s.enabled else "paused",
            "deliverTo": s.deliver_to or "", "sessionId": s.session_id,
            "nextRunAt": _iso(s.next_run_at) if s.enabled else None, "lastRunAt": _iso(s.last_run_at),
            "lastStatus": s.last_status or ""}


class Schedules:
    def __init__(self, timezone_name: str):
        self.tz = timezone_name

    def create(self, title: str, prompt: str, cron: str, session_id: str, deliver_to: str = "",
               once: bool = False) -> dict:
        Cron(cron)  # validate
        deliver_to = deliver_to.strip()
        if deliver_to and not re.fullmatch(r"@[A-Za-z0-9_]{4,}|-?\d+", deliver_to):
            raise CronError("deliver_to must be a Telegram channel like @mychannel or a chat id like -100123...")
        with SessionLocal() as db:
            if len(db.scalars(select(Schedule.id)).all()) >= MAX_SCHEDULES:
                raise CronError(f"There are already {MAX_SCHEDULES} schedules; delete one first.")
            s = Schedule(schedule_id=uuid.uuid4().hex[:8], title=title.strip()[:120] or "Scheduled task",
                         prompt=prompt.strip(), cron=Cron(cron).expr, timezone=self.tz, enabled=True,
                         deliver_to=deliver_to, session_id=session_id, once=once,
                         next_run_at=next_run_utc(cron, self.tz))
            db.add(s)
            db.commit()
            return schedule_dict(s)

    def list(self) -> list[dict]:
        with SessionLocal() as db:
            return [schedule_dict(s) for s in db.scalars(select(Schedule).order_by(Schedule.created_at)).all()]

    def get(self, schedule_id: str) -> dict | None:
        with SessionLocal() as db:
            s = db.scalar(select(Schedule).where(Schedule.schedule_id == schedule_id))
            return schedule_dict(s) if s else None

    def set_enabled(self, schedule_id: str, enabled: bool) -> dict | None:
        with SessionLocal() as db:
            s = db.scalar(select(Schedule).where(Schedule.schedule_id == schedule_id))
            if s is None:
                return None
            s.enabled = enabled
            if enabled:
                s.next_run_at = next_run_utc(s.cron, s.timezone)
            db.commit()
            return schedule_dict(s)

    def delete(self, schedule_id: str) -> bool:
        with SessionLocal() as db:
            s = db.scalar(select(Schedule).where(Schedule.schedule_id == schedule_id))
            if s is None:
                return False
            db.delete(s)
            db.commit()
            return True

    def claim_due(self, now: datetime | None = None) -> list[tuple[dict, bool]]:
        """Advance every due schedule to its next run and return (schedule, run_now) pairs.

        The UPDATE only succeeds if next_run_at is unchanged, so two tickers (the API's loop and the cron
        job) never run the same occurrence twice. Occurrences missed by more than MISSED_GRACE are skipped.
        """
        now = now or utcnow()
        claimed = []
        with SessionLocal() as db:
            due = db.scalars(select(Schedule).where(Schedule.enabled.is_(True), Schedule.next_run_at <= now)).all()
            for s in due:
                scheduled = s.next_run_at  # read before the UPDATE, which refreshes the object
                upcoming = next_run_utc(s.cron, s.timezone, now)
                values = {"next_run_at": upcoming}
                if s.once:  # a one-off is switched off once claimed
                    values["enabled"] = False
                won = db.execute(update(Schedule).where(Schedule.id == s.id, Schedule.next_run_at == scheduled)
                                 .values(**values)).rowcount
                if won:
                    run_now = now - scheduled <= MISSED_GRACE
                    if not run_now:
                        s.last_status = f"skipped a run missed by more than {MISSED_GRACE}"
                    claimed.append((schedule_dict(s), run_now))
            db.commit()
        return claimed

    def record(self, schedule_id: str, status: str) -> None:
        with SessionLocal() as db:
            db.execute(update(Schedule).where(Schedule.schedule_id == schedule_id)
                       .values(last_run_at=utcnow(), last_status=status[:255]))
            db.commit()


def any_due(now: datetime | None = None) -> bool:
    with SessionLocal() as db:
        return db.scalar(select(Schedule.id).where(Schedule.enabled.is_(True),
                                                   Schedule.next_run_at <= (now or utcnow())).limit(1)) is not None


def summary(now: datetime | None = None) -> list[str]:
    """One line per schedule plus the database kind, printed by the cron job."""
    now = now or utcnow()
    with SessionLocal() as db:
        kind = db.get_bind().dialect.name
        rows = db.scalars(select(Schedule).order_by(Schedule.created_at)).all()
    lines = [f"db={kind} now={now.isoformat(timespec='seconds')}Z schedules={len(rows)}"]
    for s in rows:
        lines.append(f"  [{s.schedule_id}] {s.title!r} cron={s.cron!r} tz={s.timezone} enabled={s.enabled} "
                     f"next={_iso(s.next_run_at)} last_run={_iso(s.last_run_at)} status={s.last_status!r} "
                     f"to={s.deliver_to or 'owner'}")
    return lines
