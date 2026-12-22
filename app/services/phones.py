"""
Paired phones (assistant spec A1, sections 2 and 5): the only devices that
can open the phone upload page (/phone, routers/phone.py).

Admin → School → Phones makes a pairing code, shown as a QR code: random,
single use and valid for PAIRING_MINUTES. One code is live at a time (a new
one replaces it). The phone swaps it for a long random device token in a
cookie; only the token's hash is stored, so neither the database nor a
backup can be used to upload. Revoking a phone deletes its row, and its
token stops working at once.
"""

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta

from app.database import family_timezone, get_setting, set_setting
from app.security import decrypt_token_json, encrypt_token_json

PHONE_COOKIE = "phone_token"
PAIRING_MINUTES = 5
MAX_PHONES = 10
MAX_NAME = 40
DEFAULT_NAME = "Phone"
# The live code and its expiry, encrypted (Admin re-shows the QR code on a
# reload, so a hash wouldn't do). Useless once used or expired.
PAIRING_SETTING = "phone_pairing"


class PairingError(ValueError):
    """`code` is "expired" (or used, replaced, never valid) or "full"."""

    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def _now() -> datetime:
    return datetime.now(UTC)


def _hash(token: str) -> str:
    # Plain SHA-256 is enough: the token is 256 random bits, not a password.
    return hashlib.sha256(token.encode()).hexdigest()


def clean_name(name: str | None) -> str:
    return " ".join((name or "").split())[:MAX_NAME].strip() or DEFAULT_NAME


# --- Pairing ---


async def start_pairing(db) -> str:
    """A new pairing code, replacing any live one."""
    if await count(db) >= MAX_PHONES:
        raise PairingError("full")
    code = secrets.token_urlsafe(32)
    expires_at = _now() + timedelta(minutes=PAIRING_MINUTES)
    await set_setting(db, PAIRING_SETTING, encrypt_token_json({"code": code, "expires_at": expires_at.isoformat()}))
    await db.commit()
    return code


async def _live_code(db) -> tuple[str, str] | None:
    """(the live code, its stored setting), or None."""
    stored = await get_setting(db, PAIRING_SETTING)
    pairing = decrypt_token_json(stored) if stored else None
    if not pairing or datetime.fromisoformat(pairing["expires_at"]) <= _now():
        return None
    return pairing["code"], stored


async def live_code(db) -> str | None:
    live = await _live_code(db)
    return live[0] if live else None


async def code_is_live(db, code: str) -> bool:
    live = await live_code(db)
    return live is not None and hmac.compare_digest(live.encode(), code.encode())


async def pair(db, code: str, name: str | None, old_token: str | None = None) -> str:
    """Swaps a live code for a new device token. A phone that was already
    paired (old_token) is replaced rather than listed twice."""
    live = await _live_code(db)
    if live is None or not hmac.compare_digest(live[0].encode(), code.encode()):
        raise PairingError("expired")
    # Matching the stored value makes it single use: of two phones scanning
    # the same code, only one deletes the row.
    used = await db.execute("DELETE FROM app_settings WHERE key = ? AND value = ?", (PAIRING_SETTING, live[1]))
    if used.rowcount != 1:
        await db.rollback()
        raise PairingError("expired")
    if old_token:
        await db.execute("DELETE FROM paired_phones WHERE token_hash = ?", (_hash(old_token),))
    if await count(db) >= MAX_PHONES:
        await db.rollback()
        raise PairingError("full")
    token = secrets.token_urlsafe(32)
    await db.execute(
        "INSERT INTO paired_phones (name, token_hash, paired_at) VALUES (?, ?, ?)",
        (clean_name(name), _hash(token), _now().isoformat()),
    )
    await db.commit()
    return token


# --- Paired phones ---


async def phone_for_token(db, token: str | None) -> dict | None:
    """The paired phone holding this token, or None."""
    if not token:
        return None
    row = await (
        await db.execute("SELECT id, name FROM paired_phones WHERE token_hash = ?", (_hash(token),))
    ).fetchone()
    return dict(row) if row else None


async def note_upload(db, phone_id: int) -> None:
    await db.execute("UPDATE paired_phones SET last_upload_at = ? WHERE id = ?", (_now().isoformat(), phone_id))
    await db.commit()


async def count(db) -> int:
    return (await (await db.execute("SELECT COUNT(*) FROM paired_phones")).fetchone())[0]


async def list_phones(db) -> list[dict]:
    """Admin's list, with the dates as family-local days."""
    timezone = await family_timezone(db)

    def day(stamp: str | None) -> str | None:
        if not stamp:
            return None
        local = datetime.fromisoformat(stamp).astimezone(timezone)
        return f"{local.day} {local:%b %Y}"

    rows = await (
        await db.execute("SELECT id, name, paired_at, last_upload_at FROM paired_phones ORDER BY id")
    ).fetchall()
    return [
        {"id": r["id"], "name": r["name"], "paired": day(r["paired_at"]), "last_upload": day(r["last_upload_at"])}
        for r in rows
    ]


async def revoke(db, phone_id: int) -> None:
    await db.execute("DELETE FROM paired_phones WHERE id = ?", (phone_id,))
    await db.commit()


async def revoke_all(db) -> None:
    """Every phone, and any code still on show. The caller commits."""
    await db.execute("DELETE FROM paired_phones")
    await db.execute("DELETE FROM app_settings WHERE key = ?", (PAIRING_SETTING,))
