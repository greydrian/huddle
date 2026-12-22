"""
Keeping one faulty part of the wall from taking the rest down.

Every widget, and the strips around them, is loaded and drawn through here.
A part that raises (a bug, a damaged row, an unexpected answer) is logged once
per outage and shown as a "can't be shown right now" card, while everything
else carries on. Without this, one failing loader made both the dashboard and
/api/rev answer 500, so a restarted tablet had nothing to show.

- load(): a loader's context, or None when it failed. /api/rev gives a failed
  part the revision BROKEN, so the wall swaps in the card when it breaks and
  the real widget when it works again.
- draw(): a template's HTML, or None when it failed.
- widget_route(): wraps a widget's GET route, so the card is what htmx swaps in.

failing() names the parts that failed last time they were tried, for /health
and Admin → System. It lives in memory (single uvicorn process).

Mutations aren't wrapped: a failed tap must stay an error, which fresh.js
answers by re-fetching the widget.
"""

import functools
import logging
import sqlite3
from collections.abc import Awaitable, Callable, Collection

import httpx
from fastapi import HTTPException, Request
from fastapi.responses import HTMLResponse
from markupsafe import Markup

from app import http_client
from app.templating import onscreen_keyboard_context, templates
from app.widgets import WIDGETS

logger = logging.getLogger(__name__)

BROKEN = "broken"  # the /api/rev revision of a part that can't be loaded

# (part, stage) that failed last time. The stages are tracked apart because
# /api/rev only loads: a load that works says nothing about a template that doesn't.
_failing: set[tuple[str, str]] = set()
STAGES = ("load", "draw", "route")


# Loaded only with the whole page, so a failure would stay listed long after it
# was over. It's still logged.
PAGE_ONLY = {"appearance", "idle"}


def failing() -> list[str]:
    return sorted({part for part, _stage in _failing} - PAGE_ONLY)


def forget_hidden(shown: Collection[str]) -> None:
    """A widget taken off the wall is no longer tried, so it isn't failing."""
    for part, stage in list(_failing):
        if part in WIDGETS and part not in shown:
            _clear(part, stage)


def _key(part: str, stage: str) -> str:
    return f"Wall part {part} ({stage})"


def _clear(part: str, *stages: str) -> None:
    for stage in stages:
        _failing.discard((part, stage))
        http_client.report_success(logger, _key(part, stage))


def _failed(part: str, stage: str, exc: Exception) -> None:
    _failing.add((part, stage))
    # A traceback of an HTTP error can include the request URL.
    trace = None if isinstance(exc, httpx.HTTPError) else exc
    http_client.report_failure(
        logger, _key(part, stage), "Couldn't %s %s: %s", stage, part, type(exc).__name__, exc_info=trace
    )


async def load(db, part: str, loader: Callable[..., Awaitable[dict]]) -> dict | None:
    try:
        context = await loader(db)
    except Exception as exc:
        _failed(part, "load", exc)
        try:
            await db.rollback()  # nothing half-written may ride along with the next part's commit
        except sqlite3.Error:
            logger.warning("Couldn't roll back after %s failed", part)
        return None
    _clear(part, "load")
    return context


def draw(request: Request, part: str, template: str, context: dict) -> Markup | None:
    try:
        html = templates.get_template(template).render(
            {"request": request, **onscreen_keyboard_context(request), **context}
        )
    except Exception as exc:
        _failed(part, "draw", exc)
        return None
    _clear(part, "draw", "route")
    return Markup(html)  # noqa: S704 (an autoescaped template's own output)


def broken_card(request: Request, widget_id: str) -> Markup:
    html = templates.get_template("widgets/_broken.html").render(
        {"request": request, "widget_id": widget_id, "widget": WIDGETS[widget_id]}
    )
    return Markup(html)  # noqa: S704 (an autoescaped template's own output)


def widget_route(widget_id: str):
    """Decorates a widget's GET route. HTTPExceptions (a bad date) pass through."""

    def decorate(handler):
        @functools.wraps(handler)  # keeps the signature FastAPI reads
        async def contained(request: Request, *args, **kwargs):
            try:
                response = await handler(request, *args, **kwargs)
            except HTTPException:
                raise
            except Exception as exc:
                _failed(widget_id, "route", exc)
                return HTMLResponse(broken_card(request, widget_id))
            _clear(widget_id, *STAGES)
            return response

        return contained

    return decorate
