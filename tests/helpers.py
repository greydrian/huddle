"""Plain helpers shared by several test files. Fixtures live in conftest.py."""

import json
from datetime import date, datetime
from zoneinfo import ZoneInfo

from app import google_photos

TZ = ZoneInfo("Europe/London")
DAY = date(2026, 10, 5)  # a Monday, in BST (+01:00)
CAL = {"account_id": 1, "id": "family@example.com", "summary": "Family", "color": "#3D6E93"}
OTHER_CAL = {"account_id": 1, "id": "work@example.com", "summary": "Work", "color": "#C1584A"}


def at(hour, minute=0, second=0, day=DAY):
    return datetime(day.year, day.month, day.day, hour, minute, second, tzinfo=TZ)


# --- Raw Google events ---


def event(summary="Swimming", start="16:30", reminders=None, event_id="ev1", day=DAY):
    begins = f"{day.isoformat()}T{start}:00+01:00"
    raw = {"id": event_id, "summary": summary, "start": {"dateTime": begins}, "end": {"dateTime": begins}}
    if reminders is not None:
        raw["reminders"] = reminders
    return raw


def timed(summary, start, event_id, end=None, day=DAY):
    raw = event(summary, start, event_id=event_id, day=day)
    if end:
        raw["end"] = {"dateTime": f"{day.isoformat()}T{end}:00+01:00"}
    return raw


def all_day(title, first, last_exclusive):
    return {"summary": title, "start": {"date": first}, "end": {"date": last_exclusive}}


# --- What the database and the photos folder hold ---


async def fetch_rows(db, sql, *args):
    return [dict(r) for r in await (await db.execute(sql, args)).fetchall()]


async def profile_ids(db):
    return [r["id"] for r in await fetch_rows(db, "SELECT id FROM profiles ORDER BY sort_order")]


async def queue_payloads(db):
    return [
        json.loads(r["payload_json"]) for r in await fetch_rows(db, "SELECT payload_json FROM sync_queue ORDER BY id")
    ]


def layout_boxes(rows):
    return {r["widget_id"]: (r["grid_x"], r["grid_y"], r["grid_w"], r["grid_h"]) for r in rows}


def photo_files():
    return sorted(p.name for p in google_photos.PHOTOS_DIR.iterdir()) if google_photos.PHOTOS_DIR.is_dir() else []
