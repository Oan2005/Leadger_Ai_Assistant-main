"""When scheduled emails are due, in the company's own time zone.

The weekly report goes out on the company's report day at 08:00 local time and covers the seven
days before that day (Monday to Sunday when it goes out on Mondays). Review reminders go out at
08:00 local time on any day a document needs one.

The scheduler checks every few minutes, so "due" means: the most recent send time has passed, and
not by too long. A server that was off through a whole send window skips it rather than sending a
stale report days later.
"""
import calendar
from datetime import date, datetime, time, timedelta, timezone
from functools import lru_cache
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError, available_timezones

SEND_HOUR = 8
# How late a weekly report may still go out (server down or restarting at 08:00, say).
WEEKLY_GRACE = timedelta(hours=48)
REPORT_DAYS = 7


@lru_cache(maxsize=1)
def known_timezones() -> frozenset[str]:
    return frozenset(available_timezones()) | {"UTC"}


def is_known_timezone(name: str) -> bool:
    return name in known_timezones()


def zone(name: str | None) -> ZoneInfo | timezone:
    """The company's time zone; UTC when it has none (or an unknown one)."""
    if name:
        try:
            return ZoneInfo(name)
        except (ZoneInfoNotFoundError, ValueError):
            pass
    return timezone.utc


def _at_send_hour(day: date, tz) -> datetime:
    return datetime.combine(day, time(SEND_HOUR), tzinfo=tz)


def last_weekly_send(now: datetime, tz, report_day: int) -> datetime:
    """The most recent report time at or before ``now`` (report_day is ISO: 1 = Monday)."""
    local = now.astimezone(tz)
    day = local.date() - timedelta(days=(local.isoweekday() - report_day) % 7)
    moment = _at_send_hour(day, tz)
    return moment if moment <= now else _at_send_hour(day - timedelta(days=7), tz)


def next_weekly_send(now: datetime, tz, report_day: int) -> datetime:
    return _at_send_hour(last_weekly_send(now, tz, report_day).date() + timedelta(days=7), tz)


def weekly_report_due(now: datetime, tz, report_day: int) -> date | None:
    """The local date of the report that should go out now, or None between report times."""
    moment = last_weekly_send(now, tz, report_day)
    return moment.date() if now - moment < WEEKLY_GRACE else None


def reminder_day(now: datetime, tz) -> date:
    """The local date of the most recent 08:00: reminders found then go out once that day."""
    local = now.astimezone(tz)
    return local.date() if local.time() >= time(SEND_HOUR) else local.date() - timedelta(days=1)


def local_today(now: datetime, tz) -> date:
    return now.astimezone(tz).date()


def report_period(send_day: date, tz) -> tuple[datetime, datetime]:
    """The report sent on ``send_day`` covers the REPORT_DAYS local days before it: [start, end)."""
    end = datetime.combine(send_day, time(0), tzinfo=tz)
    start = datetime.combine(send_day - timedelta(days=REPORT_DAYS), time(0), tzinfo=tz)
    return start, end


def add_months(day: date, months: int) -> date:
    """``day`` moved by whole months, clamped to the month's last day (Jan 31 + 1 month = Feb 28)."""
    year, month = divmod(day.month - 1 + months, 12)
    year += day.year
    month += 1
    return date(year, month, min(day.day, calendar.monthrange(year, month)[1]))
