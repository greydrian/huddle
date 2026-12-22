"""The wall (spec 13): the Today and Week ahead widgets, the calendar over the
wall, the sky and its Admin switch, and migration 16's layout."""

import re
import sqlite3
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pytest

from app import appearance, database, google_calendar, migrations
from app.routers import admin
from app.security import create_session_token
from app.services import calendar_view, layout, sky, week_ahead
from tests.test_banners import CAL, OTHER_CAL, TZ
from tests.test_next_up import DAY, calendars, timed  # noqa: F401 (calendars is a fixture)

WALL_CSS = Path(database.__file__).parent / "static" / "css" / "wall.css"


def at(clock, day):
    return datetime.combine(day, time.fromisoformat(clock), tzinfo=TZ)


def spanning(summary, event_id, first, last):
    """All-day, first to last inclusive (Google's end date is exclusive)."""
    end = (last + timedelta(days=1)).isoformat()
    return {"id": event_id, "summary": summary, "start": {"date": first.isoformat()}, "end": {"date": end}}


async def today(db, clock):
    return (await week_ahead.today_context(db, at(clock, DAY)))["wall_today"]


def rows(shown):
    return [(e["time"], e["title"], e["when"], e["past"]) for e in shown["events"]]


# --- Today ------------------------------------------------------------------------------


async def test_today_says_how_long_until_each_event_and_whose_it_is(db, calendars):  # noqa: F811
    await calendars(
        {
            CAL["id"]: [
                timed("Riley: Swimming", "17:30", "a", end="18:15"),
                timed("Mum: Dentist", "09:00", "b", end="09:30"),
                timed("Choir", "15:30", "c", end="16:30"),
                spanning("Bins out", "d", DAY, DAY),
                timed("Dad: Football", "10:00", "e", day=DAY + timedelta(days=1)),
            ],
            OTHER_CAL["id"]: [],
        }
    )
    shown = await today(db, "16:00")
    assert rows(shown) == [
        ("All day", "Bins out", "", False),
        ("09:00", "Dentist", "finished", True),
        ("15:30", "Choir", "until 16:30", False),
        ("17:30", "Swimming", "in 1 h 30 min", False),
    ]
    assert [[o["name"] for o in e["owners"]] for e in shown["events"]] == [[], ["Mum"], [], ["Riley"]]
    assert shown["finished"] == 0 and not shown["loading"] and shown["updated"] is None


async def test_a_full_day_folds_the_finished_events_into_a_count(db, calendars):  # noqa: F811
    await calendars({CAL["id"]: [timed(f"Club {h}", f"{h:02d}:00", f"c{h}", end=f"{h:02d}:45") for h in range(9, 15)]})
    shown = await today(db, "12:50")
    assert [e["title"] for e in shown["events"]] == ["Club 13", "Club 14"]
    assert shown["finished"] == 4


async def test_an_event_from_last_night_is_on_now(db, calendars):  # noqa: F811
    raw = timed("Night shift", "22:00", "n", day=DAY - timedelta(days=1))
    raw["end"] = {"dateTime": f"{DAY.isoformat()}T06:00:00+01:00"}
    await calendars({CAL["id"]: [raw]})
    assert rows(await today(db, "05:00")) == [("Now", "Night shift", "until 06:00", False)]


@pytest.mark.parametrize(
    "now, end, words",
    [
        ("12:00", "2026-10-07T17:00", "until Wed 17:00"),
        ("20:00", "2026-10-06T17:00", "until Tue 17:00"),
        ("22:00", "2026-10-06T07:00", "until 07:00"),
        ("12:00", "2026-10-05T17:00", "until 17:00"),
    ],
)
async def test_an_end_on_a_later_day_says_which(db, calendars, now, end, words):  # noqa: F811
    raw = timed("Camp", "09:00", "camp")
    raw["end"] = {"dateTime": f"{end}:00+01:00"}
    await calendars({CAL["id"]: [raw]})
    assert (await today(db, now))["events"][0]["when"] == words


async def test_today_without_a_calendar_points_to_admin(db, client):
    assert (await week_ahead.today_context(db))["wall_today"] is None
    html = (await client.get("/widgets/today")).text
    assert "Not connected yet" in html and 'href="/admin?tab=google#google"' in html


async def test_today_says_when_calendars_are_still_loading_or_old(db, calendars, monkeypatch):  # noqa: F811
    assert (await today(db, "09:00"))["loading"] is True  # connected, nothing saved yet
    await calendars({CAL["id"]: [], OTHER_CAL["id"]: []})
    now = datetime.now(TZ)
    fresh = (await week_ahead.today_context(db, now.replace(year=2026, month=10, day=5)))["wall_today"]
    assert fresh["loading"] is False
    stored = datetime(2026, 10, 5, 6, 0, tzinfo=timezone.utc)
    await db.execute("UPDATE calendar_cache SET fetched_at = ?", (stored.isoformat(),))
    await db.commit()
    assert (await today(db, "07:20"))["updated"] is None  # 20 minutes old
    assert (await today(db, "09:00"))["updated"] == "07:00"
    ahead = await week_ahead.ahead_context(db, at("09:00", DAY))
    assert ahead["wall_ahead"] == {"loading": False, "updated": "07:00"}


async def test_titles_and_names_are_escaped(db, client, calendars, monkeypatch):  # noqa: F811
    await calendars({CAL["id"]: [timed('<img src=x>"', "17:30", "a", end="18:15")]})
    monkeypatch.setattr(week_ahead, "_clock", lambda tz: at("16:00", DAY))
    html = (await client.get("/widgets/today")).text
    assert "<img src=x>" not in html and "&lt;img src=x&gt;" in html


# --- Week ahead -------------------------------------------------------------------------


async def test_week_ahead_has_the_next_six_days_with_events_on_each(db, calendars):  # noqa: F811
    tomorrow = DAY + timedelta(days=1)
    await calendars(
        {
            CAL["id"]: [
                timed("Today's", "10:00", "x"),
                *[timed(f"Club {h}", f"{h}:00", f"c{h}", end=f"{h}:45", day=tomorrow) for h in (10, 11, 12)],
                spanning("Mum: Trip", "t", DAY + timedelta(days=2), DAY + timedelta(days=3)),
                timed("Too far", "10:00", "y", day=DAY + timedelta(days=7)),
            ]
        }
    )
    days = (await week_ahead.ahead_context(db, at("16:00", DAY)))["wall_days"]
    assert [d["date"] for d in days] == [(DAY + timedelta(days=n)).isoformat() for n in range(1, 7)]
    assert (days[0]["weekday"], days[0]["day"], days[0]["label"]) == ("Tue", 6, "Tuesday 6 October")
    assert [(e["time"], e["title"]) for e in days[0]["events"]] == [("10:00", "Club 10"), ("11:00", "Club 11")]
    assert days[0]["more"] == 1
    for day in days[1:3]:  # on both of its days
        assert [(e["time"], e["title"], e["owners"][0]["name"]) for e in day["events"]] == [("All day", "Trip", "Mum")]
    assert all(not d["events"] and not d["more"] for d in days[3:])


async def test_week_ahead_shows_the_schools_dates(db, calendars):  # noqa: F811
    first, last = DAY + timedelta(days=2), DAY + timedelta(days=3)
    school_id = (await (await db.execute("SELECT id FROM schools LIMIT 1")).fetchone())[0]
    await db.execute(
        "INSERT INTO school_periods (school_id, kind, label, start_date, end_date) VALUES (?, 'closure', ?, ?, ?)",
        (school_id, "Polling day", first.isoformat(), last.isoformat()),
    )
    await db.commit()
    await calendars({CAL["id"]: []})
    days = (await week_ahead.ahead_context(db, at("16:00", DAY)))["wall_days"]
    assert [[(e["school"], e["time"]) for e in d["events"]] for d in days[:4]] == [
        [],
        [(True, "All day")],
        [(True, "All day")],
        [],
    ]


async def test_week_ahead_uses_the_saved_forecast_only(db, client, calendars, monkeypatch):  # noqa: F811
    async def saved(_db):
        return {"2026-10-06": {"category": "rain", "condition": "Rain", "high": 12, "low": 7}}

    await calendars({CAL["id"]: []})
    monkeypatch.setattr(week_ahead.weather, "cached_days", saved)
    monkeypatch.setattr(week_ahead, "_clock", lambda tz: at("16:00", DAY))
    html = (await client.get("/widgets/week-ahead")).text  # no google fixture: a request would fail
    assert html.count("wk-icon-rain") == 1 and "Tuesday 6 October, Rain, high 12°, low 7°" in html


async def test_cached_days_without_a_location_or_forecast_is_empty(db):
    assert await week_ahead.weather.cached_days(db) == {}


def test_the_saved_calendars_cover_the_week_ahead_with_days_to_spare():
    # 31 May 2026 is a Sunday: the month's grid ends that night.
    start, end = google_calendar._refresh_span(datetime(2026, 5, 31, 23, 58, tzinfo=TZ))
    assert end - date(2026, 5, 31) >= timedelta(days=week_ahead.DAYS_AHEAD + 2)


# --- The calendar over the wall -----------------------------------------------------------


async def test_overlay_opens_the_month_or_one_day(client):
    month = (await client.get("/widgets/calendar/overlay")).text
    assert 'class="cal-overlay"' in month and 'id="widget-calendar"' in month
    assert f'data-autoclose="{calendar_view.IDLE_SECONDS}"' in month
    assert (await client.get("/widgets/calendar/overlay?date=2026-10-06")).status_code == 200
    assert (await client.get("/widgets/calendar/overlay?date=nonsense")).status_code == 400


async def test_a_calendar_that_fails_can_still_be_closed(client, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("app.services.calendar_view.widget_context", broken)
    html = (await client.get("/widgets/calendar/overlay")).text
    assert "data-broken" in html and "cal-overlay-close" in html


async def test_a_sky_that_fails_leaves_the_clock_and_the_wall(client, monkeypatch):
    async def broken(db):
        raise RuntimeError("boom")

    monkeypatch.setattr(sky, "context", broken)
    monkeypatch.setattr(sky, "_clock", lambda tz: at("12:34", DAY))
    page = await client.get("/")
    assert page.status_code == 200 and ">12:34</span>" in page.text and 'id="widget-tasks"' in page.text
    assert 'data-scene="partly"' in (await client.get("/wall-weather")).text


async def test_month_button_only_when_the_calendar_is_not_on_the_wall(db, client):
    assert 'class="wall-month"' in (await client.get("/")).text
    await db.execute("UPDATE layout_state SET is_visible = 1 WHERE widget_id = 'calendar'")
    await db.commit()
    html = (await client.get("/")).text
    assert 'class="wall-month"' not in html and html.count('id="widget-calendar"') == 1


# --- The sky ----------------------------------------------------------------------------


SUN = appearance.SunNight(sunrise=at("07:00", DAY), sunset=at("18:30", DAY))


@pytest.mark.parametrize(
    "clock, light, position",
    [("06:59", "day", 0), ("07:00", "golden", 0), ("07:45", "day", 7), ("12:45", "day", 50), ("17:45", "golden", 93)],
)
def test_light_and_sun_follow_sunrise_and_sunset(clock, light, position):
    now = at(clock, DAY)
    assert (sky.light_at(now, SUN), sky.sun_position(now, SUN)) == (light, position)


async def test_without_a_location_the_sky_is_plain_and_offers_to_set_one(db, client):
    assert (await sky.context(db, at("09:05", DAY)))["sky"]["seconds"] == 9 * 3600 + 5 * 60
    html = (await client.get("/wall-weather")).text
    assert f'data-scene="{sky.DEFAULT_SCENE}"' in html and 'href="/admin?tab=display#weather"' in html


async def test_every_weather_category_has_a_sky_and_an_icon(monkeypatch, db, client):
    css = WALL_CSS.read_text(encoding="utf-8")
    for category in week_ahead.weather.CONDITION_LABELS:
        assert category == "clear" or f':root[data-sky="{category}"] {{' in css, category

        async def now(_db, category=category):
            day = {"high": 9, "low": 2, "date": DAY, "category": category}
            return {"temperature": 7, "category": category, "condition": "X", "today": day, "stale": False}

        monkeypatch.setattr(sky.weather, "get_weather", now)
        html = (await client.get("/wall-weather")).text
        assert f'data-scene="{category}"' in html and "7°" in html


async def test_a_slow_forecast_does_not_put_the_clock_back(db, monkeypatch):
    clock = {"now": at("11:59", DAY)}

    async def slow(_db):
        clock["now"] = at("12:00", DAY)

    monkeypatch.setattr(sky.weather, "get_weather", slow)
    monkeypatch.setattr(sky, "_clock", lambda tz: clock["now"])
    assert (await sky.context(db))["sky"]["time"] == "12:00"


async def test_admin_switch_stops_the_moving_sky(db, client):
    assert 'data-motion="on"' in (await client.get("/")).text
    assert (await client.post("/admin/sky", data={})).status_code in (303, 401)
    assert await sky.motion_enabled(db)  # not without the PIN
    client.cookies.set(admin.SESSION_COOKIE, create_session_token())
    await client.post("/admin/sky", data={})
    assert 'data-motion="off"' in (await client.get("/wall-weather")).text
    await client.post("/admin/sky", data={"motion": "true"})
    assert 'data-motion="on"' in (await client.get("/wall-weather")).text


def _luminance(colour: str) -> float:
    channels = [int(colour[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    r, g, b = (c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in channels)
    return 0.2126 * r + 0.7152 * g + 0.0722 * b


def test_the_top_bars_text_is_readable_on_every_sky():
    css = WALL_CSS.read_text(encoding="utf-8")
    skies = re.findall(r"--sky-1: (#\w{6}); --sky-2: (#\w{6});", css)
    assert len(skies) == 9  # seven kinds of weather, golden light and night
    for pair in skies:
        for colour in pair:  # night's cream text is on far darker colours than white's 4.5 needs
            assert 1.05 / (_luminance(colour) + 0.05) >= 4.5, colour


# --- Migration 16 -----------------------------------------------------------------------


async def _upgrade(tmp_path, monkeypatch, *sql):
    path = tmp_path / "upgrade.db"
    monkeypatch.setattr(database, "DB_PATH", path)
    with monkeypatch.context() as m:
        m.setattr(migrations, "MIGRATIONS", [x for x in migrations.MIGRATIONS if x.version < 16])
        m.setattr(database, "DEFAULT_LAYOUT", [r for r in migrations.BASELINE_LAYOUT if r[0] != "photos"])
        await database.init_db()
    with sqlite3.connect(path) as conn:
        for statement in sql:
            conn.execute(statement)
    await database.init_db()
    with sqlite3.connect(path) as conn:
        conn.row_factory = sqlite3.Row
        return {r["widget_id"]: dict(r) for r in conn.execute("SELECT * FROM layout_state")}


async def test_migration_16_lays_the_wall_out_week_first(tmp_path, monkeypatch):
    saved = await _upgrade(
        tmp_path,
        monkeypatch,
        "UPDATE layout_state SET grid_x = 6, grid_y = 20, school_days_only = 1 WHERE widget_id = 'homework'",
        "UPDATE layout_state SET is_visible = 0, hide_moves = '{}' WHERE widget_id = 'meals'",
    )
    boxes = {w: (r["grid_x"], r["grid_y"], r["grid_w"], r["grid_h"]) for w, r in saved.items()}
    # The same as a fresh install's, whichever way a database got here.
    assert boxes == {w: tuple(box) for w, *box in database.DEFAULT_LAYOUT}
    hidden = {w for w, r in saved.items() if not r["is_visible"]}
    assert hidden == {"calendar", "weather", "meals"}  # meals: the family's own choice
    assert saved["homework"]["school_days_only"] == 1
    assert all(r["hide_moves"] is None for r in saved.values())


async def test_the_default_layout_never_overlaps(db):
    boxes = [tuple(box) for _, *box in database.DEFAULT_LAYOUT]
    assert not [(a, b) for i, a in enumerate(boxes) for b in boxes[i + 1 :] if layout._overlaps(a, b)]
