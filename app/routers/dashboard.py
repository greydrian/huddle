"""
Home screen (Section 4.1): the Gridstack dashboard that hosts every widget.
Which widgets exist, their templates and their data all come from the
registry in app/widgets.py.
"""

import asyncio
import logging
import sqlite3
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse, JSONResponse

from app import build_info, contained, idle, scheduler, sync_status
from app.appearance import current_mode
from app.database import get_db
from app.freshness import BANNERS, NEXT_UP, today_info, widget_revisions
from app.services import banners, layout, next_up, sky, wall
from app.templating import templates
from app.widgets import WIDGETS

# Under the HEALTHCHECK's own 3s timeout, so a hung DB answers 503 rather
# than timing out the probe.
HEALTH_DB_TIMEOUT_SECONDS = 2

# When it can't be worked out: day colours, and the page asks again in 5 minutes.
APPEARANCE_FALLBACK = {"mode": "day", "switch_in": 300}

logger = logging.getLogger(__name__)
router = APIRouter()


@router.get("/health")
async def health():
    """Used by Docker's HEALTHCHECK (any 2xx passes), so it answers 200
    whenever the app and its database work — a Google outage or broken sync
    must never make the container "unhealthy"; that's reported in the body.
    Only a database that can't be read at all gives 503. WAL readers never
    wait on a writer, so a busy SQLite doesn't trip it."""
    body: dict[str, Any] = {
        "status": "ok",
        "db": "ok",
        "scheduler": "running" if scheduler.scheduler.running else "stopped",
        # Which build is running: scripts/deploy.sh and a person can check a
        # deploy took, and it's what the wall compares to reload (build_info).
        "build": build_info.build_id(),
        # Widgets that couldn't be shown last time they were tried (app/contained.py).
        "failing": contained.failing(),
        # When the wall last checked in, and its script errors (services/wall.py).
        "wall": wall.health_summary(),
    }
    try:
        async with asyncio.timeout(HEALTH_DB_TIMEOUT_SECONDS), get_db() as db:
            await (await db.execute("SELECT 1")).fetchone()
            try:
                body["sync"] = sync_status.health_summary(await sync_status.summary(db))
            except Exception as exc:  # detail only: never fail the healthcheck over it
                logger.warning("/health: sync status unavailable: %s", type(exc).__name__)
                body["sync"] = {"state": "unknown"}
    except (sqlite3.Error, TimeoutError, OSError) as exc:
        logger.warning("/health: database check failed: %s", type(exc).__name__)
        return JSONResponse({**body, "status": "error", "db": "error"}, status_code=503)
    return body


@router.get("/", response_class=HTMLResponse)
async def dashboard(request: Request):
    async with get_db() as db:
        # Only the widgets shown today, where they're shown (spec 10.3):
        # hidden ones and "school days only" ones on a day off are left out,
        # and so are their loaders.
        shown = await layout.shown_layout(db)
        # Each part is loaded, then drawn, on its own (app/contained.py): one
        # that fails becomes a card saying so, never an error page.
        widget_ids = [row["widget_id"] for row in shown]
        contained.forget_hidden(widget_ids)
        contexts = {widget_id: await contained.load(db, widget_id, WIDGETS[widget_id].load) for widget_id in widget_ids}
        today = await today_info(db)
        contexts[BANNERS] = await contained.load(db, BANNERS, banners.context)
        contexts[NEXT_UP] = await contained.load(db, NEXT_UP, next_up.context)
        layout_generation = await layout.generation(db, widget_ids)
        appearance = await contained.load(db, "appearance", current_mode) or APPEARANCE_FALLBACK
        idle_screen = await contained.load(db, "idle", idle.context) or await idle.fallback(db)
        sky_context = await contained.load(db, "sky", sky.context) or await sky.fallback(db)

    widget_html = {}
    for widget_id in widget_ids:
        widget_context = contexts[widget_id]
        html = None
        if widget_context is not None:
            html = contained.draw(request, widget_id, f"widgets/{WIDGETS[widget_id].template}", widget_context)
        if html is None:
            contexts[widget_id] = None  # its revision is BROKEN, so the wall tries it again
            html = contained.broken_card(request, widget_id)
        widget_html[widget_id] = html

    return templates.TemplateResponse(
        request,
        "dashboard.html",
        {
            **(contexts[BANNERS] or banners.EMPTY),
            **(contexts[NEXT_UP] or next_up.EMPTY),
            **sky_context,
            "layout": shown,
            # The full calendar opens over the wall unless it's already on it.
            "calendar_overlay": "calendar" not in widget_ids,
            "layout_generation": layout_generation,
            "build_id": build_info.build_id(),
            "widget_html": widget_html,
            "today": today["date"],
            "today_next_change": today["next_change_in"],
            "widget_revs": widget_revisions(contexts),
            "appearance": appearance,
            "idle": idle_screen,
        },
    )
