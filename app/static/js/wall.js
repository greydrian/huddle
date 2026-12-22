/* Tells the server this screen is here and what went wrong on it
 * (server side: app/services/wall.py, shown in Admin → System).
 *
 * Loaded before every other script, so an error while they start is caught.
 * fresh.js sends window.huddleScreen.headers() with each /api/rev poll: that
 * poll is the check-in. Script errors, unhandled rejections and scripts or
 * stylesheets that didn't load go to /api/wall/error, at most MAX_REPORTS per
 * hour and each one once an hour, so a fault in a timer can't flood the server.
 */
(function () {
  'use strict';

  var KEY = 'huddle-screen';
  var MAX_REPORTS = 10;
  var WINDOW_MS = 3600000;

  // Not crypto.randomUUID: it needs HTTPS, and the wall is on plain HTTP.
  function newId() {
    var id = '';
    while (id.length < 16) id += Math.random().toString(36).slice(2);
    return id.slice(0, 16);
  }
  var id = null;
  try { id = localStorage.getItem(KEY); } catch (err) { /* storage blocked */ }
  if (!/^[a-z0-9]{8,32}$/.test(id || '')) {
    id = newId();
    try { localStorage.setItem(KEY, id); } catch (err) { /* a new id each load, then */ }
  }

  window.huddleScreen = {
    headers: function () {
      var headers = { 'X-Huddle-Screen': id };
      // Fully Kiosk's JavaScript interface (README, Kiosk browser setup).
      if (typeof window.fully !== 'undefined') headers['X-Huddle-Fully'] = '1';
      return headers;
    },
  };

  var sent = {};
  var windowStart = Date.now();
  function report(message, source, line) {
    message = String(message || 'Unknown error').slice(0, 1000);
    source = String(source || '').slice(0, 1000);
    line = line > 0 ? Math.floor(line) : 0;
    var key = message + '|' + source + '|' + line;
    if (Date.now() - windowStart >= WINDOW_MS) {
      sent = {};
      windowStart = Date.now();
    }
    if (sent[key] || Object.keys(sent).length >= MAX_REPORTS) return;
    sent[key] = true;
    fetch('/api/wall/error', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ screen: id, message: message, source: source, line: line }),
      keepalive: true,
    }).catch(function () { delete sent[key]; });  // offline: may be sent if it happens again
  }

  // Capture phase: a script or stylesheet that fails to load doesn't bubble.
  window.addEventListener('error', function (evt) {
    var el = evt.target;
    if (el && el !== window && el.tagName) {
      if (el.tagName === 'SCRIPT' || el.tagName === 'LINK') report("Didn't load", el.src || el.href, 0);
      return;
    }
    // Chrome's harmless notice that a layout observer will finish next frame.
    if (/^ResizeObserver loop/.test(evt.message || '')) return;
    report(evt.message, evt.filename, evt.lineno);
  }, true);
  window.addEventListener('unhandledrejection', function (evt) {
    var reason = evt.reason;
    report('Unhandled rejection: ' + ((reason && reason.message) || String(reason)), '', 0);
  });
})();
