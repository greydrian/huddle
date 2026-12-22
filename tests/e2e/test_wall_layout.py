"""The wall's default layout (spec 13) in a real browser: one screen, the
clock and sky, and the calendar opening over it."""

import re

import pytest

from tests.e2e.test_touch_targets import _seed_content, _too_small

pytestmark = pytest.mark.e2e


def _layout(server):
    return server.query("SELECT widget_id, grid_x, grid_y, grid_w, grid_h FROM layout_state ORDER BY widget_id")


async def _open(start_server, page, **options):
    server = start_server(default_layout=True, **options)
    server.seed_calendar()
    await page.goto(server.url + "/")
    await page.wait_for_selector("#widget-today .ev-row")
    return server


async def test_the_first_screen_fits_and_saves_nothing(start_server, page):
    server = await _open(start_server, page)
    before = _layout(server)
    for widget in ("today", "week_ahead", "tasks", "homework", "meals", "shopping"):
        box = await page.locator(f".grid-stack-item[gs-id='{widget}'] .widget-card").bounding_box()
        assert box["x"] >= 0 and box["x"] + box["width"] <= 1280, widget
        assert box["y"] >= 0 and box["y"] + box["height"] <= 800, widget
    clipped = "[...document.querySelectorAll('.wk-day')].filter((d) => d.scrollHeight > d.clientHeight).length"
    assert await page.evaluate(clipped) == 0
    # Taller or shorter, the rows follow, and only the drawing changes.
    await page.set_viewport_size({"width": 1280, "height": 720})
    await page.wait_for_function(
        "document.querySelector('.grid-stack-item[gs-id=tasks] .widget-card').getBoundingClientRect().bottom <= 720"
    )
    await page.wait_for_timeout(500)
    assert await page.evaluate(clipped) == 0
    assert _layout(server) == before


async def test_row_height_needs_a_clean_break(start_server, page):
    await _open(start_server, page)
    height = "([nodes, h]) => window.huddleFitRows.rowHeight(nodes, h)"
    assert await page.evaluate(height, [[{"y": 0, "h": 3}, {"y": 3, "h": 4}], 560]) == 80
    assert await page.evaluate(height, [[{"y": 0, "h": 3}, {"y": 3, "h": 4}, {"y": 0, "h": 9}], 560]) == 90
    assert await page.evaluate(height, [[{"y": 0, "h": 7}], 300]) == 90  # too squashed to read


async def test_the_clock_is_the_familys_and_the_sky_follows_the_weather(start_server, page):
    await _open(start_server, page)
    assert re.fullmatch(r"\d\d:\d\d", await page.inner_text("#wall-clock"))
    assert await page.get_attribute("html", "data-sky") == "partly"  # the seeded forecast
    # The next poll's answer moves both.
    fragment = (
        '<div id="wall-weather" class="wall-weather" data-scene="snow" data-light="day" data-sun="50" '
        'data-motion="off" data-seconds="86399"></div>'
    )
    await page.route("**/wall-weather", lambda route: route.fulfill(content_type="text/html", body=fragment))
    await page.evaluate("htmx.ajax('GET', '/wall-weather', {target: '#wall-weather', swap: 'outerHTML'})")
    await page.wait_for_selector("html[data-sky=snow][data-sky-motion=off]")
    await page.wait_for_function("document.getElementById('wall-clock').textContent === '00:00'")
    moving = "document.getAnimations().filter((a) => (a.animationName || '').startsWith('sky-')).length"
    assert await page.evaluate(moving) == 0
    await page.evaluate("document.documentElement.dataset.skyMotion = 'on'")
    assert await page.evaluate(moving) > 0


async def test_an_old_forecasts_note_stays_clear_of_the_month_button(start_server, page):
    await _open(start_server, page)
    await page.evaluate(
        "document.querySelector('.wall-weather-text').insertAdjacentHTML('beforeend', '<span>Last updated 16:05</span>')"
    )
    text = await page.locator(".wall-weather-text").bounding_box()
    button = await page.locator(".wall-month").bounding_box()
    assert text["y"] + text["height"] <= button["y"]


async def test_the_calendar_opens_over_the_wall_and_closes(start_server, page):
    server = await _open(start_server, page)
    before = _layout(server)
    await page.click(".wall-month")
    await page.wait_for_selector(".cal-overlay #widget-calendar[data-view=month] .cal-bar")
    await page.click(".cal-overlay .cal-view-btn >> text=Week")  # works as on the grid
    await page.wait_for_selector(".cal-overlay #widget-calendar[data-view=week]")
    covered = "document.querySelectorAll('.topbar, .dashboard-scroll').forEach((el) => { el.style.display = '%s'; })"
    await page.evaluate(covered % "none")  # can't be tapped while the calendar is over it
    assert not await _too_small(page)
    await page.evaluate(covered % "")
    await page.click(".cal-overlay-close")
    await page.wait_for_selector(".cal-overlay", state="detached")

    await page.click("#widget-week_ahead .wk-day >> nth=0")
    await page.wait_for_selector(".cal-overlay #widget-calendar[data-view=day] >> text=Club 9")
    assert "cal-overlay-close" in await page.evaluate("document.activeElement.className")
    assert await page.evaluate("document.getElementById('dashboard-scroll').inert")
    await page.evaluate("htmx.ajax('GET', '/banners', {target: '#banner-bar', swap: 'outerHTML'})")
    await page.wait_for_function("!document.querySelector('.htmx-request, .htmx-settling, .htmx-swapping')")
    await page.wait_for_function("document.getElementById('banner-bar').inert")
    assert "cal-overlay-close" in await page.evaluate("document.activeElement.className")
    await page.keyboard.press("Escape")
    await page.wait_for_selector(".cal-overlay", state="detached")
    assert not await page.evaluate("document.getElementById('dashboard-scroll').inert")
    await page.click("#widget-week_ahead .wk-day >> nth=0")
    await page.wait_for_selector(".cal-overlay")
    # Nobody touches it: it closes by itself.
    await page.evaluate("document.querySelector('.cal-overlay').dataset.autoclose = '1'")
    await page.wait_for_selector(".cal-overlay", state="detached", timeout=10_000)
    assert _layout(server) == before


async def test_a_tapped_day_opens_in_the_calendar_widget_when_it_is_on_the_wall(start_server, page):
    server = start_server(default_layout=True)
    server.seed_calendar()
    server.query("UPDATE layout_state SET is_visible = 1 WHERE widget_id = 'calendar'")
    await page.goto(server.url + "/")
    await page.click("#widget-week_ahead .wk-day >> nth=0")
    await page.wait_for_selector("#dashboard-grid #widget-calendar[data-view=day] >> text=Club 9")
    assert await page.locator("#widget-calendar").count() == 1
    assert await page.locator(".cal-overlay").count() == 0
    await page.click("#widget-calendar .cal-view-btn >> text=Week")
    await page.wait_for_selector("#widget-calendar[data-view=week]")


async def test_the_strip_keeps_the_days_events_only_while_today_cannot_show_them(start_server, page):
    await _open(start_server, page)
    await page.evaluate(
        "() => { const s = document.getElementById('next-up'); s.classList.remove('is-empty');"
        " s.innerHTML = '<span class=\"next-up-item\">Dentist</span>'; }"
    )
    assert not await page.locator("#next-up").is_visible()
    await page.evaluate("document.getElementById('widget-today').setAttribute('data-broken', '')")
    assert await page.locator("#next-up .next-up-item").is_visible()


async def test_touch_targets(start_server, page):
    server = start_server(default_layout=True)
    _seed_content(server)
    server.seed_calendar()
    await page.goto(server.url + "/")
    await page.wait_for_selector("#widget-today .ev-row")
    problems = await _too_small(page)
    assert not problems, "Under 48 px:\n" + "\n".join(problems)
