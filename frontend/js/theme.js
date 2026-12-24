/**
 * CampusFix Theme & Navigation Shell Controller
 * Runs synchronously in <head> before stylesheets to prevent wrong-theme flash (FOUC).
 * Strictly CSP-safe: zero inline scripts, zero inline style attributes, zero eval.
 */
(function () {
  var THEME_STORAGE_KEY = "campus_fix_theme";
  var SIDEBAR_STORAGE_KEY = "campus_fix_sidebar";
  var VALID_THEMES = { light: true, dark: true };
  var shellBound = false;

  function normalizeTheme(value) {
    if (typeof value !== "string") return "light";
    var cleaned = value.trim().toLowerCase();
    return VALID_THEMES[cleaned] ? cleaned : "light";
  }

  function safeReadStorage(key) {
    try {
      if (typeof localStorage === "undefined" || !localStorage) return null;
      return localStorage.getItem(key);
    } catch (_) {
      return null;
    }
  }

  function safeWriteStorage(key, value) {
    try {
      if (typeof localStorage === "undefined" || !localStorage) return;
      localStorage.setItem(key, String(value));
    } catch (_) {
      // Ignore storage quota or privacy-mode errors gracefully
    }
  }

  function getStoredTheme() {
    var raw = safeReadStorage(THEME_STORAGE_KEY);
    return normalizeTheme(raw);
  }

  function getActiveTheme() {
    if (typeof document !== "undefined" && document.documentElement) {
      var attr = document.documentElement.getAttribute("data-theme");
      if (attr && VALID_THEMES[attr]) return attr;
    }
    return getStoredTheme();
  }

  function syncThemeButtons(theme) {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") {
      return;
    }
    var isDark = theme === "dark";
    var buttons = document.querySelectorAll("[data-theme-toggle]");
    buttons.forEach(function (btn) {
      btn.setAttribute("aria-pressed", isDark ? "true" : "false");
      btn.setAttribute("aria-label", isDark ? "Switch to light mode" : "Switch to dark mode");
      btn.setAttribute("title", isDark ? "Switch to light mode" : "Switch to dark mode");
      var icon = typeof btn.querySelector === "function" ? btn.querySelector(".theme-toggle-icon") : null;
      if (icon) {
        icon.textContent = isDark ? "light_mode" : "dark_mode";
      }
      var label = typeof btn.querySelector === "function" ? btn.querySelector("[data-theme-label]") : null;
      if (label) {
        label.textContent = isDark ? "Light" : "Dark";
      }
    });
  }

  function applyTheme(theme, persist) {
    var normalized = normalizeTheme(theme);
    if (typeof document !== "undefined" && document.documentElement) {
      document.documentElement.setAttribute("data-theme", normalized);
      var meta = typeof document.querySelector === "function"
        ? document.querySelector('meta[name="theme-color"]')
        : null;
      if (meta && typeof meta.setAttribute === "function") {
        meta.setAttribute("content", normalized === "dark" ? "#090f1d" : "#f4f6fb");
      }
    }
    if (persist !== false) {
      safeWriteStorage(THEME_STORAGE_KEY, normalized);
    }
    syncThemeButtons(normalized);
    return normalized;
  }

  function toggleTheme() {
    var next = getActiveTheme() === "dark" ? "light" : "dark";
    return applyTheme(next, true);
  }

  function isMobileViewport() {
    return typeof window !== "undefined" && typeof window.innerWidth === "number" && window.innerWidth <= 1024;
  }

  function closeMobileSidebar() {
    if (typeof document === "undefined" || !document.body || !document.body.classList) return;
    document.body.classList.remove("sidebar-open");
    var toggles = document.querySelectorAll("[data-sidebar-toggle]");
    toggles.forEach(function (btn) {
      btn.setAttribute("aria-expanded", "false");
    });
  }

  function closeAllPopovers(exceptPanel) {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return;
    var panels = document.querySelectorAll(".notif-popover.open, .profile-menu-panel.open");
    panels.forEach(function (panel) {
      if (panel !== exceptPanel) {
        panel.classList.remove("open");
      }
    });
    var triggers = document.querySelectorAll("[data-notif-toggle], [data-profile-toggle]");
    triggers.forEach(function (btn) {
      var targetId = btn.getAttribute("aria-controls");
      var targetEl = targetId && document.getElementById ? document.getElementById(targetId) : null;
      if (!targetEl || targetEl !== exceptPanel || !targetEl.classList.contains("open")) {
        btn.setAttribute("aria-expanded", "false");
      }
    });
  }

  function syncSidebarPreference() {
    if (typeof document === "undefined" || !document.body || !document.body.classList) return;
    var saved = safeReadStorage(SIDEBAR_STORAGE_KEY);
    if (!isMobileViewport() && saved === "collapsed") {
      document.body.classList.add("sidebar-collapsed");
    } else if (isMobileViewport()) {
      document.body.classList.remove("sidebar-collapsed");
    }
  }

  function handleSidebarToggle() {
    if (typeof document === "undefined" || !document.body || !document.body.classList) return;
    if (isMobileViewport()) {
      var opening = !document.body.classList.contains("sidebar-open");
      document.body.classList.toggle("sidebar-open", opening);
      var toggles = document.querySelectorAll("[data-sidebar-toggle]");
      toggles.forEach(function (btn) {
        btn.setAttribute("aria-expanded", opening ? "true" : "false");
      });
    } else {
      var collapsing = !document.body.classList.contains("sidebar-collapsed");
      document.body.classList.toggle("sidebar-collapsed", collapsing);
      safeWriteStorage(SIDEBAR_STORAGE_KEY, collapsing ? "collapsed" : "expanded");
    }
  }

  function syncProfileMenuIdentity() {
    if (typeof document === "undefined") return;
    var nameEl = document.getElementById("navUserName");
    var deptEl = document.getElementById("navUserDept");
    var roleEl = document.getElementById("navUserRole");
    var menuName = document.getElementById("profileMenuName");
    var menuRole = document.getElementById("profileMenuRole");
    var menuDept = document.getElementById("profileMenuDept");
    var sidebarName = document.getElementById("sidebarUserName");
    var sidebarRole = document.getElementById("sidebarUserRole");
    if (menuName && nameEl) menuName.textContent = nameEl.textContent;
    if (menuRole && roleEl) menuRole.textContent = roleEl.textContent;
    if (menuDept && deptEl) menuDept.textContent = deptEl.textContent;
    if (sidebarName && nameEl) sidebarName.textContent = nameEl.textContent;
    if (sidebarRole && roleEl) sidebarRole.textContent = roleEl.textContent;
  }

  function bindShellEvents() {
    if (typeof document === "undefined" || shellBound) return;
    shellBound = true;

    document.addEventListener("click", function (event) {
      var target = event && event.target;
      if (!target || typeof target.closest !== "function") return;

      var themeBtn = target.closest("[data-theme-toggle]");
      if (themeBtn) {
        toggleTheme();
        return;
      }

      var sidebarToggle = target.closest("[data-sidebar-toggle]");
      if (sidebarToggle) {
        handleSidebarToggle();
        return;
      }

      var sidebarClose = target.closest("[data-sidebar-close], .sidebar-backdrop");
      if (sidebarClose) {
        closeMobileSidebar();
        return;
      }

      var notifToggle = target.closest("[data-notif-toggle]");
      if (notifToggle) {
        var notifPanel = document.getElementById(notifToggle.getAttribute("aria-controls") || "notifPopover");
        if (notifPanel) {
          var willOpen = !notifPanel.classList.contains("open");
          closeAllPopovers(willOpen ? notifPanel : null);
          notifPanel.classList.toggle("open", willOpen);
          notifToggle.setAttribute("aria-expanded", willOpen ? "true" : "false");
        }
        return;
      }

      var profileToggle = target.closest("[data-profile-toggle]");
      if (profileToggle) {
        syncProfileMenuIdentity();
        var profilePanel = document.getElementById(profileToggle.getAttribute("aria-controls") || "profileMenuPanel");
        if (profilePanel) {
          var openProfile = !profilePanel.classList.contains("open");
          closeAllPopovers(openProfile ? profilePanel : null);
          profilePanel.classList.toggle("open", openProfile);
          profileToggle.setAttribute("aria-expanded", openProfile ? "true" : "false");
        }
        return;
      }

      if (isMobileViewport() && target.closest(".app-sidebar .stitch-nav-link")) {
        closeMobileSidebar();
      }

      if (!target.closest(".notif-wrapper") && !target.closest(".profile-menu-wrapper")) {
        closeAllPopovers(null);
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event && event.key === "Escape") {
        closeAllPopovers(null);
        closeMobileSidebar();
      }
    });

    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("resize", function () {
        if (!isMobileViewport()) {
          closeMobileSidebar();
        }
        syncSidebarPreference();
      });
    }
  }

  // Apply stored theme IMMEDIATELY before CSS renders (zero FOUC)
  applyTheme(getStoredTheme(), false);

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("DOMContentLoaded", function () {
      syncThemeButtons(getActiveTheme());
      syncSidebarPreference();
      bindShellEvents();
      syncProfileMenuIdentity();
      // Sync again briefly after async session header population
      setTimeout(syncProfileMenuIdentity, 250);
      setTimeout(syncProfileMenuIdentity, 1000);
    });
  }

  var api = {
    THEME_STORAGE_KEY: THEME_STORAGE_KEY,
    SIDEBAR_STORAGE_KEY: SIDEBAR_STORAGE_KEY,
    normalizeTheme: normalizeTheme,
    getStoredTheme: getStoredTheme,
    getActiveTheme: getActiveTheme,
    applyTheme: applyTheme,
    toggleTheme: toggleTheme,
    syncThemeButtons: syncThemeButtons,
    bindShellEvents: bindShellEvents,
    closeMobileSidebar: closeMobileSidebar,
    closeAllPopovers: closeAllPopovers,
  };

  if (typeof window !== "undefined") {
    window.CampusFixTheme = api;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})();
