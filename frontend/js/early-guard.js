/**
 * CampusFix Synchronous Early Head Role Guard
 * Prevents protected dashboard content from flashing before unauthorized redirect.
 * Reads allowed roles from <meta name="campusfix-allowed-roles" content="ROLE1,ROLE2">.
 */
function runEarlyRoleGuard(doc = typeof document !== "undefined" ? document : null,
                            win = typeof window !== "undefined" ? window : null,
                            storage = typeof localStorage !== "undefined" ? localStorage : null) {
  if (!doc || !win || !storage) return false;

  try {
    storage.removeItem("campus_fix_token");
    const meta = typeof doc.querySelector === "function"
      ? doc.querySelector('meta[name="campusfix-allowed-roles"]')
      : null;
    const rawAllowed = meta && typeof meta.getAttribute === "function"
      ? (meta.getAttribute("content") || "")
      : "";
    const allowedRoles = rawAllowed
      .split(",")
      .map((r) => r.trim().toUpperCase())
      .filter(Boolean);

    const userStr = storage.getItem("campus_fix_user");
    const user = userStr ? JSON.parse(userStr) : null;
    if (!user || allowedRoles.length === 0) {
      win.location.replace("index.html");
      return false;
    }

    const role = String(user.role || "").toUpperCase();
    if (!allowedRoles.includes(role)) {
      if (role === "STUDENT") {
        win.location.replace("student-dashboard.html");
      } else if (role === "TEACHER" || role === "HOD") {
        win.location.replace("teacher-dashboard.html");
      } else if (role === "TECHNICIAN" || role === "SUPERVISOR") {
        win.location.replace("technician-workboard.html");
      } else if (role === "ADMIN") {
        win.location.replace("admin-dashboard.html");
      } else {
        win.location.replace("index.html");
      }
      return false;
    }

    return true;
  } catch (_) {
    win.location.replace("index.html");
    return false;
  }
}

if (typeof document !== "undefined" && typeof window !== "undefined" && typeof localStorage !== "undefined") {
  runEarlyRoleGuard(document, window, localStorage);
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = { runEarlyRoleGuard };
}
