"""Dormant task lists (spec 12.2, 12.4, 12.6): unticking Tasks & shopping
or removing the account keeps its list links and Google ids; local changes
keep queueing and wait; re-ticking or adding the same account back pushes
them, then reconciles, with nothing duplicated or resurrected on either side.

Then lists in several accounts at once (spec 12.4): each account syncs its
own, with its own token, and one account's trouble stops only its own."""

import itertools
import json
import re
import time
from urllib.parse import unquote

import httpx
import pytest

from app import database, google_accounts, google_oauth, google_tasks, migrations, sync_status, task_sync
from app.services import accounts, shopping, tasks
from tests.helpers import fetch_rows

RILEY, JAMIE = 3, 4
OLD = "2026-01-01T00:00:00.000Z"
TASKS_URL = re.compile(r"https://tasks\.googleapis\.com/tasks/v1/lists/([^/]+)/tasks(?:/([^/?]+))?")
ALL_JOBS = ["calendars", "tasks", "school_email", "write_events"]


class FakeTasks:
    """Google Tasks for a few lists: {list id: {task id: task}}, with every
    insert counted (a duplicate would be a second insert). With `owners`
    ({list id: access token}), any other token gets Google's 404. `down`
    maps an access token to what Google answers it with instead."""

    def __init__(self, lists: dict[str, list[tuple[str, str]]], owners: dict[str, str] | None = None):
        self.owners = owners or {}
        self.down: dict[str, httpx.Response | Exception] = {}
        self.lists = {
            list_id: {gid: {"id": gid, "title": title, "status": "needsAction", "updated": OLD} for gid, title in items}
            for list_id, items in lists.items()
        }
        self.inserts: list[tuple[str, str]] = []
        self._ids = itertools.count(100)

    def __call__(self, request: httpx.Request) -> httpx.Response:
        match = TASKS_URL.match(str(request.url))
        assert match, request.url
        list_id, task_id = unquote(match.group(1)), match.group(2)
        token = request.headers["Authorization"].removeprefix("Bearer ")
        if (trouble := self.down.get(token)) is not None:
            if isinstance(trouble, Exception):
                raise trouble
            return trouble
        if self.owners.get(list_id, token) != token:
            return httpx.Response(404)
        tasklist = self.lists.setdefault(list_id, {})
        now = time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime(time.time() + 5))
        if request.method == "GET":
            return httpx.Response(200, json={"items": list(tasklist.values())})
        if request.method == "POST":
            body = json.loads(request.content)
            gid = f"g{next(self._ids)}"
            tasklist[gid] = {"id": gid, "title": body["title"], "status": body["status"], "updated": now}
            self.inserts.append((list_id, body["title"]))
            return httpx.Response(200, json=tasklist[gid])
        if request.method == "PATCH":
            tasklist[task_id].update(json.loads(request.content), updated=now)
            return httpx.Response(200, json=tasklist[task_id])
        if request.method == "DELETE":
            tasklist.pop(task_id, None)
            return httpx.Response(204)
        raise AssertionError(request.method)

    def titles(self, list_id: str) -> list[tuple[str, str]]:
        return sorted((t["title"], t["status"]) for t in self.lists[list_id].values())


@pytest.fixture
async def synced(db, google):
    """The family account does every job; Riley's list and the shopping list
    are linked in it and in step with Google."""
    tokens = {
        "access_token": "tok",
        "refresh_token": "r",
        "expires_at": time.time() + 3600,
        "scope": google_oauth.SCOPES,
    }
    await google_oauth.store_tokens(db, tokens, "family@example.com")
    fake = FakeTasks({"list-riley": [("g1", "Feed cat")], "shop": [("s1", "Milk"), ("s2", "Eggs")]})
    google.route(url__regex=TASKS_URL.pattern).mock(side_effect=fake)
    await db.execute(
        "UPDATE profiles SET google_tasklist_id = 'list-riley', google_account_id = 1 WHERE id = ?", (RILEY,)
    )
    await db.execute(
        "INSERT INTO tasks (profile_id, title, google_task_id, updated_at) VALUES (?, 'Feed cat', 'g1', '2026-01-01 00:00:00')",
        (RILEY,),
    )
    await db.execute(
        "INSERT INTO shopping_items (title, google_task_id, updated_at) VALUES "
        "('Milk', 's1', '2026-01-01 00:00:00'), ('Eggs', 's2', '2026-01-01 00:00:00')"
    )
    await db.commit()
    await task_sync.set_shopping_tasklist(db, {"id": "shop", "title": "Shopping", "account_id": 1})
    assert await task_sync.run_sync(db)
    assert fake.inserts == []
    return fake


async def _local(db):
    task_rows = await (
        await db.execute("SELECT title, google_task_id, is_completed FROM tasks WHERE archived = 0 ORDER BY id")
    ).fetchall()
    item_rows = await (await db.execute("SELECT title, google_task_id FROM shopping_items ORDER BY id")).fetchall()
    return [tuple(r) for r in task_rows], [tuple(r) for r in item_rows]


async def _queued(db) -> int:
    return (await (await db.execute("SELECT COUNT(*) FROM sync_queue")).fetchone())[0]


async def test_remove_then_add_the_same_account_back_duplicates_nothing(admin_client, db, google, synced):
    before = await _local(db)
    google.post(url__startswith=google_oauth.REVOKE_ENDPOINT).respond(200)
    await admin_client.post("/admin/google/accounts/1/remove")
    assert await _local(db) == before  # every link and Google id kept

    # Added back through Add account: the same `sub`, so the same row comes back.
    start = await admin_client.post("/admin/google/accounts", data={"owner": "family", "job": ALL_JOBS})
    google.post(google_oauth.TOKEN_ENDPOINT).respond(
        200, json={"access_token": "tok", "refresh_token": "r2", "expires_in": 3600, "scope": google_oauth.SCOPES}
    )
    google.get(google_oauth.USERINFO_ENDPOINT).respond(
        200, json={"email": "family@example.com", "sub": "local:family@example.com"}
    )
    state = start.cookies["google_oauth_state"]
    await admin_client.get("/admin/google/callback", params={"code": "c", "state": state})
    assert [a["id"] for a in await google_accounts.list_accounts(db)] == [1]

    await task_sync.run_sync(db)
    await task_sync.run_sync(db)

    assert synced.inserts == []  # nothing pushed again...
    assert await _local(db) == before  # ...or pulled back in
    assert synced.titles("list-riley") == [("Feed cat", "needsAction")]
    assert synced.titles("shop") == [("Eggs", "needsAction"), ("Milk", "needsAction")]


async def test_untick_then_re_tick_tasks_duplicates_nothing(admin_client, db, synced):
    before = await _local(db)
    await admin_client.post("/admin/google/accounts/1/edit", data={"owner": "family", "job": ["calendars"]})
    await task_sync.run_sync(db)  # no account does Tasks: nothing touches Google
    await admin_client.post("/admin/google/accounts/1/edit", data={"owner": "family", "job": ALL_JOBS})
    await task_sync.run_sync(db)
    assert synced.inserts == []
    assert await _local(db) == before


async def test_relinking_the_same_list_clears_no_google_ids(admin_client, db, google, synced):
    google.get("https://tasks.googleapis.com/tasks/v1/users/@me/lists").respond(
        200, json={"items": [{"id": "list-riley", "title": "Riley"}, {"id": "shop", "title": "Shopping"}]}
    )
    before = await _local(db)
    await admin_client.post("/admin/google/task-lists", data={f"tasklist_{RILEY}": "1:list-riley"})
    await admin_client.post("/admin/google/shopping-list", data={"tasklist_id": "1:shop"})
    assert await _local(db) == before and await _queued(db) == 0
    await task_sync.run_sync(db)
    assert synced.inserts == []


async def test_changes_made_while_dormant_wait_and_reach_google_once(admin_client, db, synced):
    """Correction A: untick, add a one-off, tick a task and delete a shopping
    item, re-tick, sync: Google gets all three, nothing doubled or revived."""
    await admin_client.post("/admin/google/accounts/1/edit", data={"owner": "family", "job": ["calendars"]})
    tasks.reset_rate_limit()
    await tasks.quick_add(db, RILEY, "Pack bag")  # queued: a dormant link still counts as linked
    feed_cat = (await (await db.execute("SELECT id FROM tasks WHERE title = 'Feed cat'")).fetchone())["id"]
    await tasks.toggle_task(db, feed_cat)
    milk = (await (await db.execute("SELECT id FROM shopping_items WHERE title = 'Milk'")).fetchone())["id"]
    await shopping.delete_item(db, milk)
    assert await _queued(db) == 3
    await task_sync.run_sync(db)  # nothing is dropped while dormant
    assert await _queued(db) == 3

    await admin_client.post("/admin/google/accounts/1/edit", data={"owner": "family", "job": ALL_JOBS})
    await task_sync.run_sync(db)
    await task_sync.run_sync(db)

    assert await _queued(db) == 0
    assert synced.inserts == [("list-riley", "Pack bag")]  # the one-off, once
    assert synced.titles("list-riley") == [("Feed cat", "completed"), ("Pack bag", "needsAction")]
    assert synced.titles("shop") == [("Eggs", "needsAction")]  # deleted, not revived
    task_rows, item_rows = await _local(db)
    assert sorted((t[0], t[2]) for t in task_rows) == [("Feed cat", 1), ("Pack bag", 0)]
    assert [i[0] for i in item_rows] == ["Eggs"]


async def test_a_dormant_lists_changes_wait_while_another_account_does_tasks(db, synced):
    await google_accounts.update(db, 1, None, ["calendars"])
    other = {"access_token": "tok-2", "refresh_token": "r-2", "expires_at": time.time() + 3600}
    other["scope"] = f"{google_oauth.TASKS_SCOPE} openid email"
    await google_oauth.store_tokens(db, other, "other@example.com")
    assert (await google_accounts.job_account(db, "tasks"))["id"] == 2
    feed_cat = (await (await db.execute("SELECT id FROM tasks WHERE title = 'Feed cat'")).fetchone())["id"]
    await tasks.toggle_task(db, feed_cat)

    await task_sync.run_sync(db)

    assert await _queued(db) == 1  # kept for account 1's list, not pushed through account 2
    assert synced.titles("list-riley") == [("Feed cat", "needsAction")]


async def test_removing_keeps_the_dormant_links_on_the_kept_row(db, google, synced):
    google.post(url__startswith=google_oauth.REVOKE_ENDPOINT).respond(200)
    await accounts.remove(db, 1)
    row = await (
        await db.execute("SELECT google_account_id, google_tasklist_id FROM profiles WHERE id = ?", (RILEY,))
    ).fetchone()
    assert tuple(row) == (1, "list-riley")
    assert (await task_sync.get_shopping_tasklist(db))["account_id"] == 1


# --- Lists in several accounts (spec 12.4) -------------------------------------------------

OFFLINE = httpx.ConnectError("offline")


@pytest.fixture
async def two_synced(db, google):
    """Account 1 (Family) has the shopping list and Riley's; account 2
    (Jamie's own) has Jamie's. All in step with Google."""
    for n, (email, owner) in enumerate((("family@example.com", None), ("jamie@example.com", JAMIE)), start=1):
        tokens = {
            "access_token": f"tok-{n}",
            "refresh_token": f"r-{n}",
            "expires_at": time.time() + 3600,
            "scope": f"{google_oauth.TASKS_SCOPE} openid email",
        }
        assert await google_oauth.store_tokens(db, tokens, email, owner) == n
    fake = FakeTasks(
        {"shop": [("s1", "Milk"), ("s2", "Eggs")], "list-riley": [("g1", "Feed cat")], "list-jamie": [("j1", "Piano")]},
        owners={"shop": "tok-1", "list-riley": "tok-1", "list-jamie": "tok-2", "shop-2": "tok-2"},
    )
    google.route(url__regex=TASKS_URL.pattern).mock(side_effect=fake)
    await db.execute(
        "UPDATE profiles SET google_tasklist_id = 'list-riley', google_account_id = 1 WHERE id = ?", (RILEY,)
    )
    await db.execute(
        "UPDATE profiles SET google_tasklist_id = 'list-jamie', google_account_id = 2 WHERE id = ?", (JAMIE,)
    )
    await db.commit()
    await task_sync.set_shopping_tasklist(db, {"id": "shop", "title": "Shopping", "account_id": 1})
    assert await task_sync.run_sync(db)
    assert fake.inserts == []
    task_rows, item_rows = await _local(db)
    assert sorted(t[:2] for t in task_rows) == [("Feed cat", "g1"), ("Piano", "j1")]
    assert item_rows == [("Milk", "s1"), ("Eggs", "s2")]
    return fake


async def _task_id(db, title: str) -> int:
    return (await (await db.execute("SELECT id FROM tasks WHERE title = ? AND archived = 0", (title,))).fetchone())[
        "id"
    ]


async def _item_id(db, title: str) -> int:
    return (await (await db.execute("SELECT id FROM shopping_items WHERE title = ?", (title,))).fetchone())["id"]


async def _sync_states(db) -> dict[int, str]:
    return {a["id"]: a["state"] for a in (await sync_status.summary(db))["sync_accounts"]}


async def _retries(db) -> list[int]:
    return [r["retry_count"] for r in await (await db.execute("SELECT retry_count FROM sync_queue")).fetchall()]


async def test_any_number_of_accounts_can_do_tasks(admin_client, db, two_synced):
    resp = await admin_client.post("/admin/google/accounts", data={"owner": "family", "job": "tasks"})
    assert resp.headers["location"].startswith(google_oauth.AUTH_ENDPOINT)
    assert [a["id"] for a in await google_accounts.job_accounts(db, "tasks")] == [1, 2]


async def test_each_accounts_changes_go_out_and_come_in_through_it(db, two_synced):
    tasks.reset_rate_limit()
    await tasks.quick_add(db, JAMIE, "Pack bag")
    await tasks.toggle_task(db, await _task_id(db, "Feed cat"))
    await shopping.add_item(db, "Bread")
    two_synced.lists["list-jamie"]["j2"] = {"id": "j2", "title": "Recorder", "status": "needsAction", "updated": OLD}

    await task_sync.run_sync(db)

    assert await _queued(db) == 0
    assert sorted(two_synced.inserts) == [("list-jamie", "Pack bag"), ("shop", "Bread")]
    assert two_synced.titles("list-riley") == [("Feed cat", "completed")]
    row = await (await db.execute("SELECT profile_id FROM tasks WHERE title = 'Recorder'")).fetchone()
    assert row["profile_id"] == JAMIE
    assert await _sync_states(db) == {1: "ok", 2: "ok"}


@pytest.mark.parametrize("down, up", [(1, 2), (2, 1)])
async def test_one_account_offline_stops_only_its_own_lists(db, two_synced, down, up):
    two_synced.down[f"tok-{down}"] = OFFLINE
    titles = {1: "Feed cat", 2: "Piano"}
    lists = {1: "list-riley", 2: "list-jamie"}
    for title in titles.values():
        await tasks.toggle_task(db, await _task_id(db, title))
    two_synced.lists[lists[up]]["new"] = {"id": "new", "title": "From phone", "status": "needsAction", "updated": OLD}

    for _ in range(task_sync.MAX_RETRY + 2):
        await task_sync.run_sync(db)

    assert (titles[up], "completed") in two_synced.titles(lists[up])
    assert await _task_id(db, "From phone")  # and the healthy account reconciled
    assert two_synced.titles(lists[down]) == [(titles[down], "needsAction")]
    assert await _retries(db) == [0]  # kept, with no retry counted
    assert await _sync_states(db) == {down: "retrying", up: "ok"}
    assert await task_sync.waiting_by_account(db) == {down: 1}

    del two_synced.down[f"tok-{down}"]
    await task_sync.run_sync(db)
    assert two_synced.titles(lists[down]) == [(titles[down], "completed")]
    assert await _queued(db) == 0 and await _sync_states(db) == {1: "ok", 2: "ok"}


async def test_a_revoked_sign_in_stops_only_that_account(db, google, two_synced, client):
    tokens = await google_accounts.load_tokens(db, 2)
    await google_accounts.save_tokens(db, 2, {**tokens, "expires_at": 0})
    google.post(google_oauth.TOKEN_ENDPOINT).respond(400, json={"error": "invalid_grant"})
    await tasks.toggle_task(db, await _task_id(db, "Piano"))
    await tasks.toggle_task(db, await _task_id(db, "Feed cat"))

    await task_sync.run_sync(db)

    assert two_synced.titles("list-riley") == [("Feed cat", "completed")]
    assert await _queued(db) == 1  # Jamie's waits for the reconnect
    assert await _sync_states(db) == {1: "ok", 2: "disconnected"}
    assert "sync-dot-red" in (await client.get("/sync-status")).text  # the worst account's
    health = await client.get("/health")
    assert health.status_code == 200
    assert health.json()["sync"]["accounts"] == [
        {"id": 1, "state": "connected", "sync": "ok"},
        {"id": 2, "state": "reconnect", "sync": "disconnected"},
    ]
    assert "example.com" not in health.text


async def test_refused_access_marks_only_that_account(db, two_synced):
    two_synced.down["tok-2"] = httpx.Response(403)
    await tasks.toggle_task(db, await _task_id(db, "Piano"))
    for _ in range(sync_status.ATTENTION_AFTER):
        await task_sync.run_sync(db)
    assert await _sync_states(db) == {1: "ok", 2: "attention"}
    summary = await sync_status.summary(db)
    assert summary["state"] == "attention" and summary["dot"]["level"] == "red"


async def test_an_unexpected_error_in_one_account_leaves_the_others_syncing(db, two_synced):
    two_synced.lists["shop"]["bad"] = {"id": "bad", "title": "No timestamp", "status": "needsAction"}
    await tasks.toggle_task(db, await _task_id(db, "Piano"))
    await task_sync.run_sync(db)
    assert two_synced.titles("list-jamie") == [("Piano", "completed")]
    assert await _sync_states(db) == {1: "retrying", 2: "ok"}


@pytest.mark.parametrize("offline", [None, 1, 2])
async def test_a_task_moved_to_someone_in_another_account(admin_client, db, two_synced, offline):
    if offline:
        two_synced.down[f"tok-{offline}"] = OFFLINE
    await admin_client.post(f"/admin/tasks/{await _task_id(db, 'Feed cat')}/edit", data={"profile_id": JAMIE})
    await task_sync.run_sync(db)
    two_synced.down.clear()
    await task_sync.run_sync(db)
    await task_sync.run_sync(db)

    assert two_synced.titles("list-riley") == []
    assert two_synced.titles("list-jamie") == [("Feed cat", "needsAction"), ("Piano", "needsAction")]
    assert two_synced.inserts == [("list-jamie", "Feed cat")]
    assert sorted(t[0] for t in (await _local(db))[0]) == ["Feed cat", "Piano"]
    assert await _queued(db) == 0


async def test_a_shopping_deletion_reaches_the_list_it_was_made_on(admin_client, db, google, two_synced):
    """Deleted while account 1 is offline, then the shopping list moves to
    account 2: the deletion still goes to account 1's list."""
    google.get(google_tasks.TASKLISTS_ENDPOINT).respond(200, json={"items": [{"id": "shop-2", "title": "Shop"}]})
    two_synced.down["tok-1"] = OFFLINE
    await shopping.delete_item(db, await _item_id(db, "Milk"))
    await task_sync.run_sync(db)
    await admin_client.post("/admin/google/shopping-list", data={"tasklist_id": "2:shop-2"})
    assert await task_sync.shopping_link(db) == (2, "shop-2")
    await task_sync.run_sync(db)
    assert two_synced.titles("shop-2") == [("Eggs", "needsAction")]  # account 2 isn't held up
    assert await task_sync.waiting_by_account(db) == {1: 1}

    two_synced.down.clear()
    await task_sync.run_sync(db)
    assert two_synced.titles("shop") == [("Eggs", "needsAction")]
    assert [i[0] for i in (await _local(db))[1]] == ["Eggs"]
    assert await _queued(db) == 0


async def test_removing_one_account_keeps_its_items_and_the_other_syncing(db, google, two_synced):
    google.post(url__startswith=google_oauth.REVOKE_ENDPOINT).respond(200)
    before = await _local(db)
    await accounts.remove(db, 1)
    await tasks.toggle_task(db, await _task_id(db, "Feed cat"))
    await tasks.toggle_task(db, await _task_id(db, "Piano"))

    await task_sync.run_sync(db)

    assert [t[:2] for t in (await _local(db))[0]] == [t[:2] for t in before[0]]
    assert (await _local(db))[1] == before[1]
    assert two_synced.titles("list-jamie") == [("Piano", "completed")]
    assert two_synced.titles("list-riley") == [("Feed cat", "needsAction")]  # waits, dormant
    assert await _retries(db) == [0]
    assert await _sync_states(db) == {2: "ok"}


async def _unowned_links(db):
    """Lists linked before accounts, with no usable sign-in at migration 13."""
    await db.execute("UPDATE profiles SET google_account_id = NULL WHERE id = ?", (RILEY,))
    await db.commit()
    await task_sync.set_shopping_tasklist(db, {"id": "shop", "title": "Shopping"})


async def test_a_list_with_no_account_waits_for_the_one_that_holds_it(db, google, two_synced):
    google.get(google_tasks.TASKLISTS_ENDPOINT).mock(
        side_effect=_tasklists_api({"tok-1": FAMILY_LISTS, "tok-2": [("list-jamie", "Jamie")]})
    )
    await _unowned_links(db)
    await google_accounts.update(db, 1, None, ["calendars"])  # only Jamie's account does Tasks
    await tasks.toggle_task(db, await _task_id(db, "Feed cat"))
    await task_sync.run_sync(db)
    assert await _queued(db) == 1  # not sent to Jamie's account and dropped on its 404
    assert await task_sync.shopping_link(db) == (None, "shop")

    await google_accounts.update(db, 1, None, ["tasks"])
    await task_sync.run_sync(db)
    assert await task_sync.shopping_link(db) == (1, "shop")
    assert await task_sync.profile_link(db, RILEY) == (1, "list-riley")
    assert two_synced.titles("list-riley") == [("Feed cat", "completed")]
    assert two_synced.inserts == [] and await _queued(db) == 0


async def test_the_same_list_under_another_account_row_is_not_relinked(admin_client, db, google, two_synced):
    """E.g. the account came back as a new row: only the account is corrected."""
    google.get(google_tasks.TASKLISTS_ENDPOINT).mock(
        side_effect=_tasklists_api({"tok-1": [], "tok-2": [("shop", "Shopping"), ("list-riley", "Riley")]})
    )
    two_synced.owners.update({"shop": "tok-2", "list-riley": "tok-2"})
    await shopping.delete_item(db, await _item_id(db, "Milk"))  # queued under account 1
    await admin_client.post("/admin/google/shopping-list", data={"tasklist_id": "2:shop"})
    await admin_client.post("/admin/google/task-lists", data={f"tasklist_{RILEY}": "2:list-riley"})
    await task_sync.run_sync(db)
    await task_sync.run_sync(db)
    assert two_synced.inserts == [] and await _queued(db) == 0
    assert two_synced.titles("shop") == [("Eggs", "needsAction")]
    assert await _local(db) == ([("Feed cat", "g1", 0), ("Piano", "j1", 0)], [("Eggs", "s2")])


async def test_a_copy_taken_back_does_not_hold_the_database(db, two_synced, monkeypatch):
    await shopping.add_item(db, "Bread")
    item = await _item_id(db, "Bread")
    real_insert, real_delete = google_tasks.insert_task, google_tasks.delete_task

    async def insert_then_delete(*args, **kwargs):
        remote = await real_insert(*args, **kwargs)
        async with database.get_db() as other:
            await shopping.delete_item(other, item)
        return remote

    async def delete_while_the_wall_writes(*args):
        async with database.get_db() as other:
            await other.execute("PRAGMA busy_timeout = 100")
            await tasks.toggle_task(other, await _task_id(other, "Piano"))
        await real_delete(*args)

    monkeypatch.setattr(google_tasks, "insert_task", insert_then_delete)
    monkeypatch.setattr(google_tasks, "delete_task", delete_while_the_wall_writes)
    await task_sync.run_sync(db)
    assert two_synced.titles("shop") == [("Eggs", "needsAction"), ("Milk", "needsAction")]
    assert await _sync_states(db) == {1: "ok", 2: "ok"}


async def test_a_list_moved_to_another_account_mid_cycle_is_left_to_it(db, two_synced, monkeypatch):
    async def refuse(token, list_id):
        pytest.fail(f"asked account 1 for {list_id}, which is account 2's")

    before = await fetch_rows(db, "SELECT * FROM tasks ORDER BY id")
    monkeypatch.setattr(google_tasks, "fetch_tasks", refuse)
    await task_sync.reconcile_profile_tasks(db, "tok-1", {"id": JAMIE}, account_id=1)
    assert await fetch_rows(db, "SELECT * FROM tasks ORDER BY id") == before


async def test_a_task_moved_while_google_is_adding_it_keeps_no_foreign_id(db, two_synced, monkeypatch):
    tasks.reset_rate_limit()
    await tasks.quick_add(db, RILEY, "Pack bag")
    task_id = await _task_id(db, "Pack bag")
    real_insert = google_tasks.insert_task

    async def insert_then_move(token, list_id, title, completed=False):
        remote = await real_insert(token, list_id, title, completed=completed)
        if list_id == "list-riley":
            async with database.get_db() as other:  # Admin, meanwhile
                await other.execute("UPDATE tasks SET profile_id = ? WHERE id = ?", (JAMIE, task_id))
                await task_sync.queue_sync(other, "tasks", {"task_id": task_id})
                await other.commit()
        return remote

    monkeypatch.setattr(google_tasks, "insert_task", insert_then_move)
    await task_sync.run_sync(db)
    await task_sync.run_sync(db)

    assert two_synced.titles("list-riley") == [("Feed cat", "needsAction")]  # taken back
    assert ("Pack bag", "needsAction") in two_synced.titles("list-jamie")
    assert [t[0] for t in (await _local(db))[0]].count("Pack bag") == 1


async def test_a_list_changed_while_google_answers_is_not_reconciled(db, two_synced, monkeypatch):
    real_fetch = google_tasks.fetch_tasks

    async def fetch_then_relink(token, list_id):
        remote = await real_fetch(token, list_id)
        if list_id == "shop":
            async with database.get_db() as other:
                await task_sync.set_shopping_tasklist(other, {"id": "shop-2", "title": "Shop", "account_id": 2})
                await task_sync.relink_shopping(other)
        return remote

    monkeypatch.setattr(google_tasks, "fetch_tasks", fetch_then_relink)
    await task_sync.run_sync(db)
    await task_sync.run_sync(db)
    assert [i[0] for i in (await _local(db))[1]] == ["Milk", "Eggs"]
    assert sorted(two_synced.inserts) == [("shop-2", "Eggs"), ("shop-2", "Milk")]


# --- Admin: picking lists from several accounts ----------------------------------------------


def _tasklists_api(answers: dict):
    def answer(request):
        result = answers[request.headers["Authorization"].removeprefix("Bearer ")]
        if isinstance(result, Exception):
            raise result
        return httpx.Response(200, json={"items": [{"id": i, "title": t} for i, t in result]})

    return answer


FAMILY_LISTS = [("shop", "Shopping"), ("list-riley", "Riley")]


def _options(html: str, name: str) -> list[tuple[str, str, bool]]:
    select = re.search(rf'<select[^>]* name="{name}"[^>]*>(.*?)</select>', html, re.S)
    assert select is not None
    found = re.findall(r'<option value="([^"]*)" ?(selected)?\s*>([^<]*)</option>', select.group(1))
    return [(value, label, bool(selected)) for value, selected, label in found if value]


async def test_lists_are_offered_from_every_account_the_owners_first(admin_client, google, two_synced):
    google.get(google_tasks.TASKLISTS_ENDPOINT).mock(
        side_effect=_tasklists_api({"tok-1": FAMILY_LISTS, "tok-2": [("list-jamie", "Jamie")]})
    )
    html = (await admin_client.get("/admin?tab=google")).text
    family = [
        ("1:shop", "Shopping · family@example.com", False),
        ("1:list-riley", "Riley · family@example.com", False),
    ]
    assert _options(html, f"tasklist_{JAMIE}") == [("2:list-jamie", "Jamie · jamie@example.com", True), *family]
    assert [o[0] for o in _options(html, f"tasklist_{RILEY}")] == ["1:shop", "1:list-riley", "2:list-jamie"]
    assert _options(html, "tasklist_id")[0] == ("1:shop", "Shopping · family@example.com", True)
    panel = html[html.index('class="sync-accounts"') :]
    assert "family@example.com" in panel and "jamie@example.com" in panel


@pytest.mark.parametrize("why, label", [("offline", "Linked (can&#39;t load"), ("unticked", "Paused (a list in jamie")])
async def test_saving_lists_keeps_links_that_cannot_be_listed(admin_client, db, google, two_synced, why, label):
    answers = {"tok-1": FAMILY_LISTS, "tok-2": OFFLINE}
    google.get(google_tasks.TASKLISTS_ENDPOINT).mock(side_effect=_tasklists_api(answers))
    if why == "unticked":
        await google_accounts.update(db, 2, JAMIE, ["calendars"])
        google.get(google_oauth.CALENDAR_LIST_ENDPOINT).respond(200, json={"items": []})
    before = await _local(db)
    html = (await admin_client.get("/admin?tab=google")).text
    current = _options(html, f"tasklist_{JAMIE}")[0]
    assert current[0] == "2:list-jamie" and current[2] and current[1].startswith(label)

    form = {f"tasklist_{p}": next((v for v, _l, on in _options(html, f"tasklist_{p}") if on), "") for p in (1, 2, 3, 4)}
    await admin_client.post("/admin/google/task-lists", data=form)

    assert await task_sync.profile_link(db, JAMIE) == (2, "list-jamie")
    assert await _local(db) == before and await _queued(db) == 0


async def test_moving_a_list_to_another_account_pushes_everything_there_once(admin_client, db, two_synced):
    two_synced.owners["riley-2"] = "tok-2"
    await admin_client.post("/admin/google/task-lists", data={f"tasklist_{RILEY}": "2:riley-2"})
    await task_sync.run_sync(db)
    await task_sync.run_sync(db)
    assert two_synced.inserts == [("riley-2", "Feed cat")]
    assert two_synced.titles("list-riley") == [("Feed cat", "needsAction")]  # never deleted from the old one
    assert sorted(t[0] for t in (await _local(db))[0]) == ["Feed cat", "Piano"]


async def test_lists_cannot_be_linked_in_an_account_that_does_not_do_tasks(admin_client, db, two_synced):
    await google_accounts.update(db, 2, JAMIE, ["calendars"])
    await admin_client.post("/admin/google/task-lists", data={f"tasklist_{RILEY}": "2:riley-2"})
    await admin_client.post("/admin/google/shopping-list", data={"tasklist_id": "2:shop-2"})
    assert await task_sync.profile_link(db, RILEY) == (1, "list-riley")
    assert await task_sync.shopping_link(db) == (1, "shop")


# --- Migration 14 ----------------------------------------------------------------------------


async def test_migration_keeps_the_sync_history_and_names_waiting_deletions(db, two_synced):
    await db.execute("DROP TABLE account_sync_status")
    await db.execute(
        "UPDATE sync_status SET last_cycle_at = 'c', last_success_at = 's', last_error = 'offline', "
        "consecutive_failures = 3 WHERE id = 1"
    )
    await task_sync.queue_sync(db, "shopping", {"action": "delete", "item_id": 9, "google_task_id": "s9"})
    await task_sync.queue_sync(db, "shopping", {"item_id": 1})
    await db.commit()

    await migrations.m0014_account_sync_status(db)
    await migrations.m0014_account_sync_status(db)  # a restored older backup may run it again

    rows = await (await db.execute("SELECT * FROM account_sync_status")).fetchall()
    assert [(r["account_id"], r["last_success_at"], r["consecutive_failures"]) for r in rows] == [(1, "s", 3)]
    payloads = [json.loads(r[0]) for r in await (await db.execute("SELECT payload_json FROM sync_queue")).fetchall()]
    assert payloads == [
        {"action": "delete", "item_id": 9, "google_task_id": "s9", "tasklist_id": "shop", "account_id": 1},
        {"item_id": 1},
    ]
    old = await (await db.execute("SELECT last_error FROM sync_status WHERE id = 1")).fetchone()
    assert old["last_error"] == "offline"  # left for a rollback
