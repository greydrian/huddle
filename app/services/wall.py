"""
Is the wall itself still there? The dashboard page checks in with every
/api/rev poll (every 30 s while its screen is on) and reports script errors
(static/js/wall.js). Admin → System shows both, and /health carries a summary.

A browser is known by a random id it keeps in its own storage, not by
address: behind Docker every device can look like the same one. The wall is
the browser running Fully Kiosk when there is one, so the dashboard open on a
laptop doesn't hide a stopped tablet.

All of it is in memory (single uvicorn process) and starts empty after a
restart: a check-in twice a minute isn't worth a database write. What a page
sends is untrusted text (the routes are PIN-free): it's trimmed, capped and
shown only in Admin, never logged.
"""

import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

# Ten missed polls: a reload, a deploy or a Wi-Fi blip doesn't count.
QUIET_AFTER_SECONDS = 5 * 60
MAX_SCREENS = 10
MAX_ERRORS = 20
MAX_MESSAGE = 200
RECENT_ERROR_SECONDS = 3600
SCREEN_ID = re.compile(r"[a-z0-9]{8,32}")


@dataclass
class Screen:
    label: str
    fully: bool
    seen: float  # _clock()


@dataclass
class PageError:
    screen: str
    message: str
    where: str
    count: int = 1
    seen: float = 0.0
    at: datetime = field(default_factory=lambda: datetime.now(UTC))


_screens: dict[str, Screen] = {}
_errors: deque[PageError] = deque(maxlen=MAX_ERRORS)
_started = datetime.now(UTC)


def _clock() -> float:
    """Elapsed time (tests move it): unlike the date, it never jumps."""
    return time.monotonic()


def reset() -> None:
    _screens.clear()
    _errors.clear()


def device_label(user_agent: str) -> str:
    """'Android tablet', 'iPhone', 'Windows computer': enough to tell them apart."""
    ua = user_agent.lower()
    if "android" in ua:
        return "Android phone" if "mobile" in ua else "Android tablet"
    for needle, label in (
        ("iphone", "iPhone"),
        ("ipad", "iPad"),
        ("windows", "Windows computer"),
        ("macintosh", "Mac"),
        ("linux", "Linux computer"),
    ):
        if needle in ua:
            return label
    return "Unknown device"


def check_in(screen_id: str | None, user_agent: str = "", fully: bool = False) -> None:
    """A dashboard page polled. Anything without a valid id isn't one."""
    if not screen_id or not SCREEN_ID.fullmatch(screen_id):
        return
    _screens[screen_id] = Screen(device_label(user_agent), fully, _clock())
    while len(_screens) > MAX_SCREENS:
        # The longest unseen goes, but a wall only once there's nothing else.
        del _screens[min(_screens, key=lambda key: (_screens[key].fully, _screens[key].seen))]


def _clean(text: str) -> str:
    return " ".join("".join(c if c.isprintable() else " " for c in text).split())[:MAX_MESSAGE]


def _where(source: str, line: int) -> str:
    """'/static/js/fresh.js:12': the path only, no host or query."""
    try:
        path = urlsplit(source).path
    except ValueError:
        path = ""
    path = _clean(path)
    return f"{path}:{line}" if path and line > 0 else path


def record_error(screen_id: str, message: str, source: str = "", line: int = 0) -> None:
    screen = _screens.get(screen_id)
    label = screen.label if screen else "A screen"
    message, where = _clean(message) or "Unknown error", _where(source, line)
    for error in _errors:
        if (error.screen, error.message, error.where) == (label, message, where):
            error.count += 1
            error.seen, error.at = _clock(), datetime.now(UTC)
            return
    _errors.append(PageError(label, message, where, seen=_clock()))


def ago(seconds: float) -> str:
    seconds = int(seconds)
    if seconds < 60:
        return "just now" if seconds < 5 else f"{seconds} seconds ago"
    for size, unit in ((86400, "day"), (3600, "hour"), (60, "minute")):
        if seconds >= size:
            count = seconds // size
            return f"{count} {unit}{'' if count == 1 else 's'} ago"
    return ""


def _wall() -> Screen | None:
    """The newest check-in from a Fully Kiosk browser, else from any."""
    candidates = [s for s in _screens.values() if s.fully] or list(_screens.values())
    return max(candidates, key=lambda s: s.seen, default=None)


def health_summary() -> dict:
    """For /health: numbers only, and never a reason to answer anything but
    200 (the screen is off overnight on purpose)."""
    now, wall = _clock(), _wall()
    return {
        "last_seen_seconds": int(now - wall.seen) if wall else None,
        "page_errors_last_hour": sum(e.count for e in _errors if now - e.seen < RECENT_ERROR_SECONDS),
    }


def summary(tz) -> dict:
    """For Admin → System. Screens newest first, then errors newest first."""
    now, wall = _clock(), _wall()
    return {
        "since": _started.astimezone(tz),
        "quiet": wall is not None and now - wall.seen >= QUIET_AFTER_SECONDS,
        "seen": ago(now - wall.seen) if wall else None,
        "screens": [
            {"label": s.label, "fully": s.fully, "seen": ago(now - s.seen)}
            for s in sorted(_screens.values(), key=lambda s: s.seen, reverse=True)
        ],
        "errors": [
            {"screen": e.screen, "message": e.message, "where": e.where, "count": e.count, "at": e.at.astimezone(tz)}
            for e in sorted(_errors, key=lambda e: e.seen, reverse=True)
        ],
    }
