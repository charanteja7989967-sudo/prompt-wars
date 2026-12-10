// Where the ReliefSwarm FastAPI backend lives.
//   ""  -> same origin (FastAPI serves this page: local dev, Render).
//   URL -> the static frontend on Vercel talks straight to the Render backend (CORS enabled there).
// Override for testing with ?api=http://127.0.0.1:8080
(function () {
  var RENDER_BACKEND = "https://reliefswarm-s63g.onrender.com";
  var override = new URLSearchParams(window.location.search).get("api");
  var onVercel = /\.vercel\.app$/i.test(window.location.hostname);
  window.RELIEFSWARM_API_BASE = override || (onVercel ? RENDER_BACKEND : "");
})();
