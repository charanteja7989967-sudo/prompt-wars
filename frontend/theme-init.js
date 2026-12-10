// Apply the saved theme and frost level before first paint (no flash of the wrong theme).
(function () {
  try {
    var t = localStorage.getItem("rs-theme");
    if (t === "dark" || t === "light") document.documentElement.setAttribute("data-theme", t);
    var f = localStorage.getItem("rs-frost");
    if (f !== null && !isNaN(Number(f))) document.documentElement.style.setProperty("--frost", f);
  } catch (e) {
    // Storage blocked: keep the defaults.
  }
})();
