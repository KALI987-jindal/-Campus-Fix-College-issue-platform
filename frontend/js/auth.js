/**
 * CampusFix Authentication & Role Routing Controller
 */
function escapeHtml(text) {
  if (text === null || text === undefined || text === "") return "";
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

function renderDepartmentOptions(depts) {
  if (!Array.isArray(depts)) return "";
  return depts
    .map((d) => {
      const numId = Number(d && d.id);
      if (!Number.isInteger(numId) || numId <= 0) return "";
      const safeId = escapeHtml(String(numId));
      return `<option value="${safeId}">${escapeHtml(d.name)} (${escapeHtml(d.code)})</option>`;
    })
    .join("");
}

function populateDepartmentDropdown(deptSelect, depts) {
  if (!deptSelect) return;
  deptSelect.innerHTML = renderDepartmentOptions(depts);
}

const PUBLIC_ROLE_LABELS = {
  STUDENT: "Student",
  TEACHER: "Teacher / Faculty",
  TECHNICIAN: "Ground Technician (Plumber/Carpenter/etc.)",
};

function renderRegistrationRoleOptions(allowedRoles) {
  const normalized = Array.isArray(allowedRoles)
    ? allowedRoles.map((r) => String(r || "").trim().toUpperCase())
    : [];
  // Always keep STUDENT as the fail-safe option; only reveal TEACHER/TECHNICIAN when backend policy permits
  const displayRoles = ["STUDENT"];
  if (normalized.includes("TEACHER")) displayRoles.push("TEACHER");
  if (normalized.includes("TECHNICIAN")) displayRoles.push("TECHNICIAN");

  return displayRoles
    .map((role) => `<option value="${escapeHtml(role)}">${escapeHtml(PUBLIC_ROLE_LABELS[role])}</option>`)
    .join("");
}

function populateRegistrationRoleDropdown(roleSelect, allowedRoles) {
  if (!roleSelect) return;
  roleSelect.innerHTML = renderRegistrationRoleOptions(allowedRoles);
}

function isDemoModeEnabled() {
  return typeof window !== "undefined" && window.__CAMPUSFIX_DEMO_MODE === true;
}

const LOGIN_ROLE_CONFIG = {
  student: {
    title: "Student",
    email: "student.engg@college.edu",
    placeholder: "e.g., student.engg@college.edu or ID2048",
  },
  teacher: {
    title: "Teacher / Faculty",
    email: "teacher.engg@college.edu",
    placeholder: "e.g., teacher.engg@college.edu or EMP992",
  },
  hod: {
    title: "Department HOD",
    email: "hod.engg@college.edu",
    placeholder: "e.g., hod.engg@college.edu or HOD001",
  },
  supervisor: {
    title: "Maintenance Supervisor",
    email: "supervisor.civil@college.edu",
    placeholder: "e.g., supervisor.civil@college.edu or SUP104",
  },
  technician: {
    title: "Ground Staff / Technician",
    email: "plumber.suresh@college.edu",
    placeholder: "e.g., plumber.suresh@college.edu or TECH08",
  },
  admin: {
    title: "Dean / Administrator",
    email: "dean.admin@college.edu",
    placeholder: "e.g., dean.admin@college.edu or ADM001",
  },
};

let currentSelectedRoleKey = "student";
let loginPageHandlersBound = false;

function selectRole(key) {
  currentSelectedRoleKey = key;
  const cfg = LOGIN_ROLE_CONFIG[key];
  if (!cfg || typeof document === "undefined") return;

  if (typeof document.querySelectorAll === "function") {
    const cards = document.querySelectorAll(".role-card");
    cards.forEach((card) => {
      const isMatch = card.getAttribute("data-role-key") === key;
      if (card.classList && typeof card.classList.toggle === "function") {
        card.classList.toggle("active", isMatch);
      }
      const radio = typeof card.querySelector === "function" ? card.querySelector(".role-radio") : null;
      if (radio) {
        if (isMatch) {
          radio.className = "role-radio checked";
          radio.innerHTML = '<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="20 6 9 17 4 12"/></svg>';
        } else {
          radio.className = "role-radio";
          radio.innerHTML = '<span class="radio-dot"></span>';
        }
      }
    });
  }

  const roleDisplay = document.getElementById("active-role-display");
  if (roleDisplay) {
    roleDisplay.textContent = "Role: " + cfg.title + " (Selected)";
  }

  const emailInput = document.getElementById("loginEmail");
  if (emailInput) {
    emailInput.placeholder = cfg.placeholder;
    if (isDemoModeEnabled()) {
      emailInput.value = cfg.email;
    }
  }

  const passInput = document.getElementById("loginPassword");
  if (passInput && isDemoModeEnabled()) {
    passInput.value = "";
  }

  const demoBtnText = document.getElementById("instantDemoText");
  if (demoBtnText) {
    demoBtnText.textContent = "1-Click Demo Login as " + cfg.title;
  }
}

function executeActiveRoleDemo() {
  if (!isDemoModeEnabled()) return;
  return quickDemoLogin(currentSelectedRoleKey);
}

function togglePasswordVisibility() {
  if (typeof document === "undefined") return;
  const passwordInput = document.getElementById("loginPassword");
  const toggleIcon = document.getElementById("passwordToggleIcon");
  if (!passwordInput || !toggleIcon) return;

  if (passwordInput.type === "password") {
    passwordInput.type = "text";
    if (toggleIcon.tagName && toggleIcon.tagName.toLowerCase() === "svg") {
      toggleIcon.innerHTML = '<path d="M17.94 17.94A10.1 10.1 0 0 1 12 19c-6.5 0-10-7-10-7a18.5 18.5 0 0 1 5.06-5.94"/><line x1="1" y1="1" x2="23" y2="23"/>';
    } else {
      toggleIcon.textContent = "visibility_off";
    }
  } else {
    passwordInput.type = "password";
    if (toggleIcon.tagName && toggleIcon.tagName.toLowerCase() === "svg") {
      toggleIcon.innerHTML = '<path d="M2 12s3.5-7 10-7 10 7 10 7-3.5 7-10 7-10-7-10-7z"/><circle cx="12" cy="12" r="3"/>';
    } else {
      toggleIcon.textContent = "visibility";
    }
  }
}

function openRegisterModal() {
  if (typeof document === "undefined") return;
  const modal = document.getElementById("registerModal");
  if (modal && modal.classList) modal.classList.add("open");
}

function closeRegisterModal() {
  if (typeof document === "undefined") return;
  const modal = document.getElementById("registerModal");
  if (modal && modal.classList) modal.classList.remove("open");
}

let demoEscapeListenerBound = false;

function handleDemoModalEscape(event) {
  if (event && event.key === "Escape") {
    closeDemoModal();
    closeRegisterModal();
  }
}

function openDemoModal() {
  if (typeof document === "undefined") return;
  const modal = document.getElementById("demoRoleModal");
  const errorBox = document.getElementById("demoModalError");
  const statusBox = document.getElementById("demoModalStatus");
  if (errorBox && errorBox.classList) errorBox.classList.add("u-hidden");
  if (statusBox && statusBox.classList) statusBox.classList.add("u-hidden");
  setDemoRoleButtonsBusy(false);
  if (modal && modal.classList) modal.classList.add("open");
  if (!demoEscapeListenerBound && typeof document.addEventListener === "function") {
    document.addEventListener("keydown", handleDemoModalEscape);
    demoEscapeListenerBound = true;
  }
}

function closeDemoModal() {
  if (typeof document === "undefined") return;
  const modal = document.getElementById("demoRoleModal");
  if (modal && modal.classList) modal.classList.remove("open");
  if (demoEscapeListenerBound && typeof document.removeEventListener === "function") {
    document.removeEventListener("keydown", handleDemoModalEscape);
    demoEscapeListenerBound = false;
  }
}

function setDemoRoleButtonsBusy(busy, activeRoleKey = "") {
  if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return;
  const buttons = document.querySelectorAll("[data-demo-role]");
  buttons.forEach((btn) => {
    btn.disabled = Boolean(busy);
    if (btn.classList && typeof btn.classList.toggle === "function") {
      btn.classList.toggle("is-loading", Boolean(busy && btn.getAttribute("data-demo-role") === activeRoleKey));
    }
  });
}

let demoLoginInFlight = false;

async function startPublicDemoRole(roleKey) {
  if (demoLoginInFlight) return;
  const normalizedKey = String(roleKey || "").trim().toLowerCase();
  if (!Object.prototype.hasOwnProperty.call(LOGIN_ROLE_CONFIG, normalizedKey)) {
    console.warn("Unsupported demo role requested.");
    return;
  }

  const errorBox = typeof document !== "undefined" ? document.getElementById("demoModalError") : null;
  const statusBox = typeof document !== "undefined" ? document.getElementById("demoModalStatus") : null;
  const statusText = typeof document !== "undefined" ? document.getElementById("demoModalStatusText") : null;
  const cfg = LOGIN_ROLE_CONFIG[normalizedKey];

  demoLoginInFlight = true;
  if (errorBox && errorBox.classList) {
    errorBox.classList.add("u-hidden");
    errorBox.textContent = "";
  }
  if (statusText) {
    statusText.textContent =
      "Starting " + cfg.title + " demo workspace… Free demo servers may take 30–60 seconds to wake up.";
  }
  if (statusBox && statusBox.classList) statusBox.classList.remove("u-hidden");
  setDemoRoleButtonsBusy(true, normalizedKey);

  try {
    const data = await ApiClient.demoLogin(normalizedKey);
    redirectToDashboard(data.role);
  } catch (err) {
    if (statusBox && statusBox.classList) statusBox.classList.add("u-hidden");
    if (errorBox && errorBox.classList) {
      errorBox.textContent =
        (err && err.message) || "Unable to start demo right now. Please try again in a moment.";
      errorBox.classList.remove("u-hidden");
    }
    setDemoRoleButtonsBusy(false);
  } finally {
    demoLoginInFlight = false;
  }
}

function bindLoginPageHandlers() {
  if (typeof document === "undefined" || loginPageHandlersBound) return;
  loginPageHandlersBound = true;

  document.addEventListener("click", (event) => {
    const target = event && event.target;
    if (!target || typeof target.closest !== "function") return;

    if (target.id === "demoRoleModal") {
      closeDemoModal();
      return;
    }

    const demoRoleBtn = target.closest("[data-demo-role]");
    if (demoRoleBtn) {
      const demoRoleKey = demoRoleBtn.getAttribute("data-demo-role");
      if (demoRoleKey) startPublicDemoRole(demoRoleKey);
      return;
    }

    const roleCard = target.closest(".role-card[data-role-key]");
    if (roleCard) {
      const roleKey = roleCard.getAttribute("data-role-key");
      if (roleKey) selectRole(roleKey);
      return;
    }

    const actionEl = target.closest("[data-auth-action]");
    if (!actionEl) return;
    const action = actionEl.getAttribute("data-auth-action");
    if (action === "open-register-modal") {
      openRegisterModal();
    } else if (action === "close-register-modal") {
      closeRegisterModal();
    } else if (action === "open-demo-modal") {
      openDemoModal();
    } else if (action === "close-demo-modal") {
      closeDemoModal();
    } else if (action === "toggle-password") {
      togglePasswordVisibility();
    } else if (action === "execute-demo") {
      executeActiveRoleDemo();
    }
  });
}

function applyDemoModeUI(enabled, options = {}) {
  const demoActive = enabled === true;
  const isPublicDemo = demoActive && Boolean(options && options.publicDemo === true);
  if (typeof window !== "undefined") {
    window.__CAMPUSFIX_DEMO_MODE = demoActive;
  }
  if (typeof document === "undefined") return;

  const demoBtn = document.getElementById("instantDemoBtn");
  const demoChip = document.getElementById("demoPassChip");
  const demoHint = document.getElementById("demoPassHint");
  const publicBanner = document.getElementById("publicDemoNotice");
  const startDemoBtn = document.getElementById("startDemoBtn");
  const hasSeparateDemo =
    typeof ApiClient !== "undefined"
    && typeof ApiClient.hasSeparateDemoBackend === "function"
    && ApiClient.hasSeparateDemoBackend();

  if (demoBtn) {
    demoBtn.style.display = demoActive ? "flex" : "none";
    demoBtn.disabled = !demoActive;
  }
  if (demoChip) {
    demoChip.style.display = demoActive ? "inline-flex" : "none";
  }
  if (demoHint) {
    demoHint.style.display = demoActive ? "inline" : "none";
  }
  if (publicBanner && publicBanner.classList) {
    publicBanner.classList.toggle("u-hidden", !isPublicDemo);
  }
  if (startDemoBtn && startDemoBtn.classList) {
    startDemoBtn.classList.toggle("u-hidden", demoActive || !hasSeparateDemo);
    startDemoBtn.disabled = demoActive || !hasSeparateDemo;
  }
  if (demoActive && document.getElementById("loginEmail")) {
    selectRole(currentSelectedRoleKey);
  }
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", async () => {
    bindLoginPageHandlers();
    // Default demo-only UI controls strictly to disabled/hidden until backend explicitly confirms demo mode
    applyDemoModeUI(false);

    // If user cache exists on login page, verify live HttpOnly cookie session before redirecting
    const user = ApiClient.getUser();
    const isLoginPage = window.location.pathname.endsWith("index.html") || window.location.pathname === "/";

    if (user && isLoginPage) {
      if (typeof ApiClient.verifySession === "function") {
        const active = await ApiClient.verifySession();
        const verifiedUser = active ? ApiClient.getUser() : null;
        if (verifiedUser) {
          redirectToDashboard(verifiedUser.role);
          return;
        }
      } else {
        redirectToDashboard(user.role);
        return;
      }
    }

    // Surface clear notice if redirected back from an expired/reset demo session
    const queryStr = (window.location && window.location.search) || "";
    if (queryStr.includes("demo=expired")) {
      const loginErrorBox = document.getElementById("loginError");
      if (loginErrorBox) {
        loginErrorBox.textContent = "Your demo session expired or the sandbox reset. Click Start Demo to choose a role again.";
        loginErrorBox.style.display = "block";
      }
    }

    // Enforce registration role dropdown & demo UI policy (fails safely to STUDENT only, demo off)
    const roleSelect = document.getElementById("regRole");
    if (roleSelect) {
      populateRegistrationRoleDropdown(roleSelect, ["STUDENT"]);
    }
    if (typeof ApiClient.getRegistrationPolicy === "function") {
      try {
        const policy = await ApiClient.getRegistrationPolicy({ apiMode: "production" });
        if (policy && Array.isArray(policy.allowed_roles) && roleSelect) {
          populateRegistrationRoleDropdown(roleSelect, policy.allowed_roles);
        }
        applyDemoModeUI(Boolean(policy && policy.demo_mode_enabled === true), {
          publicDemo: Boolean(policy && policy.public_demo_mode === true),
        });
      } catch (e) {
        console.error("Failed to load registration policy:", e);
        applyDemoModeUI(false);
      }
    }

    // Populate academic department dropdowns if present (always from production backend for normal registration)
    const deptSelect = document.getElementById("regDepartment");
    if (deptSelect) {
      try {
        const depts = await ApiClient.getDepartments({ apiMode: "production" });
        populateDepartmentDropdown(deptSelect, depts);
      } catch (e) {
        console.error("Failed to load departments:", e);
      }
    }

    // Handle Login Form
    const loginForm = document.getElementById("loginForm");
    if (loginForm) {
      let loginInFlight = false;
      loginForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (loginInFlight) return;
        const email = document.getElementById("loginEmail").value.trim();
        const password = document.getElementById("loginPassword").value;
        const errorBox = document.getElementById("loginError");
        const submitBtn =
          typeof loginForm.querySelector === "function"
            ? loginForm.querySelector('button[type="submit"]')
            : null;
        if (errorBox) errorBox.style.display = "none";

        loginInFlight = true;
        if (submitBtn) submitBtn.disabled = true;
        try {
          const data = await ApiClient.login(email, password);
          redirectToDashboard(data.role);
        } catch (err) {
          if (errorBox) {
            errorBox.textContent = err.message || "Invalid credentials";
            errorBox.style.display = "block";
          }
        } finally {
          loginInFlight = false;
          if (submitBtn) submitBtn.disabled = false;
        }
      });
    }

    // Handle Registration Form
    const registerForm = document.getElementById("registerForm");
    if (registerForm) {
      let registerInFlight = false;
      registerForm.addEventListener("submit", async (e) => {
        e.preventDefault();
        if (registerInFlight) return;
        const fullName = document.getElementById("regFullName").value.trim();
        const email = document.getElementById("regEmail").value.trim();
        const password = document.getElementById("regPassword").value;
        const role = document.getElementById("regRole").value;
        const deptId = document.getElementById("regDepartment").value;
        const designation = document.getElementById("regDesignation").value.trim();
        const errorBox = document.getElementById("regError");
        const submitBtn =
          typeof registerForm.querySelector === "function"
            ? registerForm.querySelector('button[type="submit"]')
            : null;
        const originalBtnText = submitBtn ? submitBtn.textContent : "";
        if (errorBox) errorBox.style.display = "none";

        registerInFlight = true;
        if (submitBtn) {
          submitBtn.disabled = true;
          submitBtn.textContent = "Creating Account…";
        }
        try {
          const data = await ApiClient.register({
            full_name: fullName,
            email: email,
            password: password,
            role: role,
            academic_department_id: deptId ? parseInt(deptId) : null,
            designation: designation
          });
          redirectToDashboard(data.role);
        } catch (err) {
          if (errorBox) {
            errorBox.textContent = err.message || "Registration failed";
            errorBox.style.display = "block";
          }
        } finally {
          registerInFlight = false;
          if (submitBtn) {
            submitBtn.disabled = false;
            submitBtn.textContent = originalBtnText;
          }
        }
      });
    }
  });
}

/**
 * 1-Click Quick Demo Login Helper (Local Demo Mode Only; No Embedded Passwords)
 */
async function quickDemoLogin(roleKey) {
  if (!isDemoModeEnabled()) {
    console.warn("Demo quick login is disabled in production mode.");
    return;
  }
  const normalizedKey = String(roleKey || "").trim().toLowerCase();
  if (!Object.prototype.hasOwnProperty.call(LOGIN_ROLE_CONFIG, normalizedKey)) {
    console.warn("Unsupported demo role requested.");
    return;
  }
  try {
    const data = await ApiClient.demoLogin(normalizedKey);
    redirectToDashboard(data.role);
  } catch (err) {
    const errorBox = typeof document !== "undefined" ? document.getElementById("loginError") : null;
    if (errorBox) {
      errorBox.textContent = (err && err.message) || "Demo login failed";
      errorBox.style.display = "block";
    } else if (typeof alert === "function") {
      alert("Demo login error: " + ((err && err.message) || "Unknown error"));
    }
  }
}

/**
 * Routes user to their dedicated role dashboard
 */
function redirectToDashboard(role) {
  switch (role) {
    case "STUDENT":
      window.location.href = "student-dashboard.html";
      break;
    case "TEACHER":
      window.location.href = "teacher-dashboard.html";
      break;
    case "HOD":
      window.location.href = "teacher-dashboard.html";
      break;
    case "SUPERVISOR":
    case "TECHNICIAN":
      window.location.href = "technician-workboard.html";
      break;
    case "ADMIN":
      window.location.href = "admin-dashboard.html";
      break;
    default:
      window.location.href = "student-dashboard.html";
  }
}

/**
 * Common Header Setup for all dashboards
 */
function applyPublicDemoBanner(isPublicDemo) {
  if (typeof document === "undefined") return;
  const publicBanner = document.getElementById("publicDemoNotice");
  if (publicBanner && publicBanner.classList) {
    publicBanner.classList.toggle("u-hidden", isPublicDemo !== true);
  }
}

async function syncPublicDemoBanner() {
  if (
    typeof ApiClient !== "undefined"
    && typeof ApiClient.isDemoSessionActive === "function"
    && ApiClient.isDemoSessionActive()
  ) {
    applyPublicDemoBanner(true);
    return true;
  }
  if (typeof ApiClient === "undefined" || typeof ApiClient.getRegistrationPolicy !== "function") {
    applyPublicDemoBanner(false);
    return false;
  }
  try {
    const policy = await ApiClient.getRegistrationPolicy();
    const isPublic = Boolean(policy && policy.public_demo_mode === true);
    applyPublicDemoBanner(isPublic);
    return isPublic;
  } catch (_) {
    applyPublicDemoBanner(false);
    return false;
  }
}

function setupDashboardHeader() {
  const user = ApiClient.getUser();
  if (!user) {
    window.location.href = "index.html";
    return;
  }

  const nameEl = document.getElementById("navUserName");
  const roleEl = document.getElementById("navUserRole");
  const deptEl = document.getElementById("navUserDept");

  if (nameEl) nameEl.textContent = user.full_name;
  if (roleEl) roleEl.textContent = user.role;
  if (deptEl) deptEl.textContent = user.academic_department_name || "Central Campus";

  const logoutBtn = document.getElementById("logoutBtn");
  if (logoutBtn) {
    logoutBtn.addEventListener("click", () => ApiClient.logout());
  }

  void syncPublicDemoBanner();
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    escapeHtml,
    renderDepartmentOptions,
    populateDepartmentDropdown,
    renderRegistrationRoleOptions,
    populateRegistrationRoleDropdown,
    applyDemoModeUI,
    applyPublicDemoBanner,
    syncPublicDemoBanner,
    isDemoModeEnabled,
    quickDemoLogin,
    redirectToDashboard,
    selectRole,
    executeActiveRoleDemo,
    togglePasswordVisibility,
    openRegisterModal,
    closeRegisterModal,
    openDemoModal,
    closeDemoModal,
    startPublicDemoRole,
    bindLoginPageHandlers,
  };
}
