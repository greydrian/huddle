"""
Bidirectional Google Tasks sync for the shopping list and per-person task
lists. Runs on a schedule (app/scheduler.py) — never inline with a request,
so a slow/unreachable Google API never blocks the dashboard.

Two halves each cycle:
- push_pending_changes: drains sync_queue (rows written via queue_sync()
  on every local mutation — the "optimistic, offline-
  first" part) and pushes them to Google.
- reconcile_*: pulls each configured list's current state from Google and
  reconciles it against the local rows — this is what picks up changes
  made from the phone. Conflicts are last-write-wins by timestamp.

Lists can live in any Google account that does Tasks & shopping (spec 12.4),
so each cycle runs both halves account by account: an account that's
offline, or that Google refuses, stops only its own pushes and reconciles.

An account's lists are reconciled only after its share of the queue has
drained: reconciling while local changes are still pending would let
Google's stale view overwrite them (e.g. resurrect an item deleted offline).
"""

import asyncio
import json
import logging
from datetime import date, datetime, timezone

import httpx

from app import google_accounts, google_oauth, google_tasks, http_client, sync_status
from app.database import family_today, get_setting, set_setting

SHOPPING_TASKLIST_SETTING = "google_shopping_tasklist"
MAX_RETRY = 5
SYNC_START_KEY = "Google Tasks sync"

logger = logging.getLogger(__name__)


class _StopCycle(Exception):
    """Google is unreachable/rate-limiting/unauthorised for this account —
    stop its cycle and leave the queue untouched so nothing is lost; retry
    next cycle. Other accounts sync normally."""


def _parse_local_ts(s: str) -> datetime:
    return datetime.fromisoformat(s)


def _parse_google_ts(s: str) -> datetime:
    # Truncated to seconds to match SQLite's datetime('now') precision —
    # otherwise Google's milliseconds make every row look newer every cycle.
    return datetime.fromisoformat(s.replace("Z", "+00:00")).replace(tzinfo=None, microsecond=0)


def _google_due(rtask: dict) -> str | None:
    """Google's `due` as an ISO date. It carries no time ("...T00:00:00.000Z"
    is the date itself), so the date part is read as-is, not converted."""
    due = rtask.get("due")
    if not isinstance(due, str) or len(due) < 10:
        return None
    try:
        return date.fromisoformat(due[:10]).isoformat()
    except ValueError:
        return None


def _to_local_ts(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%d %H:%M:%S")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


async def get_shopping_tasklist(db) -> dict | None:
    raw = await get_setting(db, SHOPPING_TASKLIST_SETTING)
    if not raw:
        return None
    try:
        return json.loads(raw)
    except ValueError, TypeError:
        return None


async def set_shopping_tasklist(db, tasklist: dict):
    """{"id", "title", "account_id"}: the list and the Google account it's in."""
    await set_setting(db, SHOPPING_TASKLIST_SETTING, json.dumps(tasklist))
    await db.commit()


async def clear_shopping_tasklist(db):
    """Unlinks the shopping list (its items stay, on this display only)."""
    await db.execute("DELETE FROM app_settings WHERE key = ?", (SHOPPING_TASKLIST_SETTING,))
    await db.commit()


async def queue_sync(db, service: str, payload: dict) -> None:
    """Queue a local mutation for the next background push to Google.

    `service` is "shopping" or "tasks"; the payload identifies the row by id
    ("item_id" / "task_id"). A hard-deleted shopping item's payload must also
    carry {"action": "delete", "google_task_id", "tasklist_id", "account_id"},
    since its row is gone by the time the queue drains and the shopping list
    may have moved to another account. The caller commits."""
    await db.execute("INSERT INTO sync_queue (service, payload_json) VALUES (?, ?)", (service, json.dumps(payload)))


async def relink_shopping(db):
    """The shopping list was linked to a (different) Google list: forget old
    Google ids and queue every item so it's pushed to the new list, instead
    of reconcile treating them as "deleted on Google" and wiping them."""
    await db.execute("UPDATE shopping_items SET google_task_id = NULL")
    for row in await (await db.execute("SELECT id FROM shopping_items")).fetchall():
        await queue_sync(db, "shopping", {"item_id": row["id"]})
    await db.commit()


async def relink_profile(db, profile_id: int):
    """Same as relink_shopping, for one family member's task list."""
    await db.execute("UPDATE tasks SET google_task_id = NULL WHERE profile_id = ?", (profile_id,))
    rows = await (
        await db.execute("SELECT id FROM tasks WHERE profile_id = ? AND archived = 0", (profile_id,))
    ).fetchall()
    for row in rows:
        await queue_sync(db, "tasks", {"task_id": row["id"]})
    await db.commit()


async def detach_from_profile_list(db, task_id: int):
    """A task is moving to another family member: its Google copy lives on
    the old member's list. Leave an archived tombstone row there holding the
    old Google id, so the normal archived-task path deletes that copy (and
    reconcile re-queues rather than resurrects it if the delete fails), then
    forget the id so the task's next push inserts it into the new member's
    list. Call before changing profile_id; the caller queues the task and commits."""
    task = await (await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))).fetchone()
    if task is None or not task["google_task_id"]:
        return
    cursor = await db.execute(
        """INSERT INTO tasks (profile_id, title, google_task_id, archived, updated_at)
           VALUES (?, ?, ?, 1, datetime('now'))""",
        (task["profile_id"], task["title"], task["google_task_id"]),
    )
    await queue_sync(db, "tasks", {"task_id": cursor.lastrowid})
    await db.execute("UPDATE tasks SET google_task_id = NULL WHERE id = ?", (task_id,))


# --- Dormant lists (spec 12.6) ---------------------------------------------
# A list stays linked to the account it lives in, with every item's Google
# id, while that account has Tasks & shopping unticked or has been removed
# (google_accounts.soft_remove). Sync skips it and keeps its queued changes;
# ticking the job again, or adding the same account back, carries on where
# it left off, with nothing pushed or pulled twice. Lists in other accounts
# aren't affected. relink_* forgets every Google id, so it's only for linking
# a different list.


async def _adopt_unowned_links(db, access_token: str, account_id: int) -> None:
    """A list linked before accounts, with none recorded (migration 13 found
    no usable sign-in), waits like a dormant one until an account that really
    holds it syncs; that account is then written down as its own. Guessing
    would send its changes to an account that answers 404, losing them."""
    unowned = {
        row["google_tasklist_id"]
        for row in await (
            await db.execute(
                "SELECT google_tasklist_id FROM profiles WHERE google_tasklist_id IS NOT NULL AND google_account_id IS NULL"
            )
        ).fetchall()
    }
    link = await shopping_link(db)
    if link and link[0] is None:
        unowned.add(link[1])
    if not unowned:
        return
    found = unowned & {tl["id"] for tl in await google_tasks.fetch_tasklists(access_token)}
    for tasklist_id in found:
        await db.execute(
            "UPDATE profiles SET google_account_id = ? WHERE google_tasklist_id = ? AND google_account_id IS NULL",
            (account_id, tasklist_id),
        )
    await db.commit()
    tasklist = await get_shopping_tasklist(db)
    if tasklist and tasklist.get("account_id") is None and tasklist["id"] in found:
        await set_shopping_tasklist(db, {**tasklist, "account_id": account_id})


def tasklist_key(account_id: int, tasklist_id: str) -> str:
    """A list as Admin's forms name it: "<account id>:<list id>"."""
    return google_oauth.calendar_key(account_id, tasklist_id)


def split_tasklist_key(key: str) -> tuple[int, str] | None:
    return google_oauth.split_calendar_key(key)


async def shopping_link(db) -> tuple[int | None, str] | None:
    """(account id, list id) the shopping list is linked to, or None. The
    account is None while it isn't known (_adopt_unowned_links)."""
    tasklist = await get_shopping_tasklist(db)
    return (tasklist.get("account_id"), tasklist["id"]) if tasklist else None


async def profile_link(db, profile_id: int) -> tuple[int | None, str] | None:
    """(account id, list id) a family member's tasks are linked to, or None;
    the account as in shopping_link."""
    row = await (
        await db.execute("SELECT google_tasklist_id, google_account_id FROM profiles WHERE id = ?", (profile_id,))
    ).fetchone()
    if row is None or not row["google_tasklist_id"]:
        return None
    return row["google_account_id"], row["google_tasklist_id"]


async def lists_in(db, account: dict) -> tuple[list[dict], dict | None]:
    """(profiles whose task list is in this account, the shopping list if it
    is), whether it syncs now or is dormant."""
    profiles = await (
        await db.execute(
            """SELECT id, name, google_tasklist_id FROM profiles
               WHERE google_tasklist_id IS NOT NULL AND google_account_id = ? ORDER BY sort_order""",
            (account["id"],),
        )
    ).fetchall()
    link = await shopping_link(db)
    shopping = await get_shopping_tasklist(db) if link and link[0] == account["id"] else None
    return [dict(p) for p in profiles], shopping


# --- Push: local mutation -> Google -------------------------------------


async def _destination(db, service: str, payload: dict) -> tuple[int | None, str] | None:
    """(account id, list id) a queued change goes to, looked up now rather
    than when it was queued, or None when there's nothing to push: the row is
    gone (a deletion has its own queue row), it never reached Google, or its
    list isn't linked (relink_* backfills everything on link)."""
    if service == "shopping":
        if payload.get("action") == "delete":
            if not payload.get("google_task_id"):
                return None
            link = await shopping_link(db)
            named = payload.get("tasklist_id")
            if not named or (link and link[1] == named):
                return link  # still the current list (or queued before deletions named theirs)
            return payload.get("account_id"), named
        item = await (
            await db.execute("SELECT 1 FROM shopping_items WHERE id = ?", (payload.get("item_id"),))
        ).fetchone()
        return await shopping_link(db) if item else None
    if service == "tasks":
        task = await (
            await db.execute(
                "SELECT profile_id, archived, google_task_id FROM tasks WHERE id = ?", (payload.get("task_id"),)
            )
        ).fetchone()
        if task is None or (task["archived"] and not task["google_task_id"]):
            return None
        return await profile_link(db, task["profile_id"])
    return None


async def waiting_by_account(db) -> dict[int | None, int]:
    """How many queued changes wait for each account, dormant ones included."""
    counts: dict[int | None, int] = {}
    for row in await (await db.execute("SELECT service, payload_json FROM sync_queue")).fetchall():
        destination = await _destination(db, row["service"], json.loads(row["payload_json"]))
        if destination is not None:
            counts[destination[0]] = counts.get(destination[0], 0) + 1
    return counts


async def _push_shopping_change(db, access_token: str, tasklist_id: str, payload: dict):
    if payload.get("action") == "delete":
        await google_tasks.delete_task(access_token, tasklist_id, payload["google_task_id"])
        return

    item_id = payload.get("item_id")
    item = await (await db.execute("SELECT * FROM shopping_items WHERE id = ?", (item_id,))).fetchone()
    if item is None:
        return  # deleted locally since this row was queued; the delete has its own row

    if item["google_task_id"]:
        try:
            await google_tasks.update_task(
                access_token,
                tasklist_id,
                item["google_task_id"],
                title=item["title"],
                completed=bool(item["is_checked"]),
            )
            return
        except httpx.HTTPStatusError as exc:
            # "revive": something was just added on the wall into this row
            # (shopping.add_item), so if the family deleted the task in Google
            # Tasks meanwhile, the new item must not vanish with it: it goes
            # back as a new task. Any other change to a deleted task is
            # dropped, and reconcile removes the row.
            if not (payload.get("revive") and exc.response.status_code in (404, 410)):
                raise
    remote = await google_tasks.insert_task(
        access_token, tasklist_id, item["title"], completed=bool(item["is_checked"])
    )
    # The list can be changed in Admin, or the item deleted, while Google
    # answers. This id means nothing on another list (reconcile would take
    # the item for deleted there), so then take the copy back instead.
    link = await shopping_link(db)
    kept = 0
    if link and link[1] == tasklist_id:
        cursor = await db.execute("UPDATE shopping_items SET google_task_id = ? WHERE id = ?", (remote["id"], item_id))
        kept = cursor.rowcount
    if not kept:
        await db.commit()  # never hold the write lock while Google answers
        await google_tasks.delete_task(access_token, tasklist_id, remote["id"])


async def _push_task_change(db, access_token: str, tasklist_id: str, payload: dict):
    task_id = payload.get("task_id")
    task = await (await db.execute("SELECT * FROM tasks WHERE id = ?", (task_id,))).fetchone()
    if task is None:
        return

    if task["archived"]:
        if task["google_task_id"]:
            await google_tasks.delete_task(access_token, tasklist_id, task["google_task_id"])
        return

    if task["google_task_id"]:
        await google_tasks.update_task(
            access_token,
            tasklist_id,
            task["google_task_id"],
            title=task["title"],
            completed=bool(task["is_completed"]),
        )
    else:
        remote = await google_tasks.insert_task(
            access_token,
            tasklist_id,
            task["title"],
            completed=bool(task["is_completed"]),
        )
        # As for shopping: only if the task is still on this list (it can be
        # moved to someone else's while Google answers).
        cursor = await db.execute(
            """UPDATE tasks SET google_task_id = ? WHERE id = ?
                 AND profile_id IN (SELECT id FROM profiles WHERE google_tasklist_id = ?)""",
            (remote["id"], task_id, tasklist_id),
        )
        if not cursor.rowcount:
            await db.commit()  # never hold the write lock while Google answers
            await google_tasks.delete_task(access_token, tasklist_id, remote["id"])


def _is_transient(exc: httpx.HTTPError) -> bool:
    if isinstance(exc, httpx.TransportError):
        return True
    status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 0
    return status in (401, 403, 408, 429) or status >= 500


async def push_pending_changes(db, access_token: str, account_id: int | None = None):
    """Raises _StopCycle (queue untouched) when Google is unreachable,
    rate-limiting, or refusing auth — those are never counted as retries,
    so an outage can't burn through MAX_RETRY and silently drop changes.
    `account_id` is the account syncing: changes for lists in any other
    account (syncing on its own turn, or dormant) stay queued. None pushes
    everything with this token."""
    rows = await (await db.execute("SELECT * FROM sync_queue ORDER BY id")).fetchall()
    for row in rows:
        payload = json.loads(row["payload_json"])
        destination = await _destination(db, row["service"], payload)
        if destination is not None and account_id is not None and destination[0] != account_id:
            continue
        try:
            if destination is not None and row["service"] == "shopping":
                await _push_shopping_change(db, access_token, destination[1], payload)
            elif destination is not None:
                await _push_task_change(db, access_token, destination[1], payload)
            await db.execute("DELETE FROM sync_queue WHERE id = ?", (row["id"],))
        except httpx.HTTPError as exc:
            if _is_transient(exc):
                await db.commit()
                raise _StopCycle from exc
            status = exc.response.status_code if isinstance(exc, httpx.HTTPStatusError) else 0
            new_count = row["retry_count"] + 1
            if status in (400, 404, 410) or new_count >= MAX_RETRY:
                # Permanently rejected (or gone on Google's side) — reconcile
                # will re-align the two sides from Google's current state.
                logger.warning(
                    "Dropping queued %s sync change %s (%s): %s",
                    row["service"],
                    row["id"],
                    "rejected" if status in (400, 404, 410) else "out of retries",
                    http_client.describe(exc),
                )
                await db.execute("DELETE FROM sync_queue WHERE id = ?", (row["id"],))
            else:
                await db.execute("UPDATE sync_queue SET retry_count = ? WHERE id = ?", (new_count, row["id"]))
        await db.commit()


# --- Reconcile: Google -> local -------------------------------------------


async def reconcile_shopping(db, access_token: str, account_id: int | None = None):
    link = await shopping_link(db)
    if link is None or (account_id is not None and link[0] != account_id):
        return

    remote_tasks = await google_tasks.fetch_tasks(access_token, link[1])
    if await shopping_link(db) != link:
        return  # linked to another list while Google answered: these aren't its items
    remote_by_id = {t["id"]: t for t in remote_tasks}

    local_rows = await (await db.execute("SELECT * FROM shopping_items")).fetchall()
    local_by_gid = {r["google_task_id"]: r for r in local_rows if r["google_task_id"]}

    for gid, rtask in remote_by_id.items():
        remote_completed = rtask.get("status") == "completed"
        remote_title = rtask.get("title") or "(untitled)"
        remote_updated = _parse_google_ts(rtask["updated"])

        if gid in local_by_gid:
            local = local_by_gid[gid]
            if remote_updated > _parse_local_ts(local["updated_at"]):
                await db.execute(
                    "UPDATE shopping_items SET title = ?, is_checked = ?, updated_at = ? WHERE id = ?",
                    (remote_title, int(remote_completed), _to_local_ts(remote_updated), local["id"]),
                )
        elif rtask.get("title"):  # Google keeps blank placeholder tasks around; skip them
            await db.execute(
                "INSERT INTO shopping_items (title, is_checked, google_task_id, updated_at) VALUES (?, ?, ?, ?)",
                (remote_title, int(remote_completed), gid, _to_local_ts(remote_updated)),
            )

    for gid, local in local_by_gid.items():
        if gid not in remote_by_id:
            await db.execute("DELETE FROM shopping_items WHERE id = ?", (local["id"],))

    await db.commit()


async def reconcile_profile_tasks(db, access_token: str, profile, account_id: int | None = None):
    link = await profile_link(db, profile["id"])
    if link is None or (account_id is not None and link[0] != account_id):
        return

    remote_tasks = await google_tasks.fetch_tasks(access_token, link[1])
    if await profile_link(db, profile["id"]) != link:
        return  # linked to another list while Google answered: these aren't its tasks
    remote_by_id = {t["id"]: t for t in remote_tasks}

    # Archived rows included: otherwise an archived task whose Google copy
    # still exists looks brand new and gets re-inserted as a duplicate.
    local_rows = await (await db.execute("SELECT * FROM tasks WHERE profile_id = ?", (profile["id"],))).fetchall()
    local_by_gid = {r["google_task_id"]: r for r in local_rows if r["google_task_id"]}
    today = (await family_today(db)).isoformat()

    for gid, rtask in remote_by_id.items():
        remote_completed = rtask.get("status") == "completed"
        remote_title = rtask.get("title") or "(untitled)"
        remote_updated = _parse_google_ts(rtask["updated"])
        completed_at = _now_iso() if remote_completed else None

        local = local_by_gid.get(gid)
        if local is not None and local["archived"]:
            # Removed here but still on Google (its delete push was dropped):
            # re-queue the delete rather than resurrecting it.
            payload = json.dumps({"task_id": local["id"]})
            already = await (
                await db.execute("SELECT 1 FROM sync_queue WHERE service = 'tasks' AND payload_json = ?", (payload,))
            ).fetchone()
            if not already:
                await queue_sync(db, "tasks", {"task_id": local["id"]})
        elif local is not None:
            if remote_updated > _parse_local_ts(local["updated_at"]):
                # A due date changed on the phone moves the carry-over date too.
                await db.execute(
                    """UPDATE tasks SET title = ?, is_completed = ?, completed_at = ?, updated_at = ?,
                           due_on = COALESCE(?, due_on)
                       WHERE id = ?""",
                    (
                        remote_title,
                        int(remote_completed),
                        completed_at,
                        _to_local_ts(remote_updated),
                        _google_due(rtask),
                        local["id"],
                    ),
                )
        elif rtask.get("title"):
            # due_on (local, for carry-over labels) is the day it arrived here,
            # or Google's own due date if that's later: linking a list with old
            # past-due tasks mustn't flood the wall with "late" labels.
            google_due = _google_due(rtask)
            await db.execute(
                """INSERT INTO tasks (profile_id, google_task_id, title, is_completed, completed_at, updated_at,
                                      due_on)
                   VALUES (?, ?, ?, ?, ?, ?, ?)""",
                (
                    profile["id"],
                    gid,
                    remote_title,
                    int(remote_completed),
                    completed_at,
                    _to_local_ts(remote_updated),
                    max(google_due, today) if google_due else today,
                ),
            )

    for gid, local in local_by_gid.items():
        if gid not in remote_by_id and not local["archived"]:
            await db.execute("UPDATE tasks SET archived = 1 WHERE id = ?", (local["id"],))

    await db.commit()


# --- Orchestration ---------------------------------------------------------

# Held for a whole cycle. The scheduler's max_instances=1 only stops two
# scheduled runs overlapping; Admin's "Sync now" is a second caller, and two
# cycles pushing the same queue rows would create duplicate Google tasks.
_sync_lock = asyncio.Lock()


def sync_in_progress() -> bool:
    return _sync_lock.locked()


async def run_sync(db) -> bool:
    """One sync cycle. False (and nothing done) when a cycle is already
    running — that cycle covers whatever this one would have done."""
    if _sync_lock.locked():
        return False
    async with _sync_lock:
        await _run_cycle(db)
    return True


async def _record_status(record, db, *args) -> bool:
    """Writes the cycle's sync_status row. The sync work itself is already
    committed, so a failure here (e.g. "database is locked") must not turn
    the cycle into an error: a WARNING, and the next cycle writes it again."""
    try:
        return bool(await record(db, *args))
    except Exception as exc:
        logger.warning("Couldn't save the sync status: %s", type(exc).__name__)
        return False


async def _rollback(db):
    """Nothing half-done from a failed step is kept."""
    try:
        await db.rollback()
    except Exception as exc:
        logger.warning("Rollback after a failed sync cycle failed: %s", type(exc).__name__)


async def _run_cycle(db):
    """Never raises (short of cancellation): the scheduler job and Admin's
    "Sync now" both just want the cycle done and its outcome recorded."""
    try:
        accounts = await google_accounts.job_accounts(db, "tasks")
    except Exception as exc:
        # No account to record it on: Admin shows "Sync not running" if it lasts.
        http_client.report_failure(
            logger, SYNC_START_KEY, "Google Tasks sync couldn't start: %s", type(exc).__name__, exc_info=exc
        )
        return
    http_client.report_success(logger, SYNC_START_KEY)
    for account in accounts:
        await _sync_account(db, account["id"])


async def _sync_account(db, account_id: int):
    """One account's cycle: its waiting changes (a list back from dormant
    included), then its lists. Whatever goes wrong is recorded on this
    account and never stops the others. Never raises, like _run_cycle."""
    outage_key = f"Google account {account_id}: Tasks sync"
    attention_key = f"Google account {account_id}: Tasks sync access"
    error_key = f"Google account {account_id}: Tasks sync (unexpected error)"
    try:
        # Read again: Admin may have changed it while the account before synced.
        account = await google_accounts.get(db, account_id)
        # Ticked AND granted: Google may still hold an old grant for an unticked job.
        if account is None or not google_accounts.job_ready(account, "tasks"):
            return  # Admin and the dot say so from the account itself
        access_token = await google_oauth.get_valid_access_token(db, account_id)
        if not access_token:
            return
        await _adopt_unowned_links(db, access_token, account_id)
        await push_pending_changes(db, access_token, account_id)
        await reconcile_shopping(db, access_token, account_id)
        profiles, _shopping = await lists_in(db, account)
        for profile in profiles:
            await reconcile_profile_tasks(db, access_token, profile, account_id)
    except (_StopCycle, httpx.HTTPError) as exc:
        # Offline, rate-limited, or the token lacks the `tasks` scope (needs
        # a reconnect) — skip this cycle; the next one retries. Logged once
        # per outage, not once a minute.
        cause = exc.__cause__ if isinstance(exc, _StopCycle) and exc.__cause__ else exc
        http_client.report_failure(
            logger,
            outage_key,
            "Google account %d: Tasks sync failing; retrying every cycle: %s",
            account_id,
            http_client.describe(cause),
        )
        await _rollback(db)
        if sync_status.error_code(cause) == "offline":
            await _record_status(google_accounts.note_check, db, account_id, False)
        if await _record_status(sync_status.record_failure, db, account_id, cause):
            # The same 401/403 for ATTENTION_AFTER cycles: not a blip any
            # more. Still never drops queue rows — they push once reconnected.
            http_client.report_failure(
                logger,
                attention_key,
                "Google account %d: Tasks sync needs attention: Google refused access (%s) for %d cycles "
                "in a row; reconnect in Admin",
                account_id,
                http_client.describe(cause),
                sync_status.ATTENTION_AFTER,
            )
    except Exception as exc:
        # Not Google: a bug (e.g. a KeyError on an odd task) or SQLite
        # ("database is locked"). Swallowed rather than raised, so neither the
        # scheduler nor Sync now errors out, but recorded as "error" (never
        # towards needs-attention) so the dot turns amber if it persists.
        # Traceback logged once per outage; it's not an httpx error, so it
        # carries no request URL.
        http_client.report_failure(
            logger,
            error_key,
            "Google account %d: Tasks sync failing with an unexpected error: %s",
            account_id,
            type(exc).__name__,
            exc_info=exc,
        )
        await _rollback(db)
        await _record_status(sync_status.record_failure, db, account_id, exc)
    else:
        for key in (outage_key, attention_key, error_key):
            http_client.report_success(logger, key)
        await _record_status(google_accounts.note_check, db, account_id, True)
        await _record_status(sync_status.record_success, db, account_id)
