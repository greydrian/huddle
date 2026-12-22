import os
import shutil
import sqlite3
import tempfile
import time
from datetime import date

# Must be set before any app module is imported: google_oauth reads the
# client id at import time, and database/security derive paths from DATA_DIR.
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="huddle-test-")
os.environ["GOOGLE_CLIENT_ID"] = "test-client-id"
os.environ["GOOGLE_CLIENT_SECRET"] = "test-client-secret"
# The Photos account (a second OAuth client) starts unconfigured; tests that
# need it set these with monkeypatch.setenv (google_photos reads them per call).
os.environ["GOOGLE_PHOTOS_CLIENT_ID"] = ""
os.environ["GOOGLE_PHOTOS_CLIENT_SECRET"] = ""
# The school inbox starts unconfigured (and load_dotenv never overrides a set
# variable, so a developer's .env key can't leak in); tests that need it set one.
os.environ["ANTHROPIC_API_KEY"] = ""
os.environ["ANTHROPIC_MODEL"] = ""

import httpx  # noqa: E402
import pytest  # noqa: E402
import respx  # noqa: E402

from app import (  # noqa: E402
    calendar_cache,
    database,
    google_calendar,
    google_oauth,
    google_photos,
    http_client,
    security,
)
from app.main import app  # noqa: E402
from app.routers import admin  # noqa: E402
from app.services import calendar_add, extraction  # noqa: E402
from tests.helpers import CAL, OTHER_CAL  # noqa: E402


@pytest.fixture(scope="session")
def database_template(tmp_path_factory):
    """Where the ready-made database goes. The first test builds it with the
    real init_db; the rest copy it, as running every migration for each test
    took over half the suite's time."""
    return tmp_path_factory.mktemp("template") / "template.db"


async def _fresh_database(template):
    if template.exists():
        shutil.copy(template, database.DB_PATH)
        # The one thing init_db keeps in memory rather than in the file.
        async with database.get_db() as db:
            await database.load_onscreen_keyboard(db)
        return
    await database.init_db()
    # SQLite's own backup, not a file copy: recent writes may still be in the WAL.
    source, copy = sqlite3.connect(database.DB_PATH), sqlite3.connect(template)
    try:
        source.backup(copy)
    finally:
        copy.close()
        source.close()


@pytest.fixture(autouse=True)
async def isolated_db(tmp_path, monkeypatch, database_template):
    """Every test gets its own fresh SQLite file and secret key."""
    monkeypatch.setattr(database, "DB_PATH", tmp_path / "test.db")
    monkeypatch.setattr(security, "SECRET_KEY_PATH", tmp_path / ".secret_key")
    monkeypatch.setattr(google_photos, "PHOTOS_DIR", tmp_path / "photos")
    http_client.reset_failures()  # outage log state is module-level
    await _fresh_database(database_template)
    async with database.get_db() as db:
        # Avoid a calendar-metadata network call just to learn the timezone.
        await database.set_setting(db, database.CALENDAR_TIMEZONE_SETTING, "Europe/London")
        # A fresh install forces a PIN change before Admin opens. Most tests
        # are about Admin itself, so start past that screen (the PIN hash is
        # still "1234"); test_admin_auth.py covers the forced change.
        await database.set_setting(db, "pin_is_default", "0")
        await db.commit()
    yield
    await google_photos.stop_poller_and_wait()  # a picker poll a test started must not outlive it


@pytest.fixture(autouse=True)
def no_real_anthropic(monkeypatch):
    """The Anthropic SDK is httpx2-based, so respx can't see it: fail any test
    that would build a real client. Tests fake it via extraction.client_factory."""

    def refuse(api_key):
        pytest.fail("unmocked Anthropic client (patch extraction.client_factory)")

    monkeypatch.setattr(extraction, "client_factory", refuse)


@pytest.fixture
async def db():
    async with database.get_db() as conn:
        yield conn


@pytest.fixture
async def every_widget(db):
    """Every widget on the dashboard. Calendar and Weather are off by default
    (spec 13: the calendar opens over the wall, the weather is in the top bar)."""
    await db.execute("UPDATE layout_state SET is_visible = 1")
    await db.commit()


@pytest.fixture
async def connected(db):
    """A stored, unexpired Google token — i.e. 'connected'."""
    await google_oauth.store_tokens(
        db,
        {"access_token": "tok", "refresh_token": "refresh", "expires_at": time.time() + 3600},
        "family@example.com",
    )


@pytest.fixture
async def google():
    """Mocks every outbound httpx call; unmatched requests fail loudly.
    Background work a test started (the calendar refresh after an add)
    finishes while the mock is still in place."""
    with respx.mock(assert_all_called=False, assert_all_mocked=True) as mock:
        yield mock
        await calendar_add.wait_for_refreshes()


@pytest.fixture
async def client():
    # ASGITransport doesn't run the lifespan, so the scheduler never starts.
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as c:
        yield c


@pytest.fixture
def admin_client(client):
    """A client signed in to Admin."""
    client.cookies.set(admin.SESSION_COOKIE, security.create_session_token())
    return client


@pytest.fixture
async def calendar_writer(db):
    """A connected account that may read calendars and add events."""
    await google_oauth.store_tokens(
        db,
        {
            "access_token": "tok",
            "refresh_token": "r",
            "expires_at": time.time() + 3600,
            "scope": f"{google_oauth.CALENDAR_READ_SCOPE} {google_oauth.CALENDAR_EVENTS_SCOPE}",
        },
        "family@example.com",
    )


@pytest.fixture
async def calendars(db, connected):
    """fill({calendar id: [raw events]}) caches them as a month-grid fetch does."""
    await google_oauth.set_selected_calendars(db, [CAL, OTHER_CAL])

    async def fill(by_calendar: dict[str, list]):
        _, selection = await google_calendar._selection(db)
        events = {
            cal_id: [google_calendar._format_event(r, None) for r in raws] for cal_id, raws in by_calendar.items()
        }
        await calendar_cache.store(db, 1, selection[1], date(2026, 9, 28), date(2026, 11, 9), events)

    return fill
