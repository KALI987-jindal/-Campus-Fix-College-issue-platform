(function () {
  if (typeof window === "undefined") return;
  var host = (window.location && window.location.hostname ? window.location.hostname : "").toLowerCase();
  if (host === "campusfix-kali.netlify.app") {
    if (!window.CAMPUSFIX_API_BASE_URL) {
      window.CAMPUSFIX_API_BASE_URL = "https://campusfix-backend-11kn.onrender.com";
    }
    if (!window.CAMPUSFIX_DEMO_API_BASE_URL) {
      // Routed through Netlify same-origin proxy (frontend/_redirects) so demo cookies stay first-party SameSite=Lax.
      window.CAMPUSFIX_DEMO_API_BASE_URL = "https://campusfix-kali.netlify.app/demo-api";
    }
  }
})();
