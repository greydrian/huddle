"""
The wall's top bar weather and the sky behind the dashboard (spec 13).

The page has one sky (dashboard.html's .sky, wall.css) with every scene in
it; which one shows is a few attributes on <html>, set by static/js/wall-view.js
from this fragment (_wall_weather.html), which re-fetches itself every two
minutes. The same fragment carries the family's time, so the clock never
depends on the tablet's own clock or timezone.

- `scene` is the weather widget's category (clear, partly, cloudy, fog,
  rain, snow, thunder); without a forecast it's "partly", a plain sky.
- `light` is "golden" for GOLDEN after sunrise and before sunset, else
  "day". Night isn't decided here: the sky is a night sky whenever the wall
  is in its night colours (<html data-mode>, app/appearance.py), so the
  two can never disagree.
- `sun` is how far the sun is across the sky (0 to 100), for its position.
"""

from datetime import datetime, timedelta

from app import appearance
from app.database import family_timezone, get_setting, set_setting
from app.services import weather

MOTION_SETTING = "sky_motion"  # "1" (default) or "0": Admin → Display → Appearance
DEFAULT_SCENE = "partly"
GOLDEN = timedelta(minutes=45)


async def motion_enabled(db) -> bool:
    return await get_setting(db, MOTION_SETTING, "1") != "0"


async def set_motion(db, enabled: bool) -> None:
    await set_setting(db, MOTION_SETTING, "1" if enabled else "0")
    await db.commit()


def light_at(now: datetime, sun: appearance.SunNight | None) -> str:
    if sun is None:
        return "day"
    if sun.sunrise <= now < sun.sunrise + GOLDEN or sun.sunset - GOLDEN <= now < sun.sunset:
        return "golden"
    return "day"


def sun_position(now: datetime, sun: appearance.SunNight | None) -> int:
    """0 at sunrise, 100 at sunset; the middle without sun times."""
    if sun is None:
        return 50
    across = (now - sun.sunrise) / (sun.sunset - sun.sunrise)
    return round(100 * min(1.0, max(0.0, across)))


def _clock(tz) -> datetime:
    """The family-timezone wall clock (tests freeze it)."""
    return datetime.now(tz)


def _sky(now: datetime, current: dict | None, sun: appearance.SunNight | None, *, motion: bool) -> dict:
    usable = current is not None and not current.get("unavailable")
    return {
        "weather": current,
        "usable": usable,
        "scene": current["category"] if current and usable else DEFAULT_SCENE,
        "light": light_at(now, sun),
        "sun": sun_position(now, sun),
        "seconds": now.hour * 3600 + now.minute * 60 + now.second,
        "time": f"{now:%H:%M}",
        "motion": motion,
    }


async def fallback(db) -> dict:
    """A plain sky and the family's clock, when `context` can't be loaded."""
    now = _clock(await family_timezone(db))
    return {"sky": _sky(now, {"unavailable": True}, None, motion=True)}


async def context(db, now: datetime | None = None) -> dict:
    # May fetch the forecast (weather.get_weather has its own cache, short
    # deadline and back-off), which also keeps the saved copy fresh for the
    # week ahead, the idle screen and night mode.
    current = await weather.get_weather(db)
    # Read after the forecast: a slow answer mustn't put the wall's clock back.
    now = now or _clock(await family_timezone(db))
    sun, _reason = await appearance.sun_night(db, now)
    return {"sky": _sky(now, current, sun, motion=await motion_enabled(db))}
