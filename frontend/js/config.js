(function () {
  if (typeof window === "undefined" || window.CAMPUSFIX_API_BASE_URL) return;
  var host = (window.location && window.location.hostname ? window.location.hostname : "").toLowerCase();
  if (host === "campusfix-kali.netlify.app") {
    window.CAMPUSFIX_API_BASE_URL = "https://campusfix-backend-11kn.onrender.com";
  }
})();
