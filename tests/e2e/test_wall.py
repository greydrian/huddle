"""The wall in a real browser: it checks in, reports its script errors, and
swaps a faulty widget for a card and back (app/services/wall.py, app/contained.py)."""

import sqlite3

import httpx
import pytest

pytestmark = pytest.mark.e2e


async def _wake(page):
    """What the tablet does on waking: fresh.js polls /api/rev at once."""
    async with page.expect_response("**/api/rev"):
        await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


def _health(server):
    return httpx.get(server.url + "/health", trust_env=False).json()


def _run(server, sql):
    with sqlite3.connect(server.db_path) as conn:
        conn.execute(sql)


async def test_the_wall_checks_in_and_reports_script_errors(start_server, page):
    server = start_server()
    await page.add_init_script("window.fully = {}")
    await page.goto(server.url + "/")
    await page.wait_for_selector("#widget-tasks")
    assert _health(server)["wall"] == {"last_seen_seconds": None, "page_errors_last_hour": 0}
    screen = await page.evaluate("localStorage.getItem('huddle-screen')")

    await _wake(page)
    assert _health(server)["wall"]["last_seen_seconds"] is not None

    async with page.expect_response("**/api/wall/error") as answer:
        await page.evaluate("setTimeout(() => { throw new Error('broken on purpose'); })")
    assert (await answer.value).status == 204
    assert _health(server)["wall"]["page_errors_last_hour"] == 1

    # The same browser after a reload, and what Admin shows for it.
    await page.reload()
    assert await page.evaluate("localStorage.getItem('huddle-screen')") == screen
    await page.goto(server.url + "/admin/login?next=/admin?tab=system")
    await page.fill('input[name="pin"]', "1234")
    await page.click('button[type="submit"]')
    await page.goto(server.url + "/admin?tab=system")
    panel = await page.inner_text("#wall")
    assert "Last seen" in panel and "broken on purpose" in panel


async def test_a_faulty_widget_becomes_a_card_and_comes_back(start_server, page):
    server = start_server()
    await page.goto(server.url + "/")
    await page.wait_for_selector("#widget-meals .meal-row")

    _run(server, "ALTER TABLE meal_plans RENAME TO meal_plans_gone")
    await _wake(page)
    await page.wait_for_selector("#widget-meals[data-broken]")
    assert await page.is_visible("#widget-shopping >> text=Milk")
    assert _health(server)["failing"] == ["meals"]

    # A tablet restarted now still gets a dashboard.
    await page.reload()
    await page.wait_for_selector("#widget-meals[data-broken] >> text=Can't be shown right now")
    assert await page.is_visible("#widget-tasks >> text=Feed the cat")

    _run(server, "ALTER TABLE meal_plans_gone RENAME TO meal_plans")
    await _wake(page)
    await page.wait_for_selector("#widget-meals .meal-row")
    assert _health(server)["failing"] == []
