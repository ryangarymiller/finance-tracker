// Runs synchronously from <head> (the CSP allows same-origin scripts, not inline ones) so the
// saved colour scheme is applied before first paint. Keep in sync with src/theme.ts.
(function () {
  var mode = "system", accent = "default";
  try { mode = localStorage.getItem("fintrack.theme.mode") || mode; accent = localStorage.getItem("fintrack.theme.accent") || accent; } catch (e) {}
  var dark = mode === "dark" || (mode !== "light" && window.matchMedia && matchMedia("(prefers-color-scheme: dark)").matches);
  var el = document.documentElement;
  el.setAttribute("data-mode", dark ? "dark" : "light");
  if (accent !== "default") el.setAttribute("data-accent", accent);
  var m = document.querySelector('meta[name="theme-color"]');
  if (m) m.setAttribute("content", dark ? "#15181c" : "#f6f7f9");
})();
