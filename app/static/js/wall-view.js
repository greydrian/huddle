/* The wall's clock, sky, row height and calendar overlay (spec 13).
 *
 * Clock and sky: the server renders #wall-weather (templates/_wall_weather.html)
 * and it re-fetches itself every two minutes. Its data-* say which sky to
 * show, copied onto <html> for wall.css, and the family's time in seconds.
 * In between, only elapsed time is measured here (as fresh.js does for the
 * date), so the tablet's own clock and timezone never show. Nothing here runs
 * per animation frame: the sky moves by CSS transforms alone.
 *
 * Rows: huddleFitRows() sizes Gridstack's rows so that the layout's first
 * screen fills the space under the top bar exactly, when there's a row where
 * no widget is cut in half. Otherwise rows keep their old height and the
 * dashboard scrolls. It only changes how tall a row is drawn, never the saved
 * layout.
 *
 * Overlay: one marked data-autoclose (the calendar) closes after that many
 * seconds without a touch, so the wall goes back to the dashboard by itself.
 */
(function () {
  'use strict';

  var root = document.documentElement;
  var DAY = 86400;

  // --- Clock and sky ---

  var clockEl = document.getElementById('wall-clock');
  var base = null;  // {seconds: the family's time of day, at: Date.now() when it was told}

  function readServer() {
    var el = document.getElementById('wall-weather');
    if (!el) return;
    base = { seconds: Number(el.dataset.seconds) || 0, at: Date.now() };
    root.dataset.sky = el.dataset.scene;
    root.dataset.skyLight = el.dataset.light;
    root.dataset.skyMotion = el.dataset.motion;
    root.style.setProperty('--sun', el.dataset.sun);
    tick();
  }

  function tick() {
    if (!clockEl || !base) return;
    var s = Math.floor(base.seconds + (Date.now() - base.at) / 1000) % DAY;
    if (s < 0) s += DAY;
    var text = String(Math.floor(s / 3600)).padStart(2, '0') + ':' + String(Math.floor(s / 60) % 60).padStart(2, '0');
    if (clockEl.textContent !== text) clockEl.textContent = text;
  }

  document.body.addEventListener('htmx:afterSettle', function (evt) {
    if (evt.target && evt.target.id === 'wall-weather') readServer();
  });
  setInterval(tick, 1000);
  readServer();

  // --- Row height ---

  var ROW = 90;       // the height without a fit, as in GridStack.init()
  var MIN_ROW = 62;
  var MAX_ROW = 120;
  var MIN_ROWS = 5;
  var MAX_ROWS = 8;
  var BOTTOM = 16;    // space left under the last row

  // The most rows (MIN_ROWS..MAX_ROWS) that fit in `height` and end where no
  // widget is cut in half, as a row height; ROW when there's no such place.
  function rowHeight(nodes, height) {
    for (var rows = MAX_ROWS; rows >= MIN_ROWS; rows--) {
      var ends = nodes.some(function (n) { return n.y + n.h === rows; });
      var cuts = nodes.some(function (n) { return n.y < rows && n.y + n.h > rows; });
      var cell = Math.floor(height / rows);
      if (ends && !cuts && cell >= MIN_ROW) return Math.min(cell, MAX_ROW);
    }
    return ROW;
  }

  window.huddleFitRows = function (grid) {
    var scroller = document.getElementById('dashboard-scroll');
    var current = ROW;
    function fit() {
      // offsetHeight, not the content box: the on-screen keyboard makes room
      // with padding, and the rows mustn't jump while someone types.
      var cell = rowHeight(grid.engine.nodes, scroller.offsetHeight - BOTTOM);
      if (cell === current) return;
      current = cell;
      grid.cellHeight(cell);
    }
    fit();
    grid.on('change', fit);
    if (window.ResizeObserver) new ResizeObserver(fit).observe(scroller);
  };
  window.huddleFitRows.rowHeight = rowHeight;  // for the browser tests

  // --- The calendar over the wall ---

  // With the calendar widget on the grid, a tap on a day opens the day there
  // instead: a second copy on top would have the same ids, and its buttons
  // would work the hidden one.
  document.body.addEventListener('htmx:configRequest', function (evt) {
    if (evt.detail.path.indexOf('/widgets/calendar/overlay') !== 0) return;
    var onGrid = document.querySelector('#dashboard-grid #widget-calendar');
    if (!onGrid) return;
    evt.preventDefault();
    var day = evt.detail.path.split('?date=')[1];
    var item = onGrid.closest('.grid-stack-item');
    htmx.ajax('GET', day ? '/widgets/calendar/day/' + day : '/widgets/calendar', { target: '#widget-calendar', swap: 'outerHTML' });
    item.scrollIntoView({ block: 'nearest' });
  });

  // While it's open the page behind can't be reached (inert), focus starts on
  // Close and goes back to what opened it, and Escape closes it.
  var overlayRoot = document.getElementById('wall-overlay');
  var opener = null;
  function overlayChanged() {
    var overlay = overlayRoot.querySelector('.cal-overlay');
    if (overlay && !opener) opener = document.activeElement || document.body;
    document.querySelectorAll('.topbar, #banner-bar, #next-up, #dashboard-scroll').forEach(function (el) {
      el.inert = !!overlay;
    });
    if (overlay && !overlay.contains(document.activeElement)) {
      overlay.querySelector('.cal-overlay-close').focus();
    } else if (!overlay && opener) {
      if (opener.isConnected) opener.focus({ preventScroll: true });
      opener = null;
    }
  }
  new MutationObserver(overlayChanged).observe(overlayRoot, { childList: true });
  // The banners and the strip replace themselves whole, so a new one isn't inert.
  document.body.addEventListener('htmx:afterSettle', function () {
    if (overlayRoot.querySelector('.cal-overlay')) overlayChanged();
  });
  document.addEventListener('keydown', function (evt) {
    if (evt.key !== 'Escape') return;
    var overlay = overlayRoot.querySelector('.cal-overlay');
    if (overlay) overlay.remove();
  });

  // --- Closing it by itself ---

  var lastTouch = Date.now();
  ['pointerdown', 'keydown', 'input'].forEach(function (name) {
    document.addEventListener(name, function () { lastTouch = Date.now(); }, true);
  });
  setInterval(function () {
    var overlay = document.querySelector('#wall-overlay [data-autoclose]');
    if (!overlay) return;
    if (Date.now() - lastTouch >= Number(overlay.dataset.autoclose) * 1000) overlay.remove();
  }, 5000);
})();
