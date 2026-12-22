"""Shared by the browser tests: reading the saved layout, waking the page, and
measuring touch targets (what is measured, and why: test_touch_targets.py)."""

# Justified exceptions, each a CSS selector. Keep this short.
ALLOWLIST = (
    # Links inside a sentence (WCAG 2.5.8's "inline" exception): Admin only,
    # each also reachable as a full-size tab.
    ".inline-link",
    # The colour picker for a new family member (Admin): a native swatch;
    # its row's inputs and buttons are full size.
    "input[type=color]",
)

MEASURE = """
([selectors, allow]) => {
  const out = [];
  for (const el of document.querySelectorAll(selectors)) {
    if (allow.some((s) => el.matches(s))) continue;
    // A checkbox/radio is tapped through its label.
    if ((el.type === 'checkbox' || el.type === 'radio') && el.closest('label')) continue;
    const style = getComputedStyle(el);
    if (style.visibility === 'hidden' || style.display === 'none') continue;
    const r = el.getBoundingClientRect();
    if (r.width === 0 && r.height === 0) continue;  // inside a closed <details>, etc.
    let w = r.width, h = r.height;
    let note = '';
    const label = (el.getAttribute('aria-label') || el.textContent || el.value || el.name || '').trim().slice(0, 40);
    if (style.getPropertyValue('--hit-x').trim()) {
      // The hit area is the ::after's own box. It's positioned from the
      // padding box, i.e. offset by the border (clientLeft/clientTop).
      const a = getComputedStyle(el, '::after');
      if (a.content !== 'none' && a.position === 'absolute') {
        el.scrollIntoView({ block: 'center', inline: 'center' });
        const b = el.getBoundingClientRect();
        const aw = parseFloat(a.width), ah = parseFloat(a.height);
        const left = b.left + el.clientLeft + parseFloat(a.left);
        const top = b.top + el.clientTop + parseFloat(a.top);
        w = Math.max(w, aw);
        h = Math.max(h, ah);
        // And a tap 1px inside each corner of that box really lands on it.
        const corners = [[left + 1, top + 1], [left + aw - 1, top + 1],
                         [left + 1, top + ah - 1], [left + aw - 1, top + ah - 1]];
        for (const [x, y] of corners) {
          const hit = document.elementFromPoint(x, y);
          if (!hit || !el.contains(hit)) { note = ` (a tap at ${Math.round(x)},${Math.round(y)} misses it)`; break; }
        }
      }
    }
    if (w < 48 || h < 48 || note) {
      out.push(`${el.tagName.toLowerCase()}.${[...el.classList].join('.')} "${label}" ${Math.round(w)}x${Math.round(h)}${note}`);
    }
  }
  return out;
}
"""

SELECTORS = ", ".join(
    [
        "a[href]",
        "button",
        "select",
        "textarea",
        "summary",
        # hx-* on a form is submitted by its button; a polling hx-get (every Ns) isn't tapped.
        "[hx-get]:not(form):not([hx-trigger^=every])",
        "[hx-post]:not(form)",
        "input:not([type=hidden])",
        "label:has(input[type=checkbox])",
        "label:has(input[type=radio])",
        ".osk .hg-button",
    ]
)


def layout_by_widget(server):
    """{widget id: (x, y, w, h)}"""
    return {
        row[0]: row[1:] for row in server.query("SELECT widget_id, grid_x, grid_y, grid_w, grid_h FROM layout_state")
    }


def layout_rows(server):
    return server.query("SELECT widget_id, grid_x, grid_y, grid_w, grid_h FROM layout_state ORDER BY widget_id")


async def wake(page):
    """What the tablet does on waking: fresh.js polls /api/rev at once."""
    await page.evaluate("document.dispatchEvent(new Event('visibilitychange'))")


async def too_small(page):
    return await page.evaluate(MEASURE, [SELECTORS, list(ALLOWLIST)])


def seed_content(server):
    """Homework and a word list, so their widgets and Admin rows show buttons."""
    server.query("INSERT INTO homework (profile_id, subject, title, due_date) VALUES (3, 'Maths', 'Fractions', NULL)")
    server.query("INSERT INTO practice_word_lists (profile_id, title, words) VALUES (3, 'Week 4', 'because\nwhich')")
    # Two readers, so the Read tonight chips (and their hit areas) are measured too.
    server.query("UPDATE profiles SET school_year = 'Year 4' WHERE name IN ('Riley', 'Jamie')")
