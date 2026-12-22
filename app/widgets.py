"""
Widget registry: every dashboard widget's template (under
app/templates/widgets/) and the loader that builds its template context.

The dashboard runs the loader of every widget it shows today (hidden and
school-days-only-on-a-day-off widgets are skipped, app/services/layout.py)
and draws each on its own (app/contained.py: one that fails becomes a card
saying so), so each loader must return exactly the variable names the widget's template and its own /widgets/... route use. Adding a
widget means adding it here and to database.DEFAULT_LAYOUT. (The Photos
placeholder was removed in migration 5, spec 10.2.)
"""

from collections.abc import Awaitable, Callable
from typing import NamedTuple

from app.services import calendar_view, homework, meals, shopping, tasks, weather, week_ahead


class Widget(NamedTuple):
    template: str
    load: Callable[..., Awaitable[dict]]
    label: str  # its name in Admin → Display → Widgets
    route: str  # its own fragment, which the wall re-fetches
    icon: str  # for the card shown when it fails (app/contained.py)
    self_polls: bool = False  # has its own hx-trigger rather than an /api/rev revision


async def _shopping(db) -> dict:
    return await shopping.widget_context(db)


async def _meals(db) -> dict:
    return await meals.widget_context(db)


async def _calendar(db) -> dict:
    return await calendar_view.widget_context(db)


async def _weather(db) -> dict:
    return {"weather": await weather.get_weather(db)}


WIDGETS: dict[str, Widget] = {
    "today": Widget("today.html", week_ahead.today_context, "Today", "/widgets/today", "calendar-days"),
    "week_ahead": Widget(
        "week_ahead.html", week_ahead.ahead_context, "Week ahead", "/widgets/week-ahead", "calendar-days"
    ),
    "calendar": Widget("calendar.html", _calendar, "Calendar", "/widgets/calendar", "calendar-days", self_polls=True),
    "tasks": Widget("tasks.html", tasks.widget_context, "Today's tasks", "/widgets/tasks", "list-checks"),
    "shopping": Widget("shopping.html", _shopping, "Shopping list", "/widgets/shopping", "shopping-basket"),
    "meals": Widget("meals.html", _meals, "Meal plan", "/widgets/meals", "utensils"),
    "weather": Widget("weather.html", _weather, "Weather", "/widgets/weather", "cloud-sun", self_polls=True),
    "homework": Widget("homework.html", homework.homework_context, "Homework", "/widgets/homework", "book-open"),
    "practice_words": Widget(
        "practice_words.html", homework.practice_context, "Practice words", "/widgets/practice-words", "pencil-line"
    ),
}
