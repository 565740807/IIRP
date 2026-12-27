// Before the first paint. Its own file because the page allows no inline script. Files under
// assets/ are cached for a year: a change needs a new name (start-3.js) in index.html.

// The dark class for the choice cached by src/lib/theme.ts, so a dark page does not start with a
// white flash.
(function () {
  try {
    var saved = localStorage.getItem("iirp.theme");
    if (saved === "dark" || (saved === "system" && matchMedia("(prefers-color-scheme: dark)").matches))
      document.documentElement.classList.add("dark");
  } catch (_) { /* Storage can be blocked; light applies. */ }
})();

// The font cached by src/lib/font.ts, so its spacing holds from the first text on.
(function () {
  try {
    var font = localStorage.getItem("iirp.font");
    if (/^(plex|hanken|serif)$/.test(font)) document.documentElement.dataset.font = font;
  } catch (_) { /* Storage can be blocked; the device's font applies. */ }
})();

// The connection can drop for a moment as the page opens (a device waking up, a VPN coming back).
// A browser asks for a style sheet or a script once: without the styles the page stays bare,
// without its entry script it stays empty. The styles are asked for again in place; the entry
// script needs the page opened again, a few times at most.
(function () {
  var PAUSES = [300, 1000, 3000, 10000];
  var RELOADS = "iirp.entry-reload", FORGET = 60000;

  function sheetAgain(link, tried) {
    if (tried >= PAUSES.length) return;
    setTimeout(function () {
      var next = link.cloneNode();
      next.onerror = function () { sheetAgain(next, tried + 1); };
      link.replaceWith(next);
    }, PAUSES[tried]);
  }

  function pageAgain() {
    try {
      var saved = JSON.parse(sessionStorage.getItem(RELOADS) || "{}");
      var tried = Date.now() - saved.at < FORGET ? saved.tried : 0;
      if (tried >= PAUSES.length) return;
      // Kept before the reload: without the count it could go on for ever.
      sessionStorage.setItem(RELOADS, JSON.stringify({ tried: tried + 1, at: Date.now() }));
      setTimeout(function () { location.reload(); }, PAUSES[tried]);
    } catch (_) { /* Storage can be blocked: the reader reloads the page. */ }
  }

  // Only what index.html itself asks for: the page's later chunks are lib/staleBundle.ts's.
  addEventListener("error", function (event) {
    var from = event.target;
    if (from === window || !from || !from.closest || !from.closest("head") || from.dataset.again) return;
    if (from.tagName === "LINK" && from.rel === "stylesheet") {
      from.dataset.again = "";
      sheetAgain(from, 0);
    } else if (from.tagName === "SCRIPT" && from.type === "module") pageAgain();
  }, true);
})();
