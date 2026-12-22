"""
The "Today" and "Week ahead" widgets (spec 13): what's on today, each event
with whose it is and how long until it, and a column for each of the next
six days with that day's forecast.

Everything comes from what's already saved, never from a request: events
from calendar_cache (google_calendar.cached_range; the scheduler refreshes
it every 5 minutes, and right after an event is added on the wall), the
school's term dates, and the saved forecast. So both widgets are cheap
enough for /api/rev to load every 30 seconds, and work offline. The full
calendar (month, week, agenda, "+ Add") opens over the wall from either
widget or the top bar's Month button (/widgets/calendar/overlay).

Whose event it is follows the calendar's person filter
(calendar_view.event_owners), as in the "next up" strip.
"""

from datetime import date, datetime, timedelta

from app import avatars, google_calendar
from app.database import family_timezone
from app.services import calendar_prefs, people, weather
from app.services.calendar_view import event_owners
from app.services.next_up import in_words

DAYS_AHEAD = 6
# Today: with more events than this, the finished ones fold into a count.
MAX_TODAY = 4
# A day column: this many events, then "+N more".
MAX_DAY = 2
# Saved events older than this say when they're from. The refresh job runs
# every 5 minutes, so a copy this old means Google hasn't answered for a while.
STALE_AFTER = timedelta(minutes=30)


def _clock(tz) -> datetime:
    """The family-timezone wall clock (tests freeze it)."""
    return datetime.now(tz)


def _moment(value: str | None) -> datetime | None:
    """A cached event's start or end, with Google's own offset."""
    try:
        moment = datetime.fromisoformat(value) if value else None
    except TypeError, ValueError:
        return None
    return moment if moment is not None and moment.tzinfo is not None else None


async def _profiles(db) -> list[dict]:
    rows = await (
        await db.execute(f"SELECT id, name, colour_hex, {avatars.COLUMNS} FROM profiles ORDER BY sort_order")
    ).fetchall()
    return [avatars.attach(dict(r)) for r in rows]


class _People:
    """Whose an event is, and its title without the "Name:" in front."""

    def __init__(self, profiles: list[dict], links: dict):
        self.profiles = profiles
        self.links = links

    def of(self, event: dict) -> dict:
        if event.get("school"):
            return {"title": event["title"], "owners": [], "school": True}
        owners = event_owners(event, self.links, self.profiles)
        _, title = people.split_person(event.get("title") or "(untitled)", self.profiles)
        return {
            "title": title,
            "owners": [
                {"name": p["name"], "colour": p["colour_hex"], "avatar": p["avatar"]}
                for p in self.profiles
                if owners is not None and p["id"] in owners
            ],
            "school": False,
        }


async def _load(db, now: datetime, start: date, end: date) -> dict | None:
    """The saved events and term dates for [start, end), or None when no
    calendar is connected."""
    saved = await google_calendar.cached_range(db, start, end)
    if saved is None:
        return None
    school, markers = await google_calendar.school_periods(db, start, end - timedelta(days=1))
    return {
        **saved,
        "school": school,
        "markers": markers,
        "people": _People(await _profiles(db), await calendar_prefs.get_people_links(db)),
    }


def _until(end: datetime, today: date) -> str:
    """ "until 18:30", with the day when that isn't obvious: "until Sun 17:00".
    A night shift's "until 07:00" is plainly tomorrow morning."""
    tomorrow_morning = end.date() == today + timedelta(days=1) and end.hour < 12
    if end.date() > today and not tomorrow_morning:
        return f"until {end:%a %H:%M}"
    return f"until {end:%H:%M}"


def _today_event(event: dict, now: datetime) -> dict:
    """How one of today's events reads now: its time, and "in 40 min",
    "until 18:30" or "finished"."""
    start, end = _moment(event.get("sort_key")), _moment(event.get("end_key"))
    if event.get("all_day") or event.get("school") or start is None:
        return {"time": "All day", "when": "", "past": False}
    past = end is not None and end <= now and end > start
    if event["date"] < now.date().isoformat():
        label = "Now"  # started before today
    else:
        label = start.strftime("%H:%M")  # Google's own offset, never the container's clock
    if past:
        when = "finished"
    elif start > now:
        when = in_words(max(1, -int((now - start).total_seconds() // 60)))
    elif end is not None and end > start:
        when = _until(end, now.date())
    else:
        when = "now" if now - start < timedelta(hours=1) else "finished"
        past = when == "finished"
    return {"time": label, "when": when, "past": past}


def _freshness(loaded: dict, now: datetime) -> dict:
    """What a card says about its saved events: some still to come, or old."""
    oldest = loaded["oldest"]
    old = oldest is not None and now - oldest > STALE_AFTER
    return {
        "loading": loaded["missing"] > 0,
        "updated": google_calendar.updated_label(oldest, now) if old else None,
    }


async def today_context(db, now: datetime | None = None) -> dict:
    """widgets/today.html: {"wall_today": None (no calendar) or {"date",
    "events", "finished" (how many are folded away), "loading", "updated"}}."""
    now = now or _clock(await family_timezone(db))
    today = now.date()
    loaded = await _load(db, now, today, today + timedelta(days=1))
    if loaded is None:
        return {"wall_today": None}
    events = [
        {**loaded["people"].of(e), **_today_event(e, now)}
        for e in google_calendar.on_day(today, loaded["events"], loaded["school"], loaded["markers"])
    ]
    finished = 0
    if len(events) > MAX_TODAY:
        kept = [e for e in events if not e["past"]]
        finished = len(events) - len(kept)
        events = kept
    return {
        "wall_today": {
            "date": today.isoformat(),
            "events": events,
            "finished": finished,
            **_freshness(loaded, now),
        }
    }


async def ahead_context(db, now: datetime | None = None) -> dict:
    """widgets/week_ahead.html: {"wall_days": a column per day after today:
    {"date", "label", "weekday", "day", "forecast", "events", "more"}, "wall_ahead": {"loading", "updated"} or
    None (no calendar)}."""
    now = now or _clock(await family_timezone(db))
    first = now.date() + timedelta(days=1)
    loaded = await _load(db, now, first, first + timedelta(days=DAYS_AHEAD))
    forecast = await weather.cached_days(db)
    days = []
    for offset in range(DAYS_AHEAD):
        day = first + timedelta(days=offset)
        iso = day.isoformat()
        events = []
        if loaded is not None:
            for event in google_calendar.on_day(day, loaded["events"], loaded["school"], loaded["markers"]):
                start = _moment(event.get("sort_key"))
                timed = not event.get("all_day") and start is not None and event["date"] == iso
                events.append({**loaded["people"].of(event), "time": f"{start:%H:%M}" if timed else "All day"})
        shown = events[:MAX_DAY]
        days.append(
            {
                "date": iso,
                "label": f"{day:%A} {day.day} {day:%B}",
                "weekday": f"{day:%a}",
                "day": day.day,
                "forecast": forecast.get(iso),
                "events": shown,
                "more": len(events) - len(shown),
            }
        )
    return {"wall_days": days, "wall_ahead": _freshness(loaded, now) if loaded else None}
