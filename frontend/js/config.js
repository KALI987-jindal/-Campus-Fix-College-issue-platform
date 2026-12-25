(function () {
  if (typeof window === "undefined" || window.CAMPUSFIX_API_BASE_URL) return;
  var host = (window.location && window.location.hostname ? window.location.hostname : "").toLowerCase();
  var isLocal = host === "127.0.0.1" || host === "localhost" || host === "::1" || host === "[::1]";
  if (!isLocal) {
    window.CAMPUSFIX_API_BASE_URL = "https://campusfix-backend-11kn.onrender.com";
  }
})();
