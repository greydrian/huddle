"""The wall's check-ins and page errors (app/services/wall.py)."""

import logging

import pytest

from app import security
from app.auth import SESSION_COOKIE
from app.services import wall

TABLET = "Mozilla/5.0 (Linux; Android 15; SM-X210) AppleWebKit/537.36 Chrome/140 Safari/537.36"
LAPTOP = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) Chrome/140 Safari/537.36"
WALL_ID, LAPTOP_ID = "wall00000001", "laptop000001"


@pytest.fixture(autouse=True)
def clock(monkeypatch):
    wall.reset()
    now = [1000.0]
    monkeypatch.setattr(wall, "_clock", lambda: now[0])
    yield now
    wall.reset()


@pytest.fixture
def admin(client):
    client.cookies.set(SESSION_COOKIE, security.create_session_token(0))
    return client


async def _poll(client, screen, agent, fully=False):
    headers = {"X-Huddle-Screen": screen, "User-Agent": agent, **({"X-Huddle-Fully": "1"} if fully else {})}
    assert (await client.get("/api/rev", headers=headers)).status_code == 200


async def _health(client):
    return (await client.get("/health")).json()["wall"]


async def test_nothing_seen_yet(admin):
    assert await _health(admin) == {"last_seen_seconds": None, "page_errors_last_hour": 0}
    assert "No screen has checked in" in (await admin.get("/admin?tab=system")).text


async def test_a_poll_is_a_check_in_and_silence_shows(admin, clock):
    await _poll(admin, WALL_ID, TABLET, fully=True)
    clock[0] += 20
    assert (await _health(admin))["last_seen_seconds"] == 20
    page = (await admin.get("/admin?tab=system")).text
    assert "20 seconds ago" in page and "check the tablet" not in page

    clock[0] += 3 * 3600
    response = await admin.get("/health")
    assert response.status_code == 200  # a screen that's off never makes the app unhealthy
    page = (await admin.get("/admin?tab=system")).text
    assert "3 hours ago" in page and "check the tablet" in page


async def test_a_laptop_does_not_hide_a_stopped_tablet(client, clock):
    await _poll(client, WALL_ID, TABLET, fully=True)
    clock[0] += 600
    await _poll(client, LAPTOP_ID, LAPTOP)
    assert (await _health(client))["last_seen_seconds"] == 600


async def test_without_fully_any_dashboard_counts(client, clock):
    await _poll(client, LAPTOP_ID, LAPTOP)
    clock[0] += 5
    assert (await _health(client))["last_seen_seconds"] == 5


async def test_polls_without_a_valid_id_are_ignored(client):
    await client.get("/api/rev")
    await client.get("/api/rev", headers={"X-Huddle-Screen": "<script>"})
    assert (await _health(client))["last_seen_seconds"] is None


async def test_the_list_of_screens_is_capped_and_keeps_the_wall(client, clock):
    await _poll(client, WALL_ID, TABLET, fully=True)
    for n in range(wall.MAX_SCREENS + 5):
        clock[0] += 1
        wall.check_in(f"visitor{n:05d}", LAPTOP)
    assert len(wall._screens) == wall.MAX_SCREENS
    assert WALL_ID in wall._screens


async def test_page_errors_reach_admin_escaped_and_counted_but_not_the_log(admin, clock, caplog):
    caplog.set_level(logging.DEBUG)
    await _poll(admin, WALL_ID, TABLET, fully=True)
    report = {
        "screen": WALL_ID,
        "message": "<b>boom</b>\nsecond line",
        "source": "http://wall:8000/static/js/x.js?token=abc",
        "line": 12,
    }
    for _ in range(2):
        assert (await admin.post("/api/wall/error", json=report)).status_code == 204
    page = (await admin.get("/admin?tab=system")).text
    assert "&lt;b&gt;boom&lt;/b&gt; second line (×2)" in page
    assert "/static/js/x.js:12" in page and "token=abc" not in page
    assert "boom" not in caplog.text
    assert (await _health(admin))["page_errors_last_hour"] == 2
    clock[0] += wall.RECENT_ERROR_SECONDS
    assert (await _health(admin))["page_errors_last_hour"] == 0


async def test_error_reports_are_checked_and_capped(client):
    good = {"screen": WALL_ID, "message": "x"}
    for bad in ({"screen": "no"}, {"message": "x" * 1001}, {"line": -1}):
        assert (await client.post("/api/wall/error", json={**good, **bad})).status_code == 422
    for raw in (b"", b"[]", b'{"message": "\\ud83d"}', b'{"screen": "wall00000001", "message": "x", "line": NaN}'):
        assert (await client.post("/api/wall/error", content=raw)).status_code == 422
    assert (await client.post("/api/wall/error", content=b" " * 20_000)).status_code == 413
    foreign = await client.post("/api/wall/error", json=good, headers={"Origin": "http://evil.example"})
    assert foreign.status_code == 403
    for n in range(wall.MAX_ERRORS + 5):
        await client.post("/api/wall/error", json={**good, "message": f"error {n}"})
    assert len(wall._errors) == wall.MAX_ERRORS


@pytest.mark.parametrize(
    ("seconds", "text"),
    [(0, "just now"), (59, "59 seconds ago"), (60, "1 minute ago"), (7200, "2 hours ago"), (90000, "1 day ago")],
)
def test_ago(seconds, text):
    assert wall.ago(seconds) == text


async def test_wall_js_loads_before_every_other_script(client):
    html = (await client.get("/")).text
    assert html.index("<script") == html.index('<script src="/static/js/wall.js">')
