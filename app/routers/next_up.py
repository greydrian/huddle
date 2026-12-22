"""The "next up" strip's own fragment (app/services/next_up.py), re-fetched
by static/js/fresh.js when /api/rev's "next_up" revision changes."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import contained
from app.database import get_db
from app.services import next_up
from app.templating import templates

router = APIRouter()


@router.get("/next-up", response_class=HTMLResponse)
async def next_up_strip(request: Request):
    async with get_db() as db:
        context = await contained.load(db, "next_up", next_up.context) or next_up.EMPTY
    return templates.TemplateResponse(request, "_next_up.html", context)
