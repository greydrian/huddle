"""Google & Sync tab: the Google accounts panel (spec 12.2: add, edit,
reconnect, remove, and the OAuth callback), the calendar picker grouped by
account, the calendar options (the Family calendar, default view, whose
calendar is whose) and the Google Tasks list links. "Sync now" is
routers/sync.py."""

import logging
import secrets
import time
from datetime import UTC, datetime

import httpx
from fastapi import APIRouter, Depends, Form, Request
from fastapi.responses import RedirectResponse

from app import google_accounts, google_oauth, google_tasks, http_client, school_email, sync_status, task_sync
from app.admin_tabs import admin_url
from app.auth import require_admin
from app.database import get_db
from app.routers.admin import common
from app.routers.admin.common import admin_error, tab_context
from app.services import accounts, calendar_prefs

logger = logging.getLogger(__name__)
router = APIRouter(prefix="/admin")

STATE_COOKIE = "google_oauth_state"
# What each consent screen is for, by its state: {"mode": "add", "owner",
# "jobs"} or {"mode": "reconnect", "account"}. In memory: single process, and
# a restart mid-consent just asks for another try.
PENDING_SECONDS = 600
_pending: dict[str, dict] = {}


@tab_context("google")
async def google_context(db, base: dict, extra: dict) -> dict:
    accounts_list = base["google_accounts"]
    context = await common.google_lists(db, accounts_list)
    context["sync"] = await sync_status.summary(db)
    selected = await google_oauth.get_selected_calendars(db)
    selected_keys = {c["key"] for c in selected}
    emails = {a["id"]: a["email"] or f"Account {a['id']}" for a in accounts_list}
    through = {c["id"]: c["account_id"] for c in selected if c["id"] != "primary"}
    notice = await google_accounts.removed_notice(db)
    for group in context["calendar_groups"]:
        account_id = group["account"]["id"]
        for cal in group["calendars"]:
            cal["selected"] = cal["key"] in selected_keys or (
                cal["primary"] and google_oauth.calendar_key(account_id, "primary") in selected_keys
            )
            other = through.get(cal["id"])
            cal["shown_through"] = emails.get(other) if other is not None and other != account_id else None
            cal["was_removed"] = cal["id"] in notice.get("calendars", []) and cal["id"] not in through
    writer = await google_accounts.job_account(db, "write_events")
    removing = extra.get("google_remove")
    removal = None
    if removing is not None and (account := await google_accounts.get(db, removing)) is not None:
        removal = {"account": account, "preview": await accounts.removal_preview(db, account)}
    context.update(
        {
            "jobs": google_accounts.JOBS,
            "job_hints": google_accounts.JOB_HINTS,
            "job_unticked": google_accounts.JOB_UNTICKED,
            "exclusive_jobs": google_accounts.EXCLUSIVE_JOBS,
            "parent_jobs": google_accounts.PARENT_JOBS,
            "job_holders": await google_accounts.job_holders(db),
            "account_emails": emails,
            "removal": removal,
            "removed_notice": notice,
            "merged_account": await _merged_account(db, extra.get("google_merged")),
            "selected_calendars": selected,
            "sync_waiting": await task_sync.waiting_by_account(db),
            **await _tasklist_pickers(db, base["profiles"], accounts_list, context["tasklist_groups"]),
            # Calendar options (spec 10.5): the Family calendar is picked from the
            # shown calendars the account doing Writing events can write to.
            "writer_account": writer,
            "family_choices": [
                c
                for c in context["available_calendars"]
                if writer and c["account_id"] == writer["id"] and c.get("writable") and c["key"] in selected_keys
            ],
            "family_calendar": await calendar_prefs.get_family_setting(db),
            "family_calendar_active": await calendar_prefs.get_family_calendar(db),
            "calendar_events_scope": await google_oauth.has_scope(db, google_oauth.CALENDAR_EVENTS_SCOPE),
            "calendar_default_view": await calendar_prefs.get_default_view(db),
            "calendar_views": calendar_prefs.VIEWS,
            "calendar_people": await calendar_prefs.get_people_links(db),
        }
    )
    return context


async def _tasklist_pickers(db, profiles, accounts_list: list[dict], groups: list[dict]) -> dict:
    """The options for the shopping list ("shopping_choices") and each family
    member's list ("tasklist_choices", by profile id): every account's lists,
    the person's own account first, then the Family ones. What's linked now is
    always an option, even when its account can't list it, so saving the form
    leaves it alone."""
    addresses = {a["id"]: a["email"] or f"Account {a['id']}" for a in accounts_list}
    errors = {group["account"]["id"]: group["error"] for group in groups}

    def choices(link: tuple[int | None, str] | None, owner_id: int | None) -> list[dict]:
        def rank(group: dict) -> int:
            group_owner = group["account"]["owner_id"]
            return 0 if group_owner == owner_id else 1 if group_owner is None else 2

        current = task_sync.tasklist_key(link[0] or 0, link[1]) if link else None
        options = [
            {
                "key": tl["key"],
                "label": f"{tl['title']} · {addresses[tl['account_id']]}",
                "selected": link in ((tl["account_id"], tl["id"]), (None, tl["id"])),
            }
            for group in sorted(groups, key=rank)
            for tl in group["tasklists"]
        ]
        if link and not any(option["selected"] for option in options):
            address = addresses.get(link[0] or 0)
            if link[0] is None:
                label = "Waiting (the account it's in isn't connected yet)"
            elif link[0] not in errors:  # unticked or removed: dormant (spec 12.6)
                label = f"Paused (a list in {address or 'a removed account'})"
            elif errors[link[0]]:
                label = f"Linked (can't load the lists in {address} just now)"
            else:
                label = f"Missing (its list is no longer in {address})"
            options.insert(0, {"key": current, "label": label, "selected": True})
        return options

    return {
        "shopping_choices": choices(await task_sync.shopping_link(db), None),
        "tasklist_choices": {p["id"]: choices(await task_sync.profile_link(db, p["id"]), p["id"]) for p in profiles},
    }


async def _merged_account(db, account_id: int | None) -> dict | None:
    """The account an Add came back with that was already connected
    (?merged=<id>): the page says so instead of merging silently."""
    return await google_accounts.get(db, account_id) if account_id is not None else None


# --- Google accounts (spec 12.2) ----------------------------------------------------------


def _callback_redirect_uri(request: Request) -> str:
    return str(request.url_for("google_callback"))


def _go_to_google(request: Request, intent: dict, jobs, login_hint: str | None = None) -> RedirectResponse:
    now = time.monotonic()
    for stale in [s for s, p in _pending.items() if p["at"] < now - PENDING_SECONDS]:
        del _pending[stale]
    state = secrets.token_urlsafe(24)
    _pending[state] = {**intent, "at": now}
    auth_url = google_oauth.build_auth_url(state, _callback_redirect_uri(request), jobs, login_hint)
    response = RedirectResponse(url=auth_url, status_code=303)
    response.set_cookie(STATE_COOKIE, state, httponly=True, samesite="lax", max_age=PENDING_SECONDS)
    return response


async def _owner(db, value: str) -> tuple[bool, int | None]:
    """(valid, profile id or None for Family) from an owner field."""
    if value in ("", "family"):
        return True, None
    if not value.isdigit():
        return False, None
    row = await (await db.execute("SELECT id FROM profiles WHERE id = ?", (int(value),))).fetchone()
    return row is not None, int(value) if row else None


def _refused(refused: dict[str, str]) -> RedirectResponse:
    return admin_error("google-job-taken" if "taken" in refused.values() else "google-job-parent")


@router.post("/google/accounts", dependencies=[Depends(require_admin)])
async def add_google_account(request: Request, owner: str = Form(""), job: list[str] = Form(default=[])):
    """Add account: the owner and the ticked jobs, then off to Google for
    only those jobs' scopes. Google's account chooser picks the account;
    the callback learns its address."""
    if not google_oauth.is_configured():
        return RedirectResponse(url=admin_url("google"), status_code=303)
    async with get_db() as db:
        valid, owner_id = await _owner(db, owner)
        if not valid:
            return admin_error("google-owner")
        jobs = google_accounts.normalise_jobs(job)
        if not jobs:
            return admin_error("google-jobs")
        _kept, refused = await google_accounts.allowed_jobs(db, jobs, owner_id)
    if refused:
        return _refused(refused)
    return _go_to_google(request, {"mode": "add", "owner": owner_id, "jobs": jobs}, jobs)


@router.get("/google/accounts/{account_id}/reconnect", dependencies=[Depends(require_admin)])
async def reconnect_google_account(request: Request, account_id: int):
    """Google's consent screen again for the same address (login_hint) and
    its ticked jobs: renews a revoked sign-in or grants a missing permission."""
    if not google_oauth.is_configured():
        return RedirectResponse(url=admin_url("google"), status_code=303)
    async with get_db() as db:
        account = await google_accounts.get(db, account_id)
    if account is None:
        return admin_error("google-missing")
    return _go_to_google(
        request, {"mode": "reconnect", "account": account_id}, account["jobs"], login_hint=account["email"]
    )


@router.get("/google/callback", name="google_callback", dependencies=[Depends(require_admin)])
async def google_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
):
    expected_state = request.cookies.get(STATE_COOKIE)
    intent = _pending.pop(state, None) if state and state == expected_state else None

    def back(error_code: str | None = None) -> RedirectResponse:
        if error_code:
            response = admin_error(error_code)
        else:
            response = RedirectResponse(url=admin_url("google"), status_code=303)
        response.delete_cookie(STATE_COOKIE)
        return response

    if error:
        # Cancelled, or refused (e.g. a Workspace admin's policy on unverified apps).
        return back("google-denied")
    if not code or intent is None:
        # No code, or a missing/mismatched/expired state: nothing to salvage.
        return back("google-signin" if code else None)

    try:
        tokens = await google_oauth.exchange_code_for_tokens(code, _callback_redirect_uri(request))
        tokens["expires_at"] = google_oauth.expires_at(tokens)
        userinfo = await google_oauth.fetch_userinfo(tokens["access_token"])
    except httpx.HTTPError as exc:
        logger.warning("Google OAuth callback failed: %s", http_client.describe(exc))
        return back("google-signin")
    email, sub = userinfo.get("email"), userinfo.get("sub")
    if not isinstance(email, str) or not email or not isinstance(sub, str) or not sub:
        await google_oauth.revoke(tokens)
        return back("google-signin")

    async with get_db() as db:
        if intent["mode"] == "reconnect":
            account = await google_accounts.get(db, intent["account"])
            if account is None:
                await google_oauth.revoke(tokens)
                return back("google-missing")
            if not google_accounts.same_account(account, sub, email):
                # Never another account's grant under this row. Withdraw the
                # token Google just issued, unless that identity is another
                # account here holding a grant: revoking would end it too. A
                # removed account holds none, so its stray grant is withdrawn.
                match = await google_accounts.by_identity(db, sub, email, removed=True)
                if match is None or match["removed"]:
                    await google_oauth.revoke(tokens)
                return back("google-wrong-account")
            old = await google_accounts.load_tokens(db, account["id"]) or {}
            if not tokens.get("refresh_token") and old.get("refresh_token"):
                tokens["refresh_token"] = old["refresh_token"]
            await google_accounts.save_tokens(db, account["id"], tokens)
            await google_accounts.set_identity(db, account["id"], sub, email)
            await google_accounts.note_check(db, account["id"], ok=True)
            account_id, merged = account["id"], False
            logger.info("Google account %d reconnected", account_id)
        else:
            before = await google_accounts.by_identity(db, sub, email)
            account_id, merged = await google_accounts.add_or_merge(
                db, sub, email, tokens, intent["owner"], intent["jobs"]
            )
            after = await google_accounts.get(db, account_id)
            if after and "school_email" in after["jobs"] and not (before and "school_email" in before["jobs"]):
                await school_email.clamp_checkpoint(db, datetime.now(UTC), account_id)
        connected = await google_accounts.get(db, account_id)
        if connected and "tasks" in connected["jobs"]:
            # A fresh grant: whatever the old one's sync failures were, they're over.
            await sync_status.reset(db, account_id)
    if merged:
        response = RedirectResponse(url=admin_url("google", merged=str(account_id)), status_code=303)
        response.delete_cookie(STATE_COOKIE)
        return response
    return back()


@router.post("/google/accounts/{account_id}/edit", dependencies=[Depends(require_admin)])
async def edit_google_account(request: Request, account_id: int, owner: str = Form(""), job: list[str] = Form([])):
    """Owner and jobs. A job unticked stops at once (its permission stays
    until the account is removed); a job ticked that Google hasn't allowed
    goes through the consent screen for it."""
    async with get_db() as db:
        account = await google_accounts.get(db, account_id)
        if account is None:
            return admin_error("google-missing")
        valid, owner_id = await _owner(db, owner)
        if not valid:
            return admin_error("google-owner")
        jobs = google_accounts.normalise_jobs(job)
        if not jobs:
            return admin_error("google-jobs")
        kept, refused = await google_accounts.allowed_jobs(db, jobs, owner_id, account_id)
        if refused:
            return _refused(refused)
        dropped = await accounts.apply_job_changes(db, account, kept)
        await google_accounts.update(db, account_id, owner_id, kept)
    added = [job for job in kept if job not in account["jobs"]]
    if google_oauth.is_configured() and any(google_accounts.JOB_SCOPES[j] not in account["scopes"] for j in added):
        return await reconnect_google_account(request, account_id)
    if dropped:
        return RedirectResponse(url=admin_url("google", unticked=" ".join(dropped)), status_code=303)
    return RedirectResponse(url=admin_url("google"), status_code=303)


@router.post("/google/accounts/{account_id}/remove", dependencies=[Depends(require_admin)])
async def remove_google_account(account_id: int):
    """After the confirm step (/admin?tab=google&remove=<id>): revokes the
    token and deletes the account; services/accounts says what changes."""
    async with get_db() as db:
        if not await accounts.remove(db, account_id):
            return admin_error("google-missing")
    return RedirectResponse(url=admin_url("google", removed="1"), status_code=303)


# --- Calendars shown on the wall (spec 12.3) ----------------------------------------------


@router.post("/google/calendars", dependencies=[Depends(require_admin)])
async def save_selected_calendars(calendar_id: list[str] = Form(default=[])):
    """Each ticked "<account>:<calendar id>". Summary and colour come from
    Google rather than the form. An account whose list couldn't be loaded
    keeps its calendars as they were; a calendar shared into two accounts
    is kept once, through the first."""
    ticked = {key for key in calendar_id if google_oauth.split_calendar_key(key)}
    async with get_db() as db:
        saved = await google_oauth.get_saved_calendars(db)
        if saved is None:
            saved = [{k: v for k, v in c.items() if k != "key"} for c in await google_oauth.get_selected_calendars(db)]
        lists = await common.google_lists(db, await google_accounts.list_accounts(db), tasklists=False)
        loaded = {group["account"]["id"] for group in lists["calendar_groups"] if not group["error"]}
        selected: list[dict] = [cal for cal in saved if cal["account_id"] not in loaded]
        ticked_ids = {cal["id"] for cal in lists["available_calendars"] if cal["key"] in ticked}
        # Every copy Huddle can reach of each ticked calendar, so a shared one
        # goes through the Writing events account when it can edit it there.
        copies = [
            {k: cal[k] for k in ("account_id", "id", "summary", "color", "primary", "writable")}
            for cal in lists["available_calendars"]
            if cal["id"] in ticked_ids
        ]
        writer = await google_accounts.job_account(db, "write_events")
        selected = google_oauth.shown_once([*selected, *copies], writer["id"] if writer else None)
        selected.sort(key=lambda cal: cal["account_id"])  # stable: each account's in Google's order
        if any(cal["account_id"] in loaded for cal in selected):
            await google_oauth.set_selected_calendars(db, selected)
            await google_accounts.clear_removed_notice(db, "calendars")
    return RedirectResponse(url=admin_url("calendars"), status_code=303)


# --- Calendar options (spec 10.5): the Family calendar, default view, whose calendar ---


@router.post("/google/family-calendar", dependencies=[Depends(require_admin)])
async def save_family_calendar(calendar_id: str = Form("")):
    """The one calendar the wall's "+" adds to: shown on the wall and
    writable in the account doing Writing events, re-checked with Google
    rather than trusting the form. Blank turns adding off."""
    async with get_db() as db:
        if not calendar_id:
            await calendar_prefs.set_family_calendar(db, None)
            return RedirectResponse(url=admin_url("calendar-options"), status_code=303)
        selected = {cal["key"] for cal in await google_oauth.get_selected_calendars(db)}
        match = await _writable_calendar(db, calendar_id)  # a form key: "<account>:<calendar id>"
        if match is None or match["key"] not in selected:
            return admin_error("calendar-family")
        await calendar_prefs.set_family_calendar(db, match)
        await google_accounts.clear_removed_notice(db, "family")
    return RedirectResponse(url=admin_url("calendar-options"), status_code=303)


async def _writable_calendar(db, key: str) -> dict | None:
    """The calendar `key` names, if it's in the account doing Writing events
    and Google says that account can edit it."""
    split = google_oauth.split_calendar_key(key)
    writer = await google_accounts.job_account(db, "write_events")
    if split is None or writer is None or split[0] != writer["id"]:
        return None
    try:
        access_token = await google_oauth.get_valid_access_token(db, writer["id"])
        available = await google_oauth.fetch_calendar_list(access_token) if access_token else []
    except httpx.HTTPError:
        available = []
    cal = next((c for c in available if c["id"] == split[1] and c["writable"]), None)
    return {**cal, "account_id": writer["id"], "key": key} if cal else None


@router.post("/google/calendar-view", dependencies=[Depends(require_admin)])
async def save_calendar_view(view: str = Form("")):
    async with get_db() as db:
        try:
            await calendar_prefs.set_default_view(db, view)
        except ValueError:
            return admin_error("calendar-view")
    return RedirectResponse(url=admin_url("calendar-options"), status_code=303)


@router.post("/google/calendar-people", dependencies=[Depends(require_admin)])
async def save_calendar_people(request: Request):
    """Whose events each shown calendar holds: owner_<n> is a profile id or
    "everyone" for calendar_<n> ("<account>:<calendar id>"). Only calendars
    shown on the wall and profiles that exist are kept; anything else counts
    as Everyone."""
    form = await request.form()
    async with get_db() as db:
        selected = {cal["key"] for cal in await google_oauth.get_selected_calendars(db)}
        profile_ids = {row["id"] for row in await (await db.execute("SELECT id FROM profiles")).fetchall()}
        links: dict[str, int | str] = {}
        for key, cal_key in form.multi_items():
            if not key.startswith("calendar_") or not isinstance(cal_key, str) or cal_key not in selected:
                continue
            owner = str(form.get("owner_" + key.removeprefix("calendar_")) or "")
            if owner.isdigit() and int(owner) in profile_ids:
                links[cal_key] = int(owner)
            else:
                links[cal_key] = calendar_prefs.EVERYONE
        await calendar_prefs.set_people_links(db, links)
    return RedirectResponse(url=admin_url("calendar-options"), status_code=303)


# --- Google Tasks sync ---


async def _tasks_account(db, key: str) -> tuple[dict, str] | None:
    """(account, list id) for a form's "<account>:<list id>", if that account
    does Tasks & shopping."""
    split = task_sync.split_tasklist_key(key)
    account = await google_accounts.get(db, split[0]) if split else None
    return (account, split[1]) if split and account and "tasks" in account["jobs"] else None


@router.post("/google/shopping-list", dependencies=[Depends(require_admin)])
async def save_shopping_tasklist(tasklist_id: str = Form(...)):
    """The shopping list's "<account>:<list id>". Only a different list is
    relinked: relinking the same one would push everything a second time, so
    the same list under another account only corrects the account."""
    async with get_db() as db:
        chosen = await _tasks_account(db, tasklist_id)
        if chosen and (chosen[0]["id"], chosen[1]) != await task_sync.shopping_link(db):
            account, list_id = chosen
            try:
                access_token = await google_oauth.get_valid_access_token(db, account["id"])
                # Re-derive the title from Google rather than trusting the form.
                available = await google_tasks.fetch_tasklists(access_token) if access_token else []
            except httpx.HTTPError:
                available = []
            match = next((t for t in available if t["id"] == list_id), None)
            if match and (account["id"], list_id) != await task_sync.shopping_link(db):
                before = await task_sync.shopping_link(db)
                await task_sync.set_shopping_tasklist(db, {**match, "account_id": account["id"]})
                if before is None or before[1] != list_id:
                    await task_sync.relink_shopping(db)
    return RedirectResponse(url=admin_url("task-lists"), status_code=303)


@router.post("/google/task-lists", dependencies=[Depends(require_admin)])
async def save_profile_tasklists(request: Request):
    """Each family member's "<account>:<list id>"; blank unlinks. Anything
    else (someone added since the page loaded, an account that no longer does
    Tasks & shopping) leaves that person's link as it is."""
    form = await request.form()
    async with get_db() as db:
        for profile in await (await db.execute("SELECT id FROM profiles")).fetchall():
            value = form.get(f"tasklist_{profile['id']}")
            if not isinstance(value, str):
                continue
            link = await task_sync.profile_link(db, profile["id"])
            if not value:
                if link is None:
                    continue
                account_id, list_id = None, None
            else:
                chosen = await _tasks_account(db, value)
                if chosen is None or (chosen[0]["id"], chosen[1]) == link:
                    continue
                account_id, list_id = chosen[0]["id"], chosen[1]
            await db.execute(
                "UPDATE profiles SET google_tasklist_id = ?, google_account_id = ? WHERE id = ?",
                (list_id, account_id, profile["id"]),
            )
            if link is None or link[1] != list_id:
                await task_sync.relink_profile(db, profile["id"])  # only for a different list
        await db.commit()
    return RedirectResponse(url=admin_url("task-lists"), status_code=303)
