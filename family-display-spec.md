# Family Management Display ("Huddle"): Specification

**Status:** v1.0 as built + v1.1/v1.2 plan, reviewed 28 Sep 2026. Sections 1–9 describe the app
as it stands and the decisions behind it. **Section 10 is the v1.1/v1.2 plan** (next iterations).
It was checked against external sources on 28 Sep 2026 and again on 30 Sep 2026; they're listed
at the end. **Section 11 records the decisions of the 30 Sep 2026 review**; where it changes an
earlier section, that section says so. **Section 12** (3 Oct 2026) adds several Google accounts,
each with its own jobs.
**Target hardware:** GMKtec G10 (Ryzen 5 3500U) as the local Docker server, and a Samsung Galaxy
Tab A9+ wall-mounted in the kitchen as the display, connected over Wi-Fi.

This document is the product source of truth. AI-assisted features have their own companion spec,
`docs/assistant-spec.md`. `CLAUDE.md` covers how the code is organised, and
`README.md` covers running, deploying and restoring it. Check this document before adding or
changing a feature.

---

## 1. Purpose

A shared, always-on touchscreen display for the household. It shows the family calendar,
per-person daily chores, a shared shopping list, the week's meals, the weather, and the children's
homework and handwriting practice. Everything syncs with the family's Google account, and settings
sit behind parent-only (PIN) controls.

## 2. Reference products considered

Cozyla, Dragon Touch, Skylight and DAKboard-style displays were reviewed. The customisable
dashboard, meal planning, photo screensaver and weather ideas come from that comparison. The
**chore points/rewards idea was rejected**: tasks are purely functional. A September 2026 review
compared building our own with Home Assistant dashboards, MagicMirror², commercial displays, a
React SPA and Django. Building our own is still justified: none of those does per-child chores
with a daily reset, handwriting practice, or an approval inbox for school homework.

## 3. Hardware & platform (decided: split architecture)

| Item | Decision |
|---|---|
| Server | **GMKtec G10** (Ryzen 5 3500U, 16 GB) running the app and Home Assistant in Docker. Can live anywhere on the LAN. |
| Display | **Samsung Galaxy Tab A9+** (11", about 1280×800 CSS px landscape) today, being replaced by a **Lenovo Idea Tab Plus 12.1"** (2560×1600, with pen). See below. Wall-mounted in the kitchen, Wi-Fi only. |
| Display software | **Fully Kiosk Browser**: fullscreen, autostart, pointed at the dashboard URL. Its scheduled dim/sleep and remote cache-clear are relied on. |
| Fully Kiosk licence | **Fully Kiosk PLUS is required** (€7.90 one-off per device). The JavaScript interface, screensaver, screen-off timer, scheduled wake/sleep and motion detection all need PLUS. |
| Tablet battery | Turn on Samsung **"Protect battery"** (charge limit about 85%). The tablet is on charge 24/7, and batteries kept at 100% can swell. |
| Server power | A **small UPS for the G10 is recommended**. No app changes needed. |
| App type | **Browser-based web app, not a native Android app.** One codebase; no extra UX benefit from native. |
| Network | Home Wi-Fi; the server and tablet share the LAN. |

**New display tablet (decided 28 Sep 2026): Lenovo Idea Tab Plus 12.1"**, with the Lenovo Tab Pen
in the box. It replaces the Tab A9+.
- **Budget:** under £350 all-in. That's about £290 for the tablet (Argos), £35 for The 3D Room mount
  (the current supplier) and about £20 for a USB-C wall socket. Fully PLUS is extra.
- **Why:** it gives a real active pen for handwriting practice (10.10) and a bigger 12.1" screen
  (2560×1600) for the calendar. Security updates run to about 2029.
- **Other options considered:**
  - a Galaxy Tab S10 FE+: about £600 all-in, too expensive
  - a refurbished Galaxy Tab S9 FE: about £250–315 with the S Pen, but no bigger than today's screen
    and updates end in late 2028
  - keeping the A9+
- **Test these within the Argos return period, before relying on it:**
  1. The pen reports `pointerType: "pen"` in Chrome and Fully Kiosk. Check with a pointer-events
     demo page, or Huddle's pen-test page if it's built first. If it reports `"touch"`, the pen gives
     no palm rejection, and the choice needs revisiting.
  2. Pressure is reported, and a resting hand is ignored while the pen is down.
  3. A **charge limit** exists in Settings (Lenovo "Battery Protection Mode", or similar), for 24/7
     power. Without one, battery swelling is a long-term risk.
  4. Fully Kiosk runs, wakes and dims correctly. That needs PLUS, so move the licence or buy one.
  5. The pen's AAAA battery life is reasonable. Note to replace it occasionally.
- The Tab A9+ stays in use until the new tablet has passed these checks.

---

## 4. Features (v1.0, built)

### 4.1 Dashboard
- A Gridstack grid of widgets. **Anyone can move and resize widgets**, with no PIN. Drag only by
  the widget's header (`.drag-handle`), so swiping a card scrolls instead of dragging. There are
  no buttons inside a drag handle, because Gridstack swallows touch taps on them.
- The grid area scrolls; the top bar stays fixed. The top bar shows:
  - a live date that rolls over at midnight in the family's timezone
  - the sync status dot
  - the Admin button
- **Widgets refresh themselves.** Every 30 s the tablet asks `/api/rev` which widgets changed and
  re-fetches only those. It never swaps a widget while someone is using it: typing, keyboard open,
  a "done" fold recently opened, a finger down, a drag in progress, or a tick animating.
- Widgets:

| Widget | What it does |
|---|---|
| Calendar | Google Calendar month grid with multi-day bars, plus a day view. **Read-only** except for approved school events (4.8). Kept in a local cache, so during an internet outage it shows the last copy with "Last updated …" instead of an empty grid. |
| Tasks | Per-person chores, ticked by touch with a bouncy tick. Finished tasks fold under "✓ N done", so a mis-tap can be undone. Recurring tasks can repeat on chosen days. A daily reset runs in the family's timezone. |
| Shopping | One shared list with add, tick and remove. |
| Meals | The week's meal plan, editable inline. |
| Weather | Open-Meteo for the location set in Admin, with illustrated icons. It shows a cached forecast (up to 24 h old) when offline. |
| Homework | Per-child homework with due, due-today, overdue and done states. |
| Practice words | Each child's current handwriting word list in Playwrite GB (semi-joined or joined), with a daily "Practised today" toggle. Deliberately no points. |
| Photos | **Placeholder; removed in v1.1** (10.2, migration 5). |

### 4.2 Calendar sync
- Google Calendar. The calendars to show are chosen in Admin, each in its own colour. *From
  several accounts: see 12.*
- Event times keep Google's own offsets, and "today" always means the family's timezone, never
  the container's UTC.

### 4.3 Family members and tasks
- 3–4 family members, each with a name, a colour (used for their name pill; ink contrast is chosen
  automatically), and optionally a **school year group** (used by the school import).
- **Tasks are created, renamed and deleted in Google Tasks** (one list per person). They sync in
  within a minute. Admin only sets **which days a task repeats**, which Google Tasks can't store,
  and can move a task to another person.
- Two-way sync with conflict handling:
  - last write wins
  - reassigning a task leaves a tombstone, so it never appears twice
  - an outage pauses sync without losing queued changes

### 4.4 Shopping list
- A single shared list with two-way Google Tasks sync.

### 4.5 Appearance
- The "Calm modern" design. **Night mode switches on automatically from 19:00 to 07:00** in the
  family's timezone, with no reload needed. Admin → Appearance can set Auto, Always light or
  Always dark. *Now sunset-based, with 19:00–07:00 as the fallback: see 11.4 (built).*
- All text meets WCAG AA contrast in both modes. Minimum text size is 1 rem, and 0.8 rem for
  secondary text.
- Fonts (Figtree, Playwrite GB) and icons (Lucide, Meteocons) are bundled with the app. Nothing
  is fetched at runtime.

### 4.6 On-screen keyboard
- An optional in-page keyboard (simple-keyboard), including a PIN pad. It exists because the
  Android keyboard is unreliable in Fully Kiosk. The Android keyboard is suppressed only once
  ours has actually started, so the kiosk can never be left without a keyboard.

### 4.7 Admin (behind a PIN)
Admin covers:
- family members and year groups
- task schedules
- homework and practice words
- the school inbox and school email
- the Google account (calendars, Tasks lists)
- weather location, appearance, on-screen keyboard
- backups, sync status
- changing the PIN

PIN rules and protection:
- A single shared PIN of 4–8 digits. It can't be one repeated digit or a straight run of digits.
- **A PIN change is forced while the PIN is still the default 1234.**
- Backoff after failed attempts, then a 15-minute lockout after 10 failures in a row. Failures
  older than 24 h are forgotten.
- Logout and PIN changes end every session.
- A forgotten PIN is reset with `docker compose exec family-display python -m app.reset_pin`.

### 4.8 School homework import
- **Add from Classroom:** the parent screenshots or copies a Google Classroom post, such as the
  weekly spellings, and uploads or pastes it in Admin.
- **Daily school email check:** by default at 18:00 (also twice daily, weekly, or off). It reads
  only mail from the school senders on the Admin allowlist:
  - `office@greshamprimary.school`: the weekly newsletter PDF, Half Term on a Page, letters
  - `*@gresham.croydon.sch.uk`: class teachers
  - The school also uses **Arbor** and **ParentMail**; see 11.3 for how their messages get in.
  - *One school today; becoming per-child: see 11.2.*
- **Claude extracts** spelling lists, homework and key dates into the **School inbox**. Nothing
  reaches the wall or the calendar until a parent approves it. Approved dates are added to a
  chosen Google calendar.
- Privacy and safety:
  - **The automatic daily school-email check never fetches SENDCo mail**
    (`sen@gresham.croydon.sch.uk`, private SENDCo conversations), and any email that mentions it
    is dropped whole. This is as built.
  - **A parent-labelled "Huddle" email is the only exception**; see `docs/assistant-spec.md`, A1.
  - Quoted reply history is stripped.
  - Senders that fail DMARC/SPF/DKIM are skipped.
  - Documents are treated as untrusted: the model can only suggest inbox items.
  - No email content is logged.
  - Caps: 25 emails per check, and 60 Claude reads a day across the whole inbox.
- Setup steps: `docs/school-import-setup.md`.
- The school import is the first **assistant** capability. What the assistant does next (letters
  and photos, quick add, questions, weekly digest, meal ideas) and the rules they all follow are in
  **`docs/assistant-spec.md`**.

## 5. Non-functional requirements (all met in v1.0)
- **Runs unattended 24/7.** A single uvicorn process with an in-process scheduler (sync every
  60 s, daily reset, backup, calendar cache, school email).
- **Survives network loss.** Google and Open-Meteo failures degrade to cached or offline states
  and never produce an error page. Page loads wait at most 6 s for the calendar.
- **Survives a faulty widget.** A widget that can't be loaded or drawn is replaced by a card saying
  so, and the rest of the wall keeps working.
- **Visible health.**
  - Top-bar sync dot: hidden when healthy, amber after 5 minutes of failures, red when a
    reconnect is needed.
  - Admin → Sync.
  - `/health` for Docker.
  - Admin → System → The wall: when the display last checked in, and any page errors.
  - Logs warn once per outage and record "recovered" once.
- **Data safety.** Nightly backups taken with SQLite `VACUUM INTO` and integrity-checked:
  - keeps 14 daily plus 8 weekly
  - includes the token encryption key
  - Admin shows the latest backup and has "Back up now"
  - the restore guide is in the README
- **Touch-first and legible** from 1–3 m (see 4.5).
- **Updates without reflashing:** `scripts/deploy.sh <tag>` on the G10 (backup through the
  running app, check out the release, rebuild in production mode, wait for `/health`). The app
  also takes a verified snapshot at startup whenever migrations are pending. Static files are
  revalidated on every load, so the tablet picks up new CSS/JS without clearing its cache.

## 6. Out of scope (for now)
- Access from outside the home. The display is **home network only** (decided 28 Sep 2026): no
  VPN, no public exposure.
- Opening the dashboard on family phones or tablets. **The wall display is the only screen**;
  phones use the Google apps. The one exception: **paired phones can use a small upload page** on
  the home network (see `docs/assistant-spec.md`). It's not a dashboard.
- Voice control.
- Multiple physical displays or multi-device sync.
- Phone notifications beyond what Google's own apps provide.
- Points or rewards for chores.
- A companion phone app. Google Tasks and Calendar are the "add from anywhere" apps.

## 7. Key decisions (with reasons)
- **Google only** for calendar and tasks. Tasks and shopping sync with Google
  Tasks because Google Keep has no usable API.
- **Admin is schedule-only for tasks.** Editing happens in Google Tasks, where the family already
  works.
- **Split hardware:** the G10 server and the tablet display. This decouples display reliability
  from the home-automation box.
- **Web app in Fully Kiosk, not native.**
- **Stack: FastAPI + Jinja2 + HTMX + Gridstack + SQLite, no JS build step** (see 9.1). Alpine.js
  was dropped because it was unused.
- **Classroom:** API access needs the school's approval (not yet asked). Until then, spellings
  come in via screenshot upload. Two possible upgrades:
  - Classroom guardian email summaries, which give homework titles and due dates only
  - a read-only Classroom API app, which would make spellings fully automatic
- **Claude for extraction.** Structured tool output, validated server-side, approval-gated.
- **Consent to the Anthropic API.** The family consents to sending the following to the Anthropic
  API:
  - school emails and uploads (built)
  - later, per assistant capability: typed requests, calendar event titles and times, task titles,
    homework, children's first names and year groups, and **allergies and dislikes** (health data,
    for meal ideas)

  **Anthropic does not retain API prompts or outputs by default** for the models Huddle uses
  (Sonnet and Haiku), and **doesn't train on them**. Content flagged by its automated safety
  systems may be kept for **up to 2 years**. A 30-day retention requirement applies only to the
  Claude Fable and Mythos models, which Huddle does not use. Zero data retention is a contract
  arrangement and doesn't apply here. (Corrected 30 Sep 2026; the earlier text said 30 days by
  default.) What each capability sends is in the assistant spec's data table
  (`docs/assistant-spec.md`, section 4).
- **OAuth app set to "Internal"** (Workspace), so the restricted Gmail scope needs no Google
  verification and there's no 7-day token expiry. *Corrected 3 Oct 2026: the app is External,
  because the main account is a personal gmail.com one. It's published "In production" and
  unverified instead, which also avoids the 7-day expiry (12.1).*

## 8. Open questions
1. **Classroom:** ask the school about guardian summaries and/or read-only API access (see 7).
2. **Meal planning:** the basic weekly plan is built. Links to recipes or the shopping list are
   not decided.
3. **HTTPS and hostname via Caddy** (9.7) are not deployed yet. Until they are, reconnecting
   Google must be done from `localhost` on the G10 or through an SSH tunnel.
   - Google needs HTTPS on a real public domain for OAuth callbacks, so Caddy needs a **real
     domain with a DNS-01 certificate, pointing at the LAN IP**. A `.lan` name won't work.
   - Still deferred.
4. **Checks to do on the tablet:**
   - Does Fully Kiosk suppress the Android keyboard when ours is on?
   - Does a touch tap on the shopping "Add" button work?

---

## 9. Technical architecture

### 9.1 App framework (decided)
Python 3.14, FastAPI, Jinja2 server-rendered fragments, HTMX 2 (each widget re-renders itself),
and Gridstack.js. JS libraries are vendored at pinned versions, with no npm or build step.
Structure:
- `app/routers/`: thin HTTP layer
- `app/services/`: domain logic
- `app/widgets.py`: registry; adding a widget means a registry entry plus `DEFAULT_LAYOUT`
- `app/auth.py`: Admin sessions

### 9.2 Hosting (decided)
Fully local on the G10. The only external services are Google (Calendar, Tasks, Gmail),
Open-Meteo, and the Anthropic API (the school import, optional).

### 9.3 Storage (decided)
SQLite in WAL mode, with `synchronous=NORMAL` on every connection. Migrations are idempotent
blocks in `init_db()` today; v1.1 moves to numbered migrations (9.8). It holds:
- layout, local task and list mirrors, the sync queue and status
- a calendar cache
- homework and word lists
- the import inbox
- settings
- Fernet-encrypted Google tokens

### 9.4 Refresh model (decided)
Polling, not WebSockets:
- widget revisions every 30 s
- calendar every 180 s
- weather every 900 s
- sync dot every 60 s
- day/night and date switch timers set from the server

### 9.5 Google OAuth (decided)
- One account, one OAuth client. *Corrected 3 Oct 2026: the client is External (the connected
  account is a personal gmail.com one), in Testing until it's published. Several accounts, each
  with its own jobs: see 12.*
- Scopes: `calendar.readonly`, `tasks`, `gmail.readonly`, `calendar.events`, `openid email`.
- Features check the scopes actually granted, so an older connection keeps working until it's
  reconnected.
- Tokens are encrypted at rest. Only `invalid_grant` disconnects.
- Google Photos (v1.1) uses its **own separate "Photos account" sign-in** with a second OAuth
  client (10.2). It needs no reconnect of this connection.

### 9.6 Layout engine (decided)
- Gridstack, 12 columns. Every drag or resize persists to `layout_state`, which validates each
  item and clamps it to the grid.
- New widgets are added to existing installs without moving the others.
- `layout_state.is_visible` and `school_days_only` are set in Admin → Display → Widgets (10.3,
  `app/services/layout.py`).

### 9.7 Containerisation (decided)
- The display backend and Home Assistant run in Docker Compose on the G10, with a bind-mounted
  `./data/family-display` and one shared `.env`.
- **Docker log rotation is not configured yet** (see 10.12).
- **Caddy** as the reverse proxy with automatic HTTPS remains the plan, but is not yet deployed
  (see 8.3).

### 9.8 Platform work (v1.1, first)
Done first in v1.1, as part of 10.0:
- **Numbered DB migrations.** A `schema_migrations` table; each change is applied once and
  recorded. The existing idempotent `init_db()` blocks become migration 1.
- **A dependency lock file with hashes** (uv or pip-tools), plus **Dependabot or Renovate** update
  PRs.
- **Playwright browser tests in CI.** A small smoke suite covering drag vs scroll, the on-screen
  keyboard and tasks folding, and later the banner and idle screen.
- **Type checking in CI** (pyright or mypy), introduced gradually.
- New interactive pieces (idle screen, banner, handwriting canvas) are **small plain-JavaScript
  modules**. Still no build step.
- **Pin the Docker base image by digest.**

**Stay on Python** (decided). A Go rewrite was considered and rejected: there's no performance
need, the rewrite and the test suite would be a large cost, and Go's image/HEIC libraries are
weaker.

---

## 10. Next iterations (v1.1 and v1.2)

Chosen themes, 28 September 2026: **widget visibility**, a **notification banner**, and an **idle
screen with photos**. A spec review the same day added improvements to tasks, the calendar,
meals, the shopping list, avatars, homework and practice, school term dates, and Home Assistant.
An external-sources review the same day added platform work (10.0) and corrected several details
below. Everything below is **decided** unless it's marked *open*.

**Releases** (decided):

| Release | Contents | Build order |
|---|---|---|
| **v1.1**: daily-use wins | 10.0 Platform work & Admin tabs, 10.6 School term dates, 10.3 Widget visibility, 10.4 Tasks, 10.1 Notification banner, 10.2 Idle screen & Photos | 10.0 → 10.6 → 10.3 → 10.4 → 10.1 → 10.2 |
| **v1.2**: richer widgets | 10.5 Calendar, 10.7 Meals, 10.8 Shopping, 10.9 Avatars, 10.10 Homework & practice, 10.11 Home Assistant | 10.9 → 10.10 → 10.5 → 10.7 → 10.8 → 10.11 |

**v1.1 build order:**
1. **10.0 Platform work and Admin tabs**
2. 10.6 Term dates: manual entry and bank holidays first; Claude extraction second
3. 10.3 Visibility
4. 10.4 Tasks
5. 10.1 Banner
6. 10.2 Idle + Photos

10.6 comes before 10.4 and 10.3's "school days" option because both depend on term dates. 10.2
needs its own Photos sign-in, not a reconnect of the main Google connection.

**Effort and risk:**

| Item | Effort / risk |
|---|---|
| Admin tabs | S–M / low |
| 10.3 | M / med |
| 10.6 | M / med |
| 10.4 | L / med |
| 10.1 | M / med |
| 10.2 | L / **high** |
| 10.5 | L / med |
| 10.7 | M / low |
| 10.8 | M / low–med |
| 10.9 | S–M / low |
| 10.10 | M / med |
| 10.11 | M–L / med |

**Before building 10.2, confirm or buy Fully PLUS and test waking behaviour on the tablet.**

### 10.0 Platform work and Admin tabs
- Everything in 9.8.
- **Admin is split into tabs** before more sections are added: Family · School · Display ·
  Google & Sync · Assistant · System. `settings.html` is currently about 507 lines with 14
  sections, and v1.1–v1.2 add about 12 more.
- Family members gain an **`is_parent` flag and an email address**. They're needed by assistant
  A1 (parent tasks) and A4 (digest email).
- **Touch targets are at least 48 px**, with generous spacing, because young children use the
  display. For reference, WCAG 2.5.8 (AA) asks for 24 px and 2.5.5 (AAA) for 44 px.

### 10.1 Notification banner
A slim banner under the top bar that tells the family what's coming up without anyone opening a
widget. It must not cover the grid's drag handles or steal taps.

**Triggers.** All four are on by default, and **each can be switched off in Admin**:
1. **Events starting soon**, e.g. "Swimming at 16:30 (in 25 min)".
   - Lead time is the **smallest `popup` reminder override** on the event. If the event uses the
     calendar's defaults (`useDefault`), Huddle uses the `defaultReminders` returned by
     `events.list` (readable with `calendar.readonly`). Otherwise it uses an **Admin setting
     (default 30 min)**.
   - **The lead time is capped at 2 h.** Otherwise a day-before reminder would show a banner for
     24 h.
   - Only calendars selected in Admin; all-day events are excluded.
2. **Homework due**: "Due tomorrow" from 16:00 the day before, and "Due today" in the morning.
3. **Today's school events**, from approved school-inbox dates, e.g. "Non-uniform day".
4. **Chores left late in the day**, e.g. once the Evening group starts: "3 chores still to do".

**Behaviour.**
- **Every banner shows the person's coloured name pill** (or "Everyone"). All banners are visible
  to the whole family.
- **Sound can be switched on or off per trigger in Admin** (default off).
- At most 2 banners at once, with "+N more".
- Tapping one dismisses it for that occurrence.
- They clear themselves once the event starts or the item is done.
- **Quiet hours:** no banners and no sounds. Quiet hours are **separate from night mode**: default
  **21:00–07:00**, set in Admin. So a 19:30 club still gets a banner, even though night colours
  start at 19:00.
- Uses the existing 30 s refresh; no push.

### 10.2 Idle screen and Google Photos
**Huddle owns idle behaviour.** Huddle draws the idle overlay and handles waking.
- In Fully Kiosk, **turn off its own screensaver and screen-off timer**.
- Huddle **dims** for idle, using `fully.setScreenBrightness` when `typeof fully` is available, and
  a dark overlay otherwise.
- **Overnight screen-off uses Fully's own wake/sleep schedule, set by hand** in Fully (needs
  PLUS). **A screen Fully has turned off does not wake on a tap**, so screen-off is for overnight
  only.

**Modes and timing.** All of these are Admin settings:
- the idle delay (default 5 min)
- what happens when idle: **photo slideshow**, **stay on the dashboard**, or **dim**
- what happens at night (e.g. dim instead of the slideshow)

The overnight screen-off times are not a Huddle setting; they're set in Fully (see above).

**Waking.** The first tap only wakes the screen; it never ticks a task or presses a button. The
display never goes idle while the on-screen keyboard is open, during a drag, or while a banner
has just appeared.

**The slideshow** shows full-screen photos with a readable overlay:
- the **clock and date**
- the **next event** today
- the **weather**

Banners stay visible over it.

**Photos account (decided).** Photos come from a **separate "Photos account" sign-in**. The
family's photos are in a **personal Google account**, but the main OAuth app was thought to be
Internal to the Workspace organisation, unable to reach personal accounts. *Corrected 3 Oct 2026:
the main app is External (12.1). Photos keep their own sign-in for now (12.8).*
- A **second OAuth client** in an External/Testing Cloud project, with the personal account added
  as a test user.
- Its only scope is `https://www.googleapis.com/auth/photospicker.mediaitems.readonly`.
- The token is only needed while picking and downloading, so Testing mode's 7-day expiry doesn't
  matter. Signing in again when re-picking is acceptable.
- It needs **no reconnect of the main connection.**

**Picker flow.** In Admin, a parent picks photos:
1. `sessions.create` with `pickingConfig.maxItemCount=30`.
2. Admin shows the `pickerUri` as a **QR code or link**, to open on a phone signed in to the
   personal account. It can't be put in an iframe.
3. Huddle polls the session using `pollingConfig`.
4. `mediaItems.list`.
5. Huddle downloads each item using its `baseUrl` with a Bearer token, sized to the display panel:
   **`=w2560-h1600`** for the Idea Tab Plus (use `=w1920-h1200` on the Tab A9+). baseUrls expire after
   60 min. Copies are kept in `data/`.
6. `sessions.delete`.

**Photos.**
- A snapshot, not a live album. Re-pick to change the set.
- **At most 30 photos are kept.** The slideshow **reshuffles its order weekly**.
- Photos are **not included in backups**; they can be re-picked.
- Needs the Photos Picker API enabled in the second Cloud project.
- Live album sync, like a Nest Hub, isn't available to third-party apps: Google removed album
  access for other apps in March 2025. A Google Drive folder was considered as a live alternative
  and not chosen.

**The Photos widget is removed from the dashboard.** Photos appear on the idle screen only. The
removal is a migration: delete its `layout_state` row and its registry entry (see 10.3).

### 10.3 Choosing which widgets are shown
Admin → **Widgets**: every widget listed with a **Show/Hide** switch. It sets
`layout_state.is_visible`. The dashboard already leaves hidden widgets out of the grid, but that
alone doesn't close the gap or skip their data (see below).

- **Admin only.** The unauthenticated hide endpoint was removed on purpose.
- **Hiding a widget closes the gap**: the widgets below it move up to fill the space and keep their
  order. Showing it again puts it back in its saved position, or the nearest free space.
  - The grid uses Gridstack `float: true`, so **closing the gap needs custom server-side
    shifting** of only the widgets below the hidden one.
  - This must only fill the hidden widget's space. It must never rearrange the rest of the
    family's layout. In particular, don't switch Gridstack's `float` for the whole grid.
- **"School days only"** per widget: an optional switch that shows the widget only on school days,
  using the term dates (10.6). Useful for Homework and Practice words.
- A hidden widget is excluded from `/api/rev` polling, and **its loader is skipped**. Today
  `dashboard.py` loads every widget's data up front.
- The Photos widget removal (10.2) is a migration here: its `layout_state` row and its registry
  entry.

### 10.4 Tasks
- **Where a task lives.** Tasks synced to Google show no marker. **Local-only tasks** (a person
  with no linked Google Tasks list) get a small "on this display only" icon, because they won't
  appear on phones.
- **Adding tasks.** Google Tasks stays the main place. The Tasks widget gains a PIN-free
  **"+ Add"** for quick one-offs. The task syncs if that person has a linked list, and is
  local-only otherwise.
- **Time of day.** Each task can be set to **Morning**, **After school** or **Evening** (default:
  no group). This is stored locally, like repeat days, because Google Tasks can't hold it: the
  Tasks API's `due` field is date-only, and it discards any time of day on write.
  - The widget shows all groups, with **the current group first and highlighted**. Earlier groups'
    unfinished tasks stay visible.
  - Group boundaries are an Admin setting (proposed: Morning until 12:00, After school
    12:00–18:00, Evening after 18:00).
- **Missed one-offs.** A one-off not done by the end of its day **carries over, marked late**
  ("from yesterday", or "from Mon"), until it's done or deleted.
- **School days.** A new repeat option alongside the Mon–Sun chips. "School days" follows the
  school's term dates, so school-morning chores skip holidays and INSET days. Term dates are
  described in 10.6.
  - **When term dates are missing**, school days are Mon–Fri minus bank holidays, and Admin shows
    a warning such as "Term dates missing for 2026–27".

### 10.5 Calendar
- **Adding events.** A PIN-free "+" on the calendar adds a simple event: title, day, optional
  start and end time. It always goes into **one designated shared calendar** (for example,
  "Family"), chosen in Admin, and never into personal or work calendars. Editing and deleting
  stay in Google Calendar.
  - **A quick-added event for one person is saved with a name prefix**, e.g. "Alanna: Dentist".
    It's clear on phones, and the person filter's name matching picks it up.
- **More views.** A **week view** (7 columns with times) and a **today/agenda list** join the
  month grid and day view. **Admin picks the default view**, and the widget returns to it after
  a few minutes idle.
- **Filter by person.** Tap a person's name pill to show only their events.
  - Ownership is decided by **calendar first**: Admin links each Google calendar to a family
    member, and a shared calendar counts for everyone.
  - If no calendar is linked, the fallback is the **person's name appearing in the event title**.
    The name-in-title fallback applies inside shared calendars too.

### 10.6 School term dates
- The school inbox learns a new item type, **term dates**: term start and end, half-terms and
  INSET days.
- **Sources, in order:**
  1. **manual Admin entry** (add or edit by hand)
  2. the **GOV.UK bank-holidays feed** (`https://www.gov.uk/bank-holidays.json`, England and
     Wales)
  3. **Claude extraction from the school's term-dates PDF**, which a parent approves
- Croydon Council and Gresham publish term dates as **PDF only, with no iCal feed**. Gresham's is
  a colour-coded grid, so extraction needs vision and a careful parent check. The council's dates
  don't include INSET days. **Check them once a year** after approving.
- They drive the "school days" repeat option (10.4) and each widget's "school days only" option
  (10.3).
- **They appear on the Huddle calendar** as subtle all-day bars for holidays, half-terms and INSET
  days. These are local only, **not written to Google**.

### 10.7 Meals (built)
- **Favourites.** Past meals are remembered. When planning, pick from favourites (most used first)
  instead of typing. A meal can be starred or removed from favourites.
  - *As built:* every meal planned before is a favourite, counted by the days it was planned
    (re-typing a day never counts twice). On the wall, a day not planned yet has a star: one tap
    opens the tablet's own list of favourites (starred first, then most used). Admin → Family →
    Meals stars, removes (and puts back) favourites, and adds one with its link or notes before
    it has ever been planned.
- **Recipe link.** Each meal can have a link or short notes. The widget shows a small icon.
  - Tapping it on the tablet shows a **recipe card**. Huddle fetches the page server-side and
    builds a clean card (ingredients, steps, time) from the **schema.org `Recipe` JSON-LD** that
    most recipe sites publish (checked: BBC Good Food, Jamie Oliver, RecipeTin Eats).
  - A **QR code** to open the recipe on a phone is the fallback when no recipe data is found.
  - *As built:* the link and notes belong to the meal (its favourite), so every day it's planned
    shows the book. The card opens over the whole wall and holds off the idle screen for up to 30
    minutes untouched, for cooking from it. It shows no pictures, so the tablet never contacts the
    site. The QR code is always on the card. A card is read once and kept for a week; a failure
    is kept for an hour.
  - *Safety:* the fetch runs inside the home network, so it only follows plain http(s) links on
    the standard ports, checks that every address the site's name resolves to is public (never
    the router or anything else at home, including addresses tunnelled inside IPv6), connects to
    that checked address, re-checks every redirect, reads at most 2 MB of uncompressed HTML
    (a compressed answer is refused, never inflated), gives up after 10 seconds in all, and parses
    the page in time proportional to its size (`app/recipes.py`).
  - Why not show the site itself: 9 of 12 major UK recipe sites checked forbid being shown inside
    another page (X-Frame-Options/CSP), and navigating the kiosk away to the site would be a kiosk
    escape.

### 10.8 Shopping list (built)
- **Quantities**, e.g. "Milk ×2". **Stored in the Google Tasks title as a suffix**, so phones see
  it too. Google Tasks notes only show as a truncated preview, so notes weren't chosen. Huddle
  parses `x2`, `×2` and `2x` at either end ("2x milk", "Milk x 2", "Milk 2x"); the wall shows the
  quantity as a small "×2" badge. Items added on the wall are written as "Milk ×2"; titles typed
  on a phone are read as they are and left alone, until something is added onto them from the
  wall. Adding something already on the list (unticked) adds to its quantity instead of a second
  row ("Milk" twice is "Milk ×2", and that row is rewritten in Huddle's form); a ticked one stays
  in the basket and the new one is a row of its own. If that item was deleted on a phone
  meanwhile, it comes back as a new task rather than being lost. A number with an x at the end of
  a name is read as a quantity, so a pack size like "Paracetamol 16x" shows as ×16.
- **Admin display options** (Admin → Display → Shopping list). Choose between a **simple list**
  (today's) and a **grouped by category/aisle** layout: fruit & veg, bakery, dairy & eggs, meat &
  fish, chilled, frozen, cupboard, drinks, snacks & sweets, household, health & beauty, baby,
  other. Ticked items sit together at the end ("In the basket").
  - Categories are assigned automatically from a built-in word list (the phrase that ends the
    name wins, so "orange juice" is a drink), can be corrected per item, and are remembered for
    next time by the item's name. On the wall, tapping an item's name in the grouped view opens
    the tablet's own list of aisles.
  - **The order of the groups is set in Admin** with up and down buttons, into the order of your
    usual supermarket. *Changed from "drag"*: Huddle has no drag-to-sort library, and buttons are
    easier to hit on a touch screen.

### 10.9 Family members and avatars
- Each person's avatar can be **a coloured initial** (today's), **an emoji**, or **a photo**,
  chosen per person in Admin → Family Members.
- Photos are uploaded in Admin, cropped round and resized small (about 256 px). They're **stored
  in the database**, so the nightly backup includes them: backups only copy the database and the
  key, not other files in `data/`.
- The avatar appears wherever the name pill does: tasks, homework, practice words and banners.
  The contrast rules from 4.5 still apply.

### 10.10 Homework and handwriting practice
- **Subject icons and colours.** Maths, English, Reading, Science, Topic and Other each get an icon
  and a colour tint, so children can spot them quickly. The subject is picked in Admin or by the
  school inbox, and "Other" is the fallback.
- **Done history.** Children can already tick homework done on the tablet (v1.0). v1.2 adds a
  record of **when** each item was ticked, shown in Admin, so parents can see what was done and
  when.
- **Reading log.** A per-child "Read tonight ✓" daily tick, like "Practised today". Admin shows a
  simple history, e.g. the last 4 weeks, to help with the school reading record. No points.
- **Write-on area for practice words.** Tapping a word opens a large handwriting area:
  - lined, like school paper, with the word shown above in Playwrite GB
  - the child writes it freehand with a finger or stylus
  - Clear, and Next word
  - no marking or scoring, and nothing is saved
  - It must not trigger Gridstack drags; it opens as a full-screen overlay.
- **Pen input.** The target is the **Lenovo Tab Pen on the Idea Tab Plus** (3):
  - When `pointerType: "pen"` is seen, draw only with the pen and **ignore touch pointers while the
    pen is down**. This is how a web page does palm rejection; Android doesn't do it for browsers.
  - Use `touch-action: none` on the canvas, and use pressure for stroke width if it's reported.
  - **Fallback** for finger or rubber-tip stylus use (the Tab A9+, or if the pen turns out to report
    `"touch"`): lock to the first pointer and reject contacts with a large `width`/`height`.
  - *Open:* confirm the pen's browser behaviour on the device (3, test 1).

### 10.11 Home Assistant
Home Assistant already runs on the G10.
- **Huddle status to HA.** A token-protected `GET /api/ha/status` returns JSON:
  - sync state
  - chores left per person
  - homework due today or tomorrow
  - school inbox items awaiting approval
  - last backup age

  HA reads it as REST sensors (about every minute) for its own automations, e.g. flash a light when
  sync needs attention. The token is generated in Admin and can be regenerated.
  - The status feed stays REST: HA's `rest:` integration supports headers and several sensors from
    one resource. An HA webhook trigger is an optional later addition for instant alerts. MQTT
    isn't needed.
- **Home Assistant widget on the display.** Admin chooses the entities. Huddle uses a
  **non-admin HA user's** long-lived access token, stored encrypted like the Google tokens:
  - **Lights and scenes:** tap to toggle a light or run a scene (e.g. "Bedtime").
  - **Heating:** current temperature, plus boost or up/down on chosen thermostats. The family's
    heating is **Hive**. There's no generic HA "boost", so boost uses Hive's
    `hive.boost_heating_on` service, or the widget runs **HA scripts** (`script.turn_on`) that the
    family sets up. Up/down uses `climate.set_temperature`.
  - **Status tiles, read-only:** doors or windows open, bin day, washing machine done, and so on.
  - **Locks and the alarm are not included.** If they're ever added, each action needs the Admin
    PIN.
  - If HA is unreachable, the widget shows an offline state and never an error page. Tiles update
    on the normal refresh; HA's websocket push is *open* as a later improvement.

### 10.12 Carried over (smaller)
- Deploy Caddy with a hostname and HTTPS (8.3).
- Add Docker log rotation to `docker-compose.yml` (json-file, `max-size: 10m`, `max-file: 3`).
- Ask the school about Classroom (8.1).
- Do the tablet checks (8.4).
- **Check Fully PLUS** (Settings → About, or the licence page), and **buy it if missing**.
- *Open:* **pull a CI-built image instead of building on the G10.** A release workflow would
  push the image to GHCR on each tag and `scripts/deploy.sh` would `docker compose pull` it, so
  the G10 runs exactly the image CI tested and needs no PyPI or Docker Hub access. Decided 30 Sep
  2026 to keep building on the G10 for now; the pull stays manual either way, because a deploy
  runs migrations.

### 10.13 Cross-cutting requirements for v1.1/v1.2
- **Offline behaviour, per feature:**
  - banners work from the calendar cache
  - the HA widget shows an offline state
  - the assistant shows "unavailable", and manual forms still work
  - photos show from the local copies
- **Tests:** respx mocks for the Photos Picker and HA; frozen clocks for banners and quiet hours;
  Playwright for idle, wake and the banner.
- **Performance on the tablet:** slideshow crossfades use CSS opacity only; the handwriting canvas
  size is capped.
- **Backups:** new data lives in the DB, including the HA and status tokens (encrypted), avatars
  and term dates. Photos are excluded.
- **Photos Picker sessions** are cleaned up with `sessions.delete`.
- **Migrations** go through 9.8's numbered migrations.

### Things to know up front
- **Cost:** about $3–6 a month is typical for the assistant. The cap is set and enforced in US
  dollars, the currency Anthropic bills in (11.6). Fully PLUS is about US$10–11 one-off per
  device, depending on region.
- **Reconnects:** none planned. A4's digest email (which needed Gmail send and a reconnect) is
  deferred (11.6). **Photos use their own separate sign-in.**
- **Not bought yet (30 Sep 2026):** the Lenovo tablet and Fully PLUS. Home Assistant is not set up
  yet either; it is a separate project (11.5).
- **Privacy:** see 7.
- **Hardware:** a new Lenovo Idea Tab Plus 12.1" with pen, under £350 all-in. Run the 5 checks in 3
  within the Argos return period. A screen Fully has turned off won't wake on a tap.
- **Workspace admin:** keep Huddle trusted under Security → API controls ("Trust internal apps").
  *Only if a connected account is in a Workspace; the main account isn't (12.1).*
- **Term dates** come from PDFs; check them once a year.

---

## 11. Decisions from the 30 Sep 2026 review

A spec review against the code and external sources on 30 Sep 2026 asked 15 questions. These are
the answers and what they change. Items marked *proposed* are the design that follows from an
answer; they're decided in outline and settled in detail when built.

### 11.1 More than one Google account (changes 9.5 and 10.5)
*Superseded on 3 Oct 2026 by section 12.* Any account can now do any job, and the client is
External, not Internal. The two decided points below still stand. The proposed design and the
open question are kept as a record.

- **Decided:** Huddle can read calendars from **more than one Google account**, for when a
  parent's or child's calendars live in another account.
- **Decided:** each child gets **their own Google calendar**, plus a general **Family** calendar.
  Calendar-to-person linking (10.5) then does the work; the name-in-title fallback stays for
  events in the Family calendar.
- *Proposed design:*
  - The existing connection stays the **primary account**. Tasks, shopping, school email, the
    Family calendar that "+" adds to, and approved school events all stay on it.
  - **Extra accounts are calendar-read-only** (`calendar.readonly` only). Admin lists them, each
    with its own Connect/Disconnect and calendar picker. Their calendars join the same
    selection, colours, person links, cache and offline rules as the primary account's.
  - Each account's token is its own `auth_tokens` row; sync status and the top-bar dot report
    per account.
  - **An account outside the Workspace** (e.g. a personal gmail.com) can't use the Internal
    OAuth client. It needs a second, External client, like Photos (10.2), whose Testing-mode
    refresh tokens expire after 7 days — too short for a calendar that must stay connected. So
    the recommended setup for a non-Workspace account is to **share its calendars into the
    primary account**, which needs no code and no second client. Extra-account connections are
    for Workspace accounts.
  - *Open:* are the other accounts inside the Workspace? That decides whether the extra-account
    code is needed at all, or calendar sharing covers it.

### 11.2 Two children, one school, a second later (changes 4.3, 4.8 and 10.6)
- **Decided:** support several children properly. Today: two children, one in Year 4 at
  Gresham, one not yet at school.
- **Built.** A **school** is its own record (name, school email senders, term dates), kept under
  Admin → School → Schools. Each family member optionally belongs to one (Admin → Family). A
  nursery can be a school too, with its own dates.
  - Term dates (10.6) belong to a school, not to the whole family. Overlap checks are within one
    school.
  - The "School days" repeat option (10.4) follows **the task owner's** school. A task for a
    parent or a child without a school follows **the family's school day** (any child's school
    is open), so a parent's "Pack lunches" still skips half term. *Changed from the proposal*
    (Mon–Fri minus bank holidays), which would have shown it through every holiday.
  - A widget's "school days only" (10.3) shows when **any** child with a school has school that
    day. With nobody linked to a school yet, every school counts; with no schools at all, school
    days are Mon–Fri minus bank holidays.
  - The school email check reads every school's senders in one search, so all schools together
    keep the old limit of 20 senders. An email's school is the one whose senders list its sender
    (the oldest, if two do). Claude is offered only that school's children (a school nobody is
    linked to yet gets the children with no school, never another school's), so a one-child
    school pre-fills the child, and a term-dates letter goes to that school's dates (the inbox can
    change it once there are two schools).
  - With two or more schools, the calendar bars, "no school" banners and countdowns name the
    school ("Gresham: Half term"); with one, nothing reads differently.
  - Migration 10 moved the term dates and senders onto a Gresham record and linked every family
    member with a year group to it. **Check Admin → Family after deploying:** the Year 4 child
    should show Gresham, and the younger child "No school" until they start.
  - "Whether it has Classroom" was left out: nothing reads it yet.

### 11.3 Arbor and ParentMail (changes 4.8 and assistant A1)
- **Decided:** the school sends through **Arbor**, **ParentMail** and ordinary email.
- *Proposed design:*
  - Both apps send email notifications. Whether a notification carries the letter itself (text or
    PDF) or only a link to the app decides the route. *Open:* forward one real example of each to
    check.
  - If the email carries the content, add the app's sender to the school's allowlist, and the
    existing email check reads it.
  - If it carries only a link, the route is a **screenshot or PDF** uploaded through Admin now, and
    the phone upload page (assistant A1, built). Huddle will not log in to Arbor or ParentMail on
    the family's behalf: no public API for either was found, and storing a parent's password
    there would be a new and larger risk.

### 11.4 Sunset-based night mode (changes 4.5) — built
- **Decided:** Auto appearance follows **sunset and sunrise** for the weather location, with
  **19:00–07:00 as the fallback**.
- *Proposed design:*
  - Sunrise and sunset come from Open-Meteo's daily forecast for the weather location, fetched with
    the forecast Huddle already makes, and cached with it.
  - Night starts at sunset and ends at sunrise. The fallback applies when there is no weather
    location, no cached times for today, or the times are unusable (missing, or sunset before
    sunrise).
  - **Every fallback is logged once per day with its reason**, as a code: `no_location`,
    `no_forecast`, `stale_forecast`, `bad_times`. Admin → Appearance shows today's source
    ("Sunset 18:42 from the forecast" or "Fixed 19:00–07:00: no forecast yet") and the most recent
    fallback reason.
  - The existing timers switch day and night without a reload, so nothing on the tablet changes.
  - Quiet hours for banners (10.1) stay a separate fixed setting.

### 11.5 Home Assistant is a later, separate project (changes 10.11)
- **Decided:** notifications to parents' phones through Home Assistant's companion app are
  wanted, for Huddle being unreachable, sync needing attention, and a stale backup.
- Home Assistant is **not set up yet** and is its own project. 10.11 stays as specified; its
  status feed (`GET /api/ha/status`) is what those phone notifications will read. Presence-based
  screen wake using Fully's REST API also waits for it.

### 11.6 Assistant: dollars, no digest email yet, no voice (changes the assistant spec)
- **Decided:** the monthly assistant cap is **set and enforced in US dollars**, the currency
  Anthropic bills in. No exchange-rate setting. (Assistant spec 4 and decision 2 there.)
- **Decided:** the digest's **email is deferred** (assistant A4). The digest ships as the
  on-display card first; email or phone delivery is decided later. No Gmail send scope and no
  Google reconnect for now.
- **Decided:** **voice stays out of scope** for the next two releases.

### 11.7 Deferred, with no change now
- **HTTPS and a hostname** (8.3) stay deferred; reconnecting Google keeps using `localhost` on the
  G10 or an SSH tunnel. When it's built, `docs/https-setup.md` gives the step-by-step setup
  (domain, DNS-01 certificate, Caddy, the new OAuth redirect URI).
- **Off-box backups** (README, "Keep a copy off the box") stay a manual job for now.
- **Tablet and Fully PLUS** aren't bought yet. The five checks in 3 still apply before relying on
  the pen (10.10), and 10.2 downloads photos at the Tab A9+ size until the new tablet arrives.
- **Clubs and activities** aren't in Google Calendar yet. Adding them as recurring events in each
  child's calendar is setup, not code, and banners, the agenda and the week view pick them up.
- **Build order** after v1.2: not decided yet.

### 11.8 Small features added from the review
- **"Next up" strip** (built). Under the banner bar, one item per person with something still to
  come today: their pill, the event, its time and "in 25 min"; events for no one in particular
  show as Everyone. Read from `calendar_cache` only, so it works offline. Whose event it is follows
  the calendar's person filter (10.5): a calendar linked to the person, else their name in the
  title. All-day events and term-date bars are left to the calendar and banners. It wraps onto a
  second line rather than scrolling, and like the banner bar its refresh waits while the wall is
  in use. Admin → Display → Banners has an on/off switch (default on).
- **Countdowns** (built). "Half term in 21 days", "Trip to Gran in 3 days": after the day's events
  in the same strip, under a "Counting down" label, the nearest three, each optionally one
  person's (their pill). Two sources: dates added in Admin → Display → Countdowns (a name up to 60
  characters, a date from today to two years ahead, optionally whose), and the next half term or
  holiday from the term dates (10.6) once it's under 60 days away, which can be switched off
  there. A date that has passed stops showing; Admin lists it greyed until someone deletes it.
  Countdowns show even when the next-up events are switched off. Once schools are per child (11.2),
  the school break becomes one per school.

---

## 12. Several Google accounts, each with its own jobs (decided 3 Oct 2026)

Replaces 11.1's proposed design. Today Huddle has **one** Google connection, and it does every
Google job. The family's Google life is spread over several accounts: on 3 Oct 2026 the first
school email check found nothing because the school writes to a different account from the
connected one. This section lets Admin connect **any number of Google accounts**, say **whose**
each one is, and choose **which jobs** each one does.

### 12.1 What was decided
- **Any account can do any of four jobs**, ticked per account in Admin:

  | Job | What it does | Google scope it asks for |
  |---|---|---|
  | **Calendars** | Its calendars can be picked to show on the wall | `calendar.readonly` |
  | **Tasks & shopping** | A person's task list, or the shopping list, can be one of its Google Tasks lists | `tasks` |
  | **School email** | Its inbox is read by the school email check (4.8) | `gmail.readonly` |
  | **Writing events** | The Family calendar that "+" adds to (10.5) and the calendar approved school events go to (4.8) can be one of its calendars | `calendar.events` |

  "Writing events" needs "Calendars" too (Huddle can only write to a calendar it shows), so ticking
  it ticks Calendars.
- **Each account has an owner**: a family member, or **Family** for a shared account. The owner
  is the default for everything in it:
  - its calendars count as the owner's in the person filter (10.5), or as Everyone for a Family
    account, and **any single calendar can be re-linked** (e.g. a shared Family calendar that lives
    in a parent's account);
  - its task lists are offered first when linking that person's list.
- **Each account grants only the scopes for its ticked jobs** (plus `openid email`, to learn its
  address). A child's calendar-only account never grants Gmail access. Ticking a new job later
  sends that account through Google's consent screen again.
  - Every consent request asks for the scopes of **all** the account's ticked jobs, with
    `include_granted_scopes=true`. Without it, the new token would cover only the new scope and
    silently drop the others.
  - Google then reports old grants too, including those of jobs unticked since. So **a feature
    runs only when its job is ticked and its scope is granted**; a granted scope alone is not
    enough.
- **One OAuth client for every account, set to "In production".** The main client is already
  **External**: the connected account is a personal gmail.com account, not a Workspace one (this
  corrects 7, 9.5 and 11.1, which assumed an Internal Workspace client). It is in **Testing**
  today, so its refresh tokens expire every 7 days. Switching it to **In production** fixes that
  for every account. It stays unverified: Google shows a "Google hasn't verified this app" screen
  when connecting, and caps unverified apps at 100 users, which doesn't matter for one family.
  No second client is needed, and 11.1's "share the calendars into the primary account" workaround
  isn't needed either (though sharing still works and needs no code).

### 12.2 Admin: the Accounts panel
Admin → Google & Sync gains a **Google accounts** panel, replacing the single "Google Account"
panel.
- **One row per account:** its address, the owner's pill (or "Family"), a chip for each ticked
  job, and its state: **Connected**, **Offline** (Google unreachable, the last check failed),
  **Reconnect needed** (its sign-in was revoked or expired), or **Needs a permission** (a job is
  ticked whose scope wasn't granted).
- Each row has **Edit** (owner and jobs), **Reconnect**, and **Remove**.
- **Add account:** pick the owner and tick the jobs, then **Continue to Google**. Huddle sends
  Google only the scopes for those jobs, with `prompt=select_account consent` so Google always
  shows its account chooser. Otherwise a browser signed in to one account skips the chooser, and
  "adding" the second account would quietly re-grant the first. Coming back, Huddle learns the
  account's address and its OpenID **`sub`**, Google's permanent account id.
  - **Accounts are identified by `sub`**, not by address, because an address can change. The
    address is for display.
  - **An account already in the list** isn't added twice. Its jobs are merged into that row, and
    Admin says so: "<address> is already connected; its jobs were updated." 
  - Google can let someone untick a permission on its consent screen. Huddle stores what was
    actually granted and shows "Needs a permission" for a job that's ticked but not granted,
    rather than failing later (features need the job ticked and its scope granted, 12.1).
- **Reconnect** opens Google for the same address (`login_hint`). Signing in as a different
  account (a different `sub`) on that screen is refused: "That's a different account. Use Add
  account for it." The token Google just issued for it is revoked straight away. Reconnecting
  keeps every calendar, list and setting linked to the account.
- **Unticking a job** stops Huddle using it straight away. The Google permission itself stays
  granted until the account is removed, because Google can't withdraw one scope on its own;
  revoking removes the whole grant. Admin says so: "Huddle no longer uses Gmail for this account.
  Remove the account to withdraw the permission."
  - Unticking Tasks & shopping keeps that account's list links and Google ids **dormant**, as
    Remove does (12.6). Re-ticking restores them, with no relink and no duplicates.
  - Re-ticking School email reads from **the later of its checkpoint and 14 days ago**. An old
    checkpoint would otherwise send months of backlog to Claude, and already-read emails are
    recognised by their records and `Message-ID` anyway.
- **Remove** first shows exactly what will change (its calendars leave the wall, which people's
  lists become "on this display only", whether the Family or school-events calendar is cleared,
  and that its school email stops being read). Then it **revokes the token with Google** and
  deletes the token, but **keeps the account's row, marked Removed**, so its id stays stable for
  its links, cache rows and Gmail records. Adding an account with that `sub` again revives the
  row and restores its links. See 12.6 for what happens to the data.
- **Where everything else is picked:**
  - The **calendar picker** groups calendars by account. Each calendar has its colour and its
    person link, which defaults to the account's owner.
  - **Family members' task lists** and the **shopping list** are picked from every account with
    Tasks & shopping, shown as "List name · account address", with the owner's account first.
  - The **Family calendar** and the **school events calendar** are picked from the writable
    calendars of accounts with Writing events.
  - The **School email** panel lists the accounts it reads, each with its last check.
- Owners: deleting a family member makes their accounts **Family** accounts. Nothing is
  disconnected.

### 12.3 Calendars across accounts
- A selected calendar is identified by **account and calendar id together**. Calendar ids like
  `primary` mean a different calendar in each account.
- Calendars are fetched concurrently across all accounts, under the existing 6 s request deadline.
  Each calendar falls back to `calendar_cache` on its own, as built for one account. An account
  that's offline or needs reconnecting shows its calendars from the cache with the "Last updated"
  note, and doesn't slow the others.
- **`calendar_cache` becomes per account.** This is new: today its rows are keyed by selection,
  range and calendar id, so `primary` from two accounts would collide. Today every (re)connect,
  `invalid_grant` and disconnect also wipes the whole cache.
  - Rows gain the account id.
  - The selection key covers every account's selection.
  - Clears are per account, so one account's reconnect or removal never empties another's.
  - `invalid_grant` **keeps** that account's cache, which is what lets a "Reconnect needed"
    account still show its calendars.
- **The same calendar shared into two accounts** shows once.
  - De-duplication compares real calendar ids: the `primary` alias (the live setting may hold it)
    is resolved to the account's own calendar id first.
  - It's shown through an account with writer or owner access and Writing events, if there is one,
    so it can still become the Family or school events calendar.
  - The picker marks the other copy "Shown through <account>" and won't select it twice. If the
    account it's shown through is removed, Admin offers to show it through the other one.
- **The family timezone** comes from the `primary` calendar of the oldest account with Calendars,
  cached once as today (the code reads `calendars/primary` of the connected account). It's kept
  when that account is removed.

### 12.4 Tasks and shopping across accounts
- Each linked list records **which account it lives in**: a family member's list (`profiles`) and
  the shopping list.
- Sync runs **per account** in each cycle. A transient failure (network, 401/403/429/5xx) stops
  only that account's pushes for the cycle, without counting retries, and only that account's
  lists skip reconcile. The other accounts sync normally. The one sync lock stays (single
  process).
- The queue is unchanged: payloads still name the local row, and the account is looked up at push
  time from the row's list.
  - A task's tombstone, when it moves to another person, keeps the old `profile_id`, so it already
    resolves to the old person's list and account.
  - **A hard-deleted shopping item's payload must carry the account and list id** as well as its
    Google task id (it carries the task id today), because the row is gone by push time and the
    shopping list may have moved account since.
- **Moving a person's list to a different list** (in any account) goes through `relink_profile`,
  and the shopping list's through `relink_shopping`, as today: local items are re-pushed to the new
  list and never treated as "deleted on Google".
- **Linking back to the same list never clears Google ids.** `relink_*` nulls every
  `google_task_id`, so re-linking the list an item already lives in would push it again as a new
  Google task. Reconcile would then pull Google's old copy back in as a new local row, doubling
  everything on both sides. Restoring a dormant link (12.2, 12.6) is not a relink.
- **While a link is dormant, local changes keep queueing and wait**, as they do for Reconnect
  needed. A dormant link counts as linked for queueing, so one-offs added on the wall, ticks,
  edits and shopping deletions are all kept in `sync_queue`. Restoring the link pushes the waiting
  rows first, then reconcile runs. A link that's later replaced by a different list goes through
  `relink_*`, which re-queues everything anyway.
- The top-bar sync dot shows the **worst** account's state. Admin's sync panel and `/health`
  report each account by its row number and state. `/health` stays 200 through any Google outage.

### 12.5 School email across accounts
- Every account with **School email** is read in each check, using the same school senders
  (11.2), the same SENDCo exclusion and the same rules (4.8). Each account has its **own
  checkpoint**; a new account's first check looks back 14 days.
- **The caps are for the whole family, not per account:** 25 emails sent to Claude per check
  across all accounts (oldest first), and 60 Claude reads a day across the whole inbox.
- **Gmail message ids are only unique within one mailbox.** So every Gmail record is keyed by
  account as well as message id: `import_sources` (today unique on kind + message id) and
  `gmail_skipped`. A retry fetches the email with **the account it came from**. With one token, a
  retry of the second account's email would get a 404, be recorded as gone, and be given up for
  good.
- **The same email received by two parents is read once.**
  - Huddle recognises it by its `Message-ID` header, which is the same in every mailbox. The
    header is added to the headers-only fetch, checked before any body is fetched, and stored on
    both read and skipped records.
  - A missing or empty `Message-ID` never counts as a match.
  - The second copy is recorded as already read.
  - Senders such as ParentMail and Arbor probably send each parent their own copy with its own
    `Message-ID`. Those will reach Claude twice, and the inbox's existing duplicate check on
    candidates is the backstop.
- **School email is only for accounts owned by a parent (the `is_parent` flag) or Family.**
  Admin doesn't offer it for a child's account.
- *Later:* assistant A1's Gmail "Huddle" label (assistant spec, A1) applies to every account with
  School email.

### 12.6 Revoked sign-ins, offline accounts and removal
- **One account's problem never affects the others.**
- **`invalid_grant`** (the sign-in was revoked or expired) deletes **only that account's token**,
  not its row. Its links, calendar choices and checkpoint stay, and the row shows **Reconnect
  needed**. Today the single connection is deleted outright; keeping the row means reconnecting
  restores everything.
  - While it waits: its calendars show from the cache, its people's tasks keep working locally and
    queue for later, and its school email isn't read.
  - The same 401 or permission-403 for 10 cycles in a row marks just that account as needing
    attention, as built for the single connection.
- **Offline** (Google unreachable) is never treated as disconnected, per account, as today.
- Google also revokes refresh tokens that carry Gmail scopes when that account's **password is
  changed**. So any account whose grant includes Gmail (even with School email unticked, since the
  grant persists) shows Reconnect needed after a password change.
- **Removing an account** (12.2):
  - its calendars leave the selection, and its cached events are deleted;
  - lists in it stop syncing, and **local tasks and shopping items are kept** (now "on this display
    only"). Nothing is deleted locally or on Google;
  - the list links and the items' Google ids are kept **dormant** on the account's row, which is
    kept and marked Removed. Local changes keep queueing (12.4). Adding the same account (by
    `sub`) again revives the row and restores the links; the waiting changes are pushed, and sync
    carries on with no duplicates. Only a link to a different list goes through `relink_*`;
  - the Family calendar or school events calendar is cleared if it was in that account, and Admin
    shows a warning until another is picked;
  - its school email checkpoint and status are deleted. Approved and pending School inbox items are
    kept.

### 12.7 Storage, migration and rollback
- A new **`google_accounts`** table: the address, the owner (a family member, or none for Family),
  the ticked jobs, the encrypted token (Fernet, as today) with its granted scopes, its sync and
  check state, and when it was added. The OpenID `sub` is unique.
- Settings that point at a calendar or list gain the account's id: the selected calendars, the
  calendar person links, the Family calendar, the school events calendar, and the shopping list.
  `profiles` gains the account of its task list. The school email checkpoint and status become
  per account. `calendar_cache` rows gain the account id (12.3), and so do `import_sources` and
  `gmail_skipped` for Gmail (12.5).
- **Settings change additively only:** each existing entry gains an `account_id` key, and nothing
  is reshaped, so the previous release can still read them.
  - The exception is the **calendar person links**, a dict keyed by calendar id that can't hold an
    `account_id` (and two accounts' `primary` would collide). They move to a **new setting** keyed
    by account and calendar id. The old setting is left untouched for rollback.
- **New columns are nullable**, and account 1's existing rows keep their current key values. The
  previous release then still reads them. Its cache writes would fail against the new cache key,
  but that error is already caught, so the wall renders without a cache; its Gmail lookups miss
  records written by the new code.
- **A numbered migration** turns the existing connection into account 1. It gets every job whose
  scope is granted, and its owner is **Family** (Admin can change it). It copies the token and
  adds account 1 to every existing setting, so the wall looks exactly the same afterwards.
  - If the token can't be decrypted or records no scopes, the migration falls back to the legacy
    scopes (calendar and tasks) and the jobs configured today, never to no jobs. The wall must not
    lose its calendars.
- **Rollback:** the migration **copies** the old `auth_tokens` `google` row and leaves it in
  place, so the previous release still finds a working connection. A later migration, in a later
  release, deletes it. The `google_photos` row is untouched.
  - Rollback is clean only **until a second account is linked to something**. After that, the old
    code would use account 1's token for another account's list and get 404s, and those pushes
    are dropped as permanent failures.
- Logs name accounts by their row id, never by address (as with the school email rules).

### 12.8 Out of scope, and what doesn't change
- **Photos keep their own sign-in** (10.2). Now that the main client is External, Photos could
  become a fifth job on it later. Not now.
- No Google Workspace domain-wide delegation, and no service accounts.
- Reconnecting Google is still done from `localhost` on the G10 or an SSH tunnel until HTTPS
  exists (8.3).
- An account in another organisation's Google Workspace may be blocked by that admin's policy on
  unverified apps. Admin shows Google's error, and calendar sharing into a connected account is
  the workaround.

### 12.9 Setup steps (once, before the first extra account)
1. Google Cloud console → **APIs & Services → OAuth consent screen**: **Publish app**, so the
   status is **In production**. Existing test users carry on; the current connection then needs
   one **Reconnect** to get a non-expiring token.
2. Make sure the **Calendar, Tasks and Gmail APIs** are enabled in that project (all accounts use
   them through the one client).
3. Admin → Google & Sync → **Google accounts** → **Add account** for each extra account, with
   its owner and jobs.
4. `docs/school-import-setup.md` step 1 and the README's school import setup ("make the app
   Internal") are replaced by step 1 above. Stage 1's PR updates them.

### 12.10 Build order, effort and tests
Effort **L**, risk **high** (sync integrity, and every Google feature is touched). Built in four
stages, each its own PR, merged in order:
1. **Accounts and calendars:** the table and migration, the Accounts panel (add, edit, reconnect,
   remove), per-account tokens and state, the sync dot, and calendars from every account.
2. **Tasks and shopping** in any account, with per-account sync. (Built.)
3. **Writing events:** the Family and school events calendars from any account.
4. **School email** across accounts, with the shared caps and `Message-ID` de-duplication.

Tests:
- respx mocks for two or three accounts throughout.
- One account offline while the others load live; `invalid_grant` on one account only.
- A shared calendar shown once; a reconnect as the wrong account refused.
- A task moved between people whose lists are in different accounts; removing an account keeps
  every local task and shopping item.
- The same school email in two mailboxes read once, with the caps counted across accounts.
- Scopes requested match the ticked jobs, and a ticked job without its granted scope shows "Needs a
  permission".
- The migration: an existing single-account database comes out looking identical on the wall, and
  the old row is still there for a rollback.

---

## 13. The wall's look: sky, "week first" layout (decided 22 Dec 2026, built)

The dashboard fits one 1280 x 800 screen, on a sky that follows the weather. It replaces the first
layout (the month grid across the top, everything else below the fold).

- **The sky and the top bar.** The sky behind the dashboard shows the current weather (clear, partly
  cloudy, cloudy, fog, rain, snow, thunder), warmer light for 45 minutes after sunrise and before
  sunset, and a night sky whenever the wall is in its night colours (11.4). On it: a large clock and
  the date, the weather now with today's high and low, the Admin button and **Month**. No lightning
  flashes. Text on the sky has a contrast of at least 4.5:1 in every scene, and rain and snow fall
  only in the middle, away from the words. Cards are opaque.
- **Moving sky** (Admin -> Display -> Appearance, on by default) turns the motion off and keeps the
  picture. It's also still while the idle screen shows, and for reduced-motion devices.
- **Today**: the day's events with whose each is, its time, and "in 40 min", "until 18:30" or
  "finished". On a full day the finished ones fold into a count.
- **Week ahead**: a column for each of the next six days: the forecast (as many days as the weather
  service gave), up to two events, then "+N more". School holidays and closures show here too.
- **The full calendar** opens over the wall from Month, or on a day from Today or Week ahead, with
  every view, the person filter and "+ Add". It closes by itself after 3 minutes untouched.
  If the Calendar widget is on the wall, a tapped day opens in that widget instead.
- **Layout**: Today and Week ahead on top; Today's Tasks, Homework, Meal Plan and Shopping List under
  them. Practice words is below the first screen. The rows stretch or shrink to fill the screen when
  the layout has a clean break to end it at; dragging and resizing work as before. Updating moves
  every widget to this layout once. The Calendar and Weather widgets are then switched off, and Admin
  -> Display -> Widgets brings them back.
- The "Next up" strip (11.8) leaves the events to Today while Today is on the wall, and keeps the
  countdowns.
- Both new widgets read saved copies only, so they work offline and cost no requests.

## Sources
Checked in the external-sources review, 28 Sep 2026.
- Google Photos Picker: <https://developers.google.com/photos/picker/guides/sessions>;
  <https://developers.google.com/photos/picker/guides/media-items>;
  <https://developers.google.com/photos/support/updates>
- Fully Kiosk: <https://www.fully-kiosk.com/en/#websiteintegration>;
  <https://license.fully-kiosk.com/license/single>
- Google Calendar events and reminders:
  <https://developers.google.com/workspace/calendar/api/v3/reference/events>
- Google Tasks: <https://developers.google.com/workspace/tasks/reference/rest/v1/tasks>
- Workspace API controls: <https://support.google.com/a/answer/7281227>
- Home Assistant: <https://developers.home-assistant.io/docs/api/rest/>;
  <https://www.home-assistant.io/integrations/rest/>; Hive:
  <https://www.home-assistant.io/integrations/hive/>
- WCAG target size: <https://www.w3.org/WAI/WCAG22/Understanding/target-size-minimum.html>
- Anthropic pricing: <https://platform.claude.com/docs/en/about-claude/pricing>; data retention:
  <https://platform.claude.com/docs/en/manage-claude/api-and-data-retention>
- Term dates: <https://www.gresham.croydon.sch.uk/parent-info/term-dates/>;
  <https://www.gov.uk/bank-holidays.json>

Added in the review of 30 Sep 2026 (section 11). Google's and Fully's own pages were blocked from
the environment that review ran in, so those facts were confirmed through search summaries and the
secondary pages listed.
- Anthropic data retention (read in full):
  <https://platform.claude.com/docs/en/manage-claude/api-and-data-retention>
- Google Tasks `due` is date-only: <https://issuetracker.google.com/issues/129591245>;
  <https://wadih.systemesmw.com/2026/07/07/google-tasks-api-creating-tasks-works-due-times-do-not/>
- Google Photos Library API changes:
  <https://developers.googleblog.com/en/google-photos-picker-api-launch-and-library-api-updates/>;
  Picker `baseUrl` expiry: <https://github.com/NicoPietrusco/HicPicNunc/issues/23>
- Google Classroom third-party access: <https://support.google.com/edu/classroom/answer/6250906>
- Fully Kiosk PLUS price and REST API: <https://license.fully-kiosk.com/license/single>;
  <https://kleypot.com/fully-kiosk-rest-api-integration-in-home-assistant/>
- Lenovo Idea Tab pen: <https://mynexttablet.com/lenovo-idea-tab-review/>
- Open-Meteo daily sunrise and sunset: <https://open-meteo.com/en/docs>
