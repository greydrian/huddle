"""The wall's own fragments (spec 13): the Today and Week ahead widgets
(app/services/week_ahead.py), re-fetched by static/js/fresh.js, and the top
bar's weather, clock and sky (app/services/sky.py), which re-fetches itself."""

from fastapi import APIRouter, Request
from fastapi.responses import HTMLResponse

from app import contained
from app.database import get_db
from app.services import sky, week_ahead
from app.templating import templates

router = APIRouter()


@router.get("/widgets/today", response_class=HTMLResponse)
@contained.widget_route("today")
async def today_widget(request: Request):
    async with get_db() as db:
        return templates.TemplateResponse(request, "widgets/today.html", await week_ahead.today_context(db))


@router.get("/widgets/week-ahead", response_class=HTMLResponse)
@contained.widget_route("week_ahead")
async def week_ahead_widget(request: Request):
    async with get_db() as db:
        return templates.TemplateResponse(request, "widgets/week_ahead.html", await week_ahead.ahead_context(db))


@router.get("/wall-weather", response_class=HTMLResponse)
async def wall_weather(request: Request):
    async with get_db() as db:
        context = await contained.load(db, "sky", sky.context) or await sky.fallback(db)
    return templates.TemplateResponse(request, "_wall_weather.html", context)
