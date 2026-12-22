"""The phone upload page (assistant spec A1): pairing by one-time code
(services/phones.py), /phone (routers/phone.py) and Admin → School → Phones."""

import asyncio
import html
import io
import logging
import re
from datetime import timedelta

import pytest
from PIL import Image

from app import database, main, upload_guard
from app.routers import admin
from app.routers import phone as phone_routes
from app.security import create_session_token
from app.services import extraction, imports, phones

MB = 1024 * 1024
MULTIPART = {"content-type": "multipart/form-data; boundary=abc"}


@pytest.fixture
def admin_client(client):
    client.cookies.set(admin.SESSION_COOKIE, create_session_token())
    return client


@pytest.fixture
async def token(db):
    """A paired phone's device token."""
    return await phones.pair(db, await phones.start_pairing(db), "Mum's phone")


@pytest.fixture
def phone(client, token):
    """The client as that phone: its cookie, no Admin session."""
    client.cookies.set(phones.PHONE_COOKIE, token)
    return client


@pytest.fixture
def read(monkeypatch):
    """Claude, faked: records each document it's given and finds nothing."""
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")
    docs = []

    async def extract(doc, children, today):
        docs.append(doc)
        return []

    monkeypatch.setattr(imports, "extract", extract)
    return docs


def _png(colour="white") -> bytes:
    out = io.BytesIO()
    Image.new("RGB", (20, 20), colour).save(out, format="PNG")
    return out.getvalue()


def _file(name="letter.png", data=None):
    return ("files", (name, data or _png(), "image/png"))


async def _rows(db, sql, *params):
    return [dict(r) for r in await (await db.execute(sql, params)).fetchall()]


# --- Pairing ---


async def test_pairing_from_admin_to_the_upload_page(db, admin_client):
    r = await admin_client.post("/admin/phones/pair")
    assert r.status_code == 303 and r.headers["location"] == "/admin?tab=school#phones"
    page = (await admin_client.get("/admin?tab=school")).text
    assert "QR code to pair a phone" in page and 'hx-get="/admin/phones/status"' in page

    admin_client.cookies.clear()  # now the phone
    code = await phones.live_code(db)
    r = await admin_client.get("/phone/pair", params={"code": code})
    assert r.status_code == 200 and "Pair this phone" in r.text and r.headers["cache-control"] == "no-store"
    assert await phones.live_code(db) == code  # opening it (a link preview) doesn't use it up

    r = await admin_client.post("/phone/pair", data={"code": code, "name": "  Mum's   phone "})
    assert r.status_code == 303 and r.headers["location"] == "/phone"
    cookie = r.headers["set-cookie"].lower()
    assert "httponly" in cookie and "path=/phone" in cookie and "samesite=lax" in cookie
    assert "Mum&#39;s phone" in (await admin_client.get("/phone")).text

    stored = (await _rows(db, "SELECT * FROM paired_phones"))[0]
    assert stored["name"] == "Mum's phone"
    assert r.cookies[phones.PHONE_COOKIE] not in stored.values()  # only its hash


async def test_the_qr_code_carries_the_address_admin_was_opened_at(db, admin_client, monkeypatch):
    made = []
    real = admin.school.segno.make
    monkeypatch.setattr(admin.school.segno, "make", lambda url, **kw: made.append(url) or real(url, **kw))
    code = await phones.start_pairing(db)
    await admin_client.get("/admin/phones/status", headers={"host": "192.168.1.20:8000"})
    await admin_client.get("/admin/phones/status", headers={"host": "huddle.lan", "x-forwarded-proto": "https"})
    assert made == [
        f"http://192.168.1.20:8000/phone/pair?code={code}",
        f"https://huddle.lan/phone/pair?code={code}",
    ]
    # localhost would mean the phone itself: say so rather than show a dead code.
    page = (await admin_client.get("/admin/phones/status", headers={"host": "localhost:8000"})).text
    assert len(made) == 2 and "a phone can't reach" in page


async def test_a_code_works_once(db, client):
    code = await phones.start_pairing(db)
    assert (await client.post("/phone/pair", data={"code": code, "name": "A"})).status_code == 303
    client.cookies.clear()
    r = await client.post("/phone/pair", data={"code": code, "name": "B"})
    assert r.status_code == 410 and "already been used" in r.text and phones.PHONE_COOKIE not in r.cookies
    assert await phones.count(db) == 1


async def test_a_code_expires_and_a_new_one_replaces_it(db, client, monkeypatch):
    old = await phones.start_pairing(db)
    new = await phones.start_pairing(db)
    assert (await client.get("/phone/pair", params={"code": old})).status_code == 410
    assert (await client.get("/phone/pair", params={"code": new})).status_code == 200

    later = phones._now() + timedelta(minutes=phones.PAIRING_MINUTES, seconds=1)
    monkeypatch.setattr(phones, "_now", lambda: later)
    assert (await client.get("/phone/pair", params={"code": new})).status_code == 410
    assert (await client.post("/phone/pair", data={"code": new})).status_code == 410
    assert await phones.count(db) == 0


@pytest.mark.parametrize("code", ["", "nope", "é"])
async def test_a_wrong_code_never_pairs(db, client, code):
    assert (await client.post("/phone/pair", data={"code": code})).status_code == 410  # no code live
    live = await phones.start_pairing(db)
    assert (await client.post("/phone/pair", data={"code": code})).status_code == 410
    assert await phones.count(db) == 0 and await phones.live_code(db) == live


async def test_pairing_again_replaces_the_phone(db, phone, token):
    code = await phones.start_pairing(db)
    await phone.post("/phone/pair", data={"code": code, "name": "New name"})
    assert [p["name"] for p in await phones.list_phones(db)] == ["New name"]
    assert await phones.phone_for_token(db, token) is None


async def test_the_number_of_phones_is_capped(db, admin_client, monkeypatch):
    monkeypatch.setattr(phones, "MAX_PHONES", 1)
    await phones.pair(db, await phones.start_pairing(db), "A")
    r = await admin_client.post("/admin/phones/pair")
    assert r.headers["location"] == "/admin?tab=school&error=phones-full#phones"
    assert await phones.live_code(db) is None


async def test_two_phones_scanning_at_once_pair_one(db, monkeypatch):
    """Both see the code live before either uses it up."""
    code = await phones.start_pairing(db)
    real, both = phones._live_code, asyncio.Barrier(2)

    async def live_code(conn):
        found = await real(conn)
        await both.wait()
        return found

    monkeypatch.setattr(phones, "_live_code", live_code)

    async def pair(name):
        async with database.get_db() as conn:
            return await phones.pair(conn, code, name)

    results = await asyncio.gather(pair("A"), pair("B"), return_exceptions=True)
    assert sorted(type(r).__name__ for r in results) == ["PairingError", "str"]
    assert await phones.count(db) == 1


async def test_a_refused_pairing_keeps_the_code_and_the_phones(db, client, token, monkeypatch):
    code = await phones.start_pairing(db)  # made while there was still room
    monkeypatch.setattr(phones, "MAX_PHONES", 1)
    r = await client.post("/phone/pair", data={"code": code, "name": "B"})
    assert r.status_code == 410 and "at most" in r.text
    assert await phones.live_code(db) == code and await phones.phone_for_token(db, token)


def test_the_pairing_code_is_kept_out_of_the_access_log():
    record = logging.LogRecord("uvicorn.access", logging.INFO, "", 0, "%s", None, None)
    record.args = ("1.2.3.4", "GET", "/phone/pair?code=secret", "1.1", 200)
    main.RedactOAuthQuery().filter(record)
    assert record.args[2] == "/phone/pair"


# --- Uploading ---


async def test_a_photo_reaches_the_school_inbox(db, phone, read):
    riley = (await _rows(db, "SELECT id FROM profiles WHERE name = 'Riley'"))[0]["id"]
    r = await phone.post(
        "/phone/upload", files=[_file("page1.png"), _file("page2.png", _png("red"))], data={"child_id": str(riley)}
    )
    assert r.status_code == 303 and r.headers["location"] == "/phone?sent=1"
    await imports.wait_for_background()

    assert len(read) == 1 and len(read[0].attachments) == 2 and read[0].child_hint == riley
    source = (await _rows(db, "SELECT * FROM import_sources"))[0]
    assert (source["kind"], source["status"], source["sent_from"]) == ("upload", "extracted", "Mum's phone")
    assert (await phones.list_phones(db))[0]["last_upload"]
    assert "Sent." in (await phone.get("/phone?sent=1")).text

    # Admin says which phone it came from, and still does once that's unpaired.
    await phones.revoke(db, (await phones.list_phones(db))[0]["id"])
    phone.cookies.set(admin.SESSION_COOKIE, create_session_token())
    assert "from Mum&#39;s phone" in (await phone.get("/admin?tab=school")).text


async def test_unpairing_during_a_slow_upload_drops_it(db, phone, read, monkeypatch):
    real = phone_routes.read_letter

    async def slow(request, **kw):
        letter = await real(request, **kw)
        await phones.revoke(db, (await phones.list_phones(db))[0]["id"])
        return letter

    monkeypatch.setattr(phone_routes, "read_letter", slow)
    r = await phone.post("/phone/upload", files=[_file()])
    assert r.headers["location"] == "/phone"
    assert read == [] and await _rows(db, "SELECT * FROM import_sources") == []


async def test_sending_a_failed_letter_again_names_the_new_sender(db, phone, read):
    ref = imports.content_ref("", [_png()])
    await db.execute(
        "INSERT INTO import_sources (kind, source_ref, status, sent_from) VALUES ('upload', ?, 'failed', 'Dad')", (ref,)
    )
    await db.commit()
    assert (await phone.post("/phone/upload", files=[_file()])).headers["location"] == "/phone?sent=1"
    await imports.wait_for_background()
    assert [r["sent_from"] for r in await _rows(db, "SELECT sent_from FROM import_sources")] == ["Mum's phone"]


async def test_a_nonsense_child_is_ignored(phone, read):
    r = await phone.post("/phone/upload", files=[_file()], data={"child_id": "9" * 5000})
    assert r.headers["location"] == "/phone?sent=1"
    await imports.wait_for_background()
    assert read[0].child_hint is None


async def test_the_phone_name_is_never_sent_to_claude(db):
    doc = imports.SourceDocument(kind="upload", source_ref="x", text="Trip", sent_from="Mum's phone")
    request = extraction.build_request(doc, [], await database.family_today(db))
    assert "Mum's phone" not in str(request)


async def test_upload_errors_come_back_to_the_phone(db, phone, read):
    async def sent(**kw):
        r = await phone.post("/phone/upload", **kw)
        assert r.status_code == 303
        return html.unescape((await phone.get(r.headers["location"])).text)

    assert "Take a photo or choose a file first." in await sent(files={"child_id": (None, "")})
    assert "isn't one the inbox can read" in await sent(files=[_file(data=b"hello there")])
    assert "at most 3 files" in await sent(files=[_file(f"{i}.png") for i in range(4)])
    assert read == [] and await _rows(db, "SELECT * FROM import_sources") == []

    assert "Sent." in await sent(files=[_file()])
    assert "wasn't added twice" in await sent(files=[_file()])
    await imports.wait_for_background()
    assert len(read) == 1


async def test_unknown_error_codes_show_nothing(phone):
    page = (await phone.get("/phone?error=<b>nope</b>")).text
    assert "nope" not in page and re.search(r'id="phone-error" role="alert" hidden', page)


async def test_without_an_api_key_the_page_says_so(phone):
    assert "Huddle can't read letters yet" in html.unescape((await phone.get("/phone")).text)


# --- Who may upload ---


async def test_an_unpaired_phone_sees_only_how_to_pair(client):
    r = await client.get("/phone")
    assert r.status_code == 403 and "isn't paired" in html.unescape(r.text)
    assert "Riley" not in r.text and "<form" not in r.text


@pytest.mark.parametrize("cookies", [{}, {phones.PHONE_COOKIE: "wrong"}, "admin"])
async def test_an_upload_without_a_paired_token_is_refused_unread(db, client, cookies):
    if cookies == "admin":  # an Admin session isn't a paired phone
        cookies = {admin.SESSION_COOKIE: create_session_token()}
    for name, value in cookies.items():
        client.cookies.set(name, value)
    sent = []

    async def body():
        for _ in range(20):
            sent.append(MB)
            yield b"\0" * MB

    r = await client.post("/phone/upload", content=body(), headers=MULTIPART)
    assert r.status_code == 303 and r.headers["location"] == "/phone"
    assert len(sent) <= 1
    assert await _rows(db, "SELECT * FROM import_sources") == []


async def test_the_route_checks_the_token_itself_too(db, client, monkeypatch):
    async def anyone(request):
        return True

    monkeypatch.setattr(upload_guard, "_is_paired_phone", anyone)
    r = await client.post("/phone/upload", files=[_file()])
    assert r.headers["location"] == "/phone" and await _rows(db, "SELECT * FROM import_sources") == []


async def test_bodies_are_capped(phone):
    assert upload_guard.body_cap("/phone/upload") == upload_guard.MAX_UPLOAD_BODY
    assert upload_guard.body_cap("/phone/pair") == upload_guard.MAX_FORM_BODY
    assert upload_guard.body_cap("/phonebook") is None
    big = {**MULTIPART, "content-length": str(26 * MB)}
    assert (await phone.post("/phone/upload", content=b"x", headers=big)).status_code == 413
    r = await phone.post("/phone/pair", data={"code": "x" * 70_000})
    assert r.status_code == 413


async def test_a_phone_token_opens_nothing_else(phone):
    for path in ("/admin?tab=school", "/admin/phones/status"):
        r = await phone.get(path)
        assert r.status_code == 303 and r.headers["location"].startswith("/admin/login")
    r = await phone.post("/admin/inbox/add", files=[_file()])
    assert r.headers["location"] == "/admin/login"


async def test_cross_site_uploads_are_refused(phone):
    r = await phone.post("/phone/upload", files=[_file()], headers={"origin": "http://evil.example"})
    assert r.status_code == 403


# --- Revoking ---


async def test_unpairing_stops_the_phone_at_once(db, phone):
    phone_id = (await phones.list_phones(db))[0]["id"]
    r = await phone.post(f"/admin/phones/{phone_id}/revoke")  # needs Admin
    assert r.headers["location"] == "/admin/login" and await phones.count(db) == 1

    phone.cookies.set(admin.SESSION_COOKIE, create_session_token())
    r = await phone.post(f"/admin/phones/{phone_id}/revoke")
    assert r.headers["location"] == "/admin?tab=school#phones"
    assert (await phone.get("/phone")).status_code == 403
    assert (await phone.post("/phone/upload", files=[_file()])).headers["location"] == "/phone"


@pytest.mark.parametrize("path, forced", [("/admin/change-pin", "0"), ("/admin/new-pin", "1")])
@pytest.mark.parametrize("ticked", [True, False])
async def test_a_pin_change_offers_to_unpair_every_phone(db, admin_client, token, path, forced, ticked):
    await database.set_setting(db, "pin_is_default", forced)
    await db.commit()
    form = "/admin/new-pin" if forced == "1" else "/admin?tab=system"
    assert "Also unpair the paired phone" in (await admin_client.get(form)).text
    await phones.start_pairing(db)

    data = {"new_pin": "1111", "confirm_pin": "1111", **({"unpair_phones": "true"} if ticked else {})}
    await admin_client.post(path, data=data)
    assert await phones.count(db) == 1  # a refused PIN changes nothing

    r = await admin_client.post(path, data={**data, "new_pin": "2580", "confirm_pin": "2580"})
    assert r.status_code == 303
    assert await phones.count(db) == (0 if ticked else 1)
    assert (await phones.live_code(db) is None) == ticked


async def test_no_phones_no_unpair_box(admin_client):
    assert "Also unpair" not in (await admin_client.get("/admin?tab=system")).text
