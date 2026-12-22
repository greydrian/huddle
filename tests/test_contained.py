"""One faulty widget must not take the wall down (app/contained.py)."""

import logging

import httpx
import pytest

from app import contained, database, freshness
from app.services import banners, next_up, weather
from app.widgets import WIDGETS

ALL = [widget_id for widget_id, *_ in database.DEFAULT_LAYOUT]


@pytest.fixture(autouse=True)
def nothing_failing(every_widget):
    contained._failing.clear()
    yield
    contained._failing.clear()


def _break_load(monkeypatch, widget_id, exc=None):
    async def broken(db):
        raise exc or RuntimeError("boom")

    monkeypatch.setitem(WIDGETS, widget_id, WIDGETS[widget_id]._replace(load=broken))


async def _health(client):
    return (await client.get("/health")).json()


@pytest.mark.parametrize("widget_id", ALL)
async def test_a_widget_that_cannot_load_leaves_the_others_up(client, monkeypatch, widget_id):
    before = (await client.get("/api/rev")).json()["widgets"]
    with monkeypatch.context() as patch:
        _break_load(patch, widget_id)
        page = await client.get("/")
        rev = await client.get("/api/rev")

        assert page.status_code == 200 and rev.status_code == 200
        assert page.text.count("data-broken") == 1
        for other in ALL:
            assert page.text.count(f'id="widget-{other}"') == 1
        assert (await _health(client))["failing"] == [widget_id]
        if widget_id in freshness.REFRESHED:
            assert rev.json()["widgets"] == {**before, widget_id: contained.BROKEN}

    # Working again: the revision moves back, so the wall fetches the real one.
    assert (await client.get("/api/rev")).json()["widgets"] == before
    assert "data-broken" not in (await client.get("/")).text
    assert (await _health(client))["failing"] == []


async def test_a_damaged_table_is_contained_by_the_widgets_own_route(db, client):
    await db.execute("ALTER TABLE meal_plans RENAME TO meal_plans_gone")
    await db.commit()
    card = await client.get("/widgets/meals")
    assert card.status_code == 200
    # The card can be refreshed and dragged like the widget it stands in for.
    for wiring in ('id="widget-meals"', 'data-refresh="/widgets/meals"', 'data-rev-key="meals"', "drag-handle"):
        assert wiring in card.text

    await db.execute("ALTER TABLE meal_plans_gone RENAME TO meal_plans")
    await db.commit()
    assert "data-broken" not in (await client.get("/widgets/meals")).text
    assert contained.failing() == []


async def test_a_template_that_cannot_draw_is_contained(client, monkeypatch):
    monkeypatch.setitem(WIDGETS, "weather", WIDGETS["weather"]._replace(template="no-such-template.html"))
    monkeypatch.setitem(WIDGETS, "shopping", WIDGETS["shopping"]._replace(template="no-such-template.html"))
    page = await client.get("/")
    assert page.status_code == 200
    assert page.text.count("data-broken") == 2
    assert contained.failing() == ["shopping", "weather"]
    # A load that works doesn't hide a template that doesn't.
    await client.get("/api/rev")
    assert "shopping" in contained.failing()


async def test_the_self_polling_card_keeps_asking(client, monkeypatch):
    async def broken(db):
        raise RuntimeError("boom")

    monkeypatch.setattr(weather, "get_weather", broken)
    card = (await client.get("/widgets/weather")).text
    assert 'hx-get="/widgets/weather"' in card and "data-rev-key" not in card


async def test_a_bad_request_is_still_a_bad_request(client):
    assert (await client.get("/widgets/calendar/day/not-a-date")).status_code == 400
    assert contained.failing() == []


async def test_the_strips_and_idle_screen_are_contained(client, monkeypatch):
    async def broken(*args, **kwargs):
        raise RuntimeError("boom")

    for module in (banners, next_up):
        monkeypatch.setattr(module, "context", broken)
    monkeypatch.setattr("app.idle.context", broken)
    monkeypatch.setattr("app.routers.dashboard.current_mode", broken)

    page = await client.get("/")
    assert page.status_code == 200
    assert "/api/appearance" in page.text  # the day/night check still runs, so it corrects itself
    assert contained.failing() == ["banners", "next_up"]
    assert 'id="banner-bar"' in page.text and 'id="next-up"' in page.text and 'id="idle-screen"' in page.text
    assert "data-broken" in (await client.get("/banners")).text
    assert "data-broken" in (await client.get("/next-up")).text
    revs = (await client.get("/api/rev")).json()["widgets"]
    assert revs["banners"] == revs["next_up"] == contained.BROKEN


async def test_a_failed_loader_leaves_nothing_half_written(db):
    async def writes_then_fails(conn):
        await conn.execute("INSERT INTO shopping_items (title) VALUES ('half')")
        raise RuntimeError("boom")

    assert await contained.load(db, "shopping", writes_then_fails) is None
    await db.commit()
    assert (await (await db.execute("SELECT COUNT(*) FROM shopping_items")).fetchone())[0] == 0


async def test_an_outage_is_logged_once_and_never_with_a_url(client, monkeypatch, caplog):
    caplog.set_level(logging.INFO)
    request = httpx.Request("GET", "https://example.com/?token=secret")
    with monkeypatch.context() as patch:
        _break_load(patch, "tasks", httpx.ConnectError("https://example.com/?token=secret", request=request))
        for _ in range(3):
            await client.get("/api/rev")
    assert [r.levelname for r in caplog.records if r.name == "app.contained"] == ["WARNING"]
    assert "secret" not in caplog.text
    await client.get("/api/rev")
    assert "tasks (load) recovered" in caplog.text


async def test_hiding_a_failing_widget_stops_reporting_it(client, monkeypatch):
    _break_load(monkeypatch, "meals")
    await client.get("/")
    assert contained.failing() == ["meals"]
    contained.forget_hidden([w for w in ALL if w != "meals"])
    assert contained.failing() == []


def test_the_registry_knows_which_widgets_poll_themselves():
    assert {w for w in WIDGETS if not WIDGETS[w].self_polls} == set(freshness.REFRESHED)
