/**
 * CampusFix Dean & Executive Admin Controller
 * Aligned with Google Stitch Civic Collegiate Design System
 */

let loadedDeptLeague = [];

/**
 * Escape HTML for XSS prevention
 */
function escapeHtml(str) {
  if (!str) return "";
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

/**
 * Floating Toast Notification Helper
 */
function showToast(message, type = "success", duration = 4000) {
  let container = document.getElementById("toastContainer");
  if (!container) {
    container = document.createElement("div");
    container.id = "toastContainer";
    container.className = "stitch-toast-container";
    container.setAttribute("aria-live", "polite");
    container.setAttribute("aria-atomic", "true");
    document.body.appendChild(container);
  }

  const toast = document.createElement("div");
  toast.className = `stitch-toast toast-${type}`;
  toast.setAttribute("role", "status");

  let iconSvg = '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/>';
  if (type === "error") iconSvg = '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>';
  else if (type === "info") iconSvg = '<circle cx="12" cy="12" r="9"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>';

  toast.innerHTML = `
    <svg class="ui-icon stitch-toast-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconSvg}</svg>
    <div class="stitch-toast-content">${escapeHtml(message)}</div>
    <button class="stitch-toast-close" type="button" aria-label="Dismiss notification">&times;</button>
  `;

  const closeBtn = toast.querySelector(".stitch-toast-close");
  let removeTimeout = null;

  const dismissToast = () => {
    if (removeTimeout) clearTimeout(removeTimeout);
    toast.style.opacity = "0";
    toast.style.transform = "translateY(-10px)";
    setTimeout(() => {
      if (toast.parentNode) toast.parentNode.removeChild(toast);
    }, 200);
  };

  if (closeBtn) closeBtn.addEventListener("click", dismissToast);
  removeTimeout = setTimeout(dismissToast, duration);
  container.appendChild(toast);
}

/**
 * Frontend Role Guard for Admin Command Center
 * Restricts access strictly to ADMIN, HOD, and SUPERVISOR roles (matching backend /admin routes).
 * Redirects unauthenticated sessions to index.html and other roles to their authorized dashboard.
 */
function checkAdminAuthGuard() {
  const user = typeof ApiClient !== "undefined" ? ApiClient.getUser() : null;

  // If unauthenticated, redirect to index.html
  if (!user) {
    window.location.href = "index.html";
    return false;
  }

  // Allowed roles matching backend /api/v1/admin/dashboard
  const allowedRoles = ["ADMIN", "HOD", "SUPERVISOR"];
  const userRole = (user.role || "").toUpperCase();

  if (!allowedRoles.includes(userRole)) {
    if (typeof redirectToDashboard === "function") {
      redirectToDashboard(userRole);
    } else {
      switch (userRole) {
        case "STUDENT":
          window.location.href = "student-dashboard.html";
          break;
        case "TEACHER":
          window.location.href = "teacher-dashboard.html";
          break;
        case "TECHNICIAN":
          window.location.href = "technician-workboard.html";
          break;
        default:
          window.location.href = "index.html";
      }
    }
    return false;
  }

  return true;
}

let adminControlsBound = false;

function setupAdminControls() {
  if (typeof document === "undefined" || adminControlsBound) return;
  adminControlsBound = true;

  const exportBtn = document.getElementById("exportAuditBtn");
  if (exportBtn) {
    exportBtn.addEventListener("click", openAuditModal);
  }
  const printBtn = document.getElementById("printAuditBtn");
  if (printBtn) {
    printBtn.addEventListener("click", () => window.print());
  }
  document.addEventListener("click", (event) => {
    const target = event && event.target;
    if (!target || typeof target.closest !== "function") return;
    if (target.closest('[data-admin-action="close-audit-modal"]')) {
      closeAuditModal();
    }
  });

  const navMap = [
    { btn: "tabOverview", section: "adminOverviewSection" },
    { btn: "tabLeague", section: "adminLeagueSection" },
    { btn: "tabBroadcastsNav", section: "adminBroadcastsSection" },
  ];
  navMap.forEach(({ btn, section }) => {
    const btnEl = document.getElementById(btn);
    if (!btnEl) return;
    btnEl.addEventListener("click", () => {
      navMap.forEach(({ btn: id }) => {
        const el = document.getElementById(id);
        if (el && el.classList) el.classList.toggle("active", id === btn);
      });
      const sectionEl = document.getElementById(section);
      if (sectionEl && typeof sectionEl.scrollIntoView === "function") {
        sectionEl.scrollIntoView({ behavior: "smooth", block: "start" });
      }
    });
  });
}

function applyAdminRoleVisibility(user) {
  if (typeof document === "undefined") return;
  const role = user && user.role ? String(user.role).trim().toUpperCase() : "";
  const canExportAudit = role === "ADMIN";
  const canCreateBroadcast = role === "ADMIN" || role === "SUPERVISOR";

  const exportBtn = document.getElementById("exportAuditBtn");
  if (exportBtn) {
    if (exportBtn.classList && typeof exportBtn.classList.toggle === "function") {
      exportBtn.classList.toggle("u-hidden", !canExportAudit);
    }
    exportBtn.disabled = !canExportAudit;
  }

  const broadcastForm = document.getElementById("createBroadcastForm");
  if (broadcastForm && broadcastForm.classList && typeof broadcastForm.classList.toggle === "function") {
    broadcastForm.classList.toggle("u-hidden", !canCreateBroadcast);
  }
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", async () => {
    // 1. Authenticate & Role Guard
    if (!checkAdminAuthGuard()) return;
    if (typeof ApiClient.verifySession === "function" && !(await ApiClient.verifySession())) return;

    setupDashboardHeader();
    setupAdminControls();
    applyAdminRoleVisibility(ApiClient.getUser());
    await loadExecutiveDashboard();
    await loadBroadcasts();

    const broadcastForm = document.getElementById("createBroadcastForm");
    if (broadcastForm) {
      broadcastForm.addEventListener("submit", handleCreateBroadcast);
    }

    const deptSearchInput = document.getElementById("deptSearchInput");
    if (deptSearchInput) {
      deptSearchInput.addEventListener("input", handleDeptSearch);
    }
  });
}

function handleDeptSearch(e) {
  const term = (e.target.value || "").trim().toLowerCase();
  if (!loadedDeptLeague || loadedDeptLeague.length === 0) return;

  const filtered = loadedDeptLeague.filter(
    (d) =>
      d.name.toLowerCase().includes(term) ||
      (d.code && d.code.toLowerCase().includes(term))
  );
  renderDeptLeagueTable(filtered);
}

function renderDeptLeagueTable(departments) {
  const tbody = document.getElementById("deptLeagueTbody");
  if (!tbody) return;

  if (!departments || departments.length === 0) {
    tbody.innerHTML = `
      <tr>
        <td class="u-text-center u-p-2 u-text-secondary" colspan="5">
          No matching academic departments found.
        </td>
      </tr>
    `;
    return;
  }

  tbody.innerHTML = departments
    .map((d) => {
      const hasRate = d.total > 0 && d.rate_percent !== null && d.rate_percent !== undefined;
      const rateVal = hasRate ? Math.min(d.rate_percent, 100) : 0;
      const rateClass = !hasRate
        ? "league-progress--muted"
        : d.rate_percent >= 80
          ? "league-progress--success"
          : d.rate_percent >= 50
            ? "league-progress--blue"
            : "league-progress--danger";
      return `
      <tr>
        <td class="league-dept-cell">
          ${escapeHtml(d.name)}
          <span class="badge league-dept-code">
            ${escapeHtml(d.code || "")}
          </span>
        </td>
        <td class="league-num-cell">${d.total}</td>
        <td class="league-stat-cell"><span class="u-text-success-bold">${d.resolved}</span></td>
        <td class="league-stat-cell"><span class="u-text-danger-bold">${d.open}</span></td>
        <td>
          <div class="league-progress-row">
            <progress class="league-progress ${rateClass}" value="${rateVal}" max="100" aria-label="Resolution efficiency"></progress>
            <span class="league-rate-label">${hasRate ? `${d.rate_percent}%` : "N/A"}</span>
          </div>
        </td>
      </tr>
    `;
    })
    .join("");
}

async function loadExecutiveDashboard() {
  try {
    const data = await ApiClient.getAdminDashboard();

    // 1. Update KPIs
    const kpiTotal = document.getElementById("kpiTotal");
    const kpiResolved = document.getElementById("kpiResolved");
    const kpiOpen = document.getElementById("kpiOpen");
    const kpiRate = document.getElementById("kpiRate");
    const kpiSla = document.getElementById("kpiSla");
    const kpiCritical = document.getElementById("kpiCritical");

    if (kpiTotal) kpiTotal.textContent = data.kpis.total_issues;
    if (kpiResolved) kpiResolved.textContent = data.kpis.resolved_issues;
    if (kpiOpen) kpiOpen.textContent = data.kpis.open_issues;
    if (kpiRate) {
      const hasRate = data.kpis.total_issues > 0 && data.kpis.resolution_rate_percent !== null && data.kpis.resolution_rate_percent !== undefined;
      kpiRate.textContent = hasRate ? `${data.kpis.resolution_rate_percent}%` : "N/A";
    }
    if (kpiSla) kpiSla.textContent = data.kpis.sla_breached;
    if (kpiCritical) kpiCritical.textContent = data.kpis.critical_active;

    // 2. Render Department League Table
    loadedDeptLeague = data.department_league || [];
    renderDeptLeagueTable(loadedDeptLeague);

    // 3. Render Institutional Analytics Charts
    renderAdminCharts(data);
  } catch (e) {
    console.error("Failed to load admin metrics:", e);
    showToast("Failed to load executive metrics: " + e.message, "error");
  }
}

function renderAdminCharts(data) {
  const resEl = document.getElementById("adminResolutionChart");
  const kpis = (data && data.kpis) || {};
  const total = Number(kpis.total_issues) || 0;
  const resolved = Number(kpis.resolved_issues) || 0;
  const open = Number(kpis.open_issues) || 0;
  const sla = Number(kpis.sla_breached) || 0;
  const rate = total > 0 && kpis.resolution_rate_percent !== null && kpis.resolution_rate_percent !== undefined
    ? Number(kpis.resolution_rate_percent)
    : 0;

  if (resEl) {
    const circumference = 2 * Math.PI * 46;
    const dashLen = ((Math.max(0, Math.min(100, rate)) / 100) * circumference).toFixed(1);
    const rateLabel = total > 0 ? `${rate}%` : "N/A";
    resEl.innerHTML = `
      <div class="donut-layout">
        <div class="donut-svg-wrap">
          <svg class="donut-svg" viewBox="0 0 120 120" aria-hidden="true">
            <circle class="donut-track" cx="60" cy="60" r="46"></circle>
            <circle class="donut-segment" cx="60" cy="60" r="46" stroke-dasharray="${dashLen} ${circumference.toFixed(1)}"></circle>
          </svg>
          <div class="donut-center-label">
            <span class="donut-center-value">${escapeHtml(rateLabel)}</span>
            <span class="donut-center-caption">Resolved</span>
          </div>
        </div>
        <div class="donut-legend">
          <div class="donut-legend-row">
            <span class="donut-legend-key"><span class="donut-swatch donut-swatch--teal"></span>Resolved &amp; Closed</span>
            <span class="chart-bar-count">${resolved}</span>
          </div>
          <div class="donut-legend-row">
            <span class="donut-legend-key"><span class="donut-swatch donut-swatch--blue"></span>Open Queue</span>
            <span class="chart-bar-count">${open}</span>
          </div>
          <div class="donut-legend-row">
            <span class="donut-legend-key"><span class="donut-swatch donut-swatch--danger"></span>SLA Overdue</span>
            <span class="chart-bar-count">${sla}</span>
          </div>
          <div class="donut-legend-row">
            <span class="donut-legend-key"><span class="donut-swatch donut-swatch--muted"></span>Total Tickets</span>
            <span class="chart-bar-count">${total}</span>
          </div>
        </div>
      </div>
    `;
  }

  const tradeEl = document.getElementById("adminTradeChart");
  if (tradeEl) {
    const trades = Array.isArray(data && data.trade_breakdown) ? [...data.trade_breakdown] : [];
    if (trades.length === 0) {
      tradeEl.innerHTML = `<div class="notif-item">No service trade records available yet.</div>`;
    } else {
      trades.sort((a, b) => (Number(b.count) || 0) - (Number(a.count) || 0));
      const maxCount = Math.max(1, ...trades.map((t) => Number(t.count) || 0));
      const palette = [
        "chart-progress--blue",
        "chart-progress--teal",
        "chart-progress--purple",
        "chart-progress--amber",
        "chart-progress--emerald",
      ];
      tradeEl.innerHTML = trades.slice(0, 5).map((t, idx) => {
        const count = Number(t.count) || 0;
        const widthPct = Math.round((count / maxCount) * 100);
        return `
          <div class="chart-bar-item">
            <div class="chart-bar-meta">
              <span>${escapeHtml(String(t.trade || "GENERAL").replace(/_/g, " "))}</span>
              <span class="chart-bar-count">${count}</span>
            </div>
            <progress class="chart-progress ${palette[idx % palette.length]}" value="${widthPct}" max="100"></progress>
          </div>
        `;
      }).join("");
    }
  }
}

async function loadBroadcasts() {
  const container = document.getElementById("broadcastListContainer");
  if (!container) return;

  try {
    const notices = await ApiClient.getBroadcasts();
    if (!notices || notices.length === 0) {
      container.innerHTML = `
        <div class="broadcast-empty-box">
          <svg class="ui-icon broadcast-empty-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 11v2a1 1 0 0 0 1 1h3l5 4V6L7 10H4a1 1 0 0 0-1 1z"/><path d="M16 8.5a5 5 0 0 1 0 7"/></svg>
          <div>No active maintenance bulletins.</div>
        </div>
      `;
      return;
    }

    container.innerHTML = notices
      .map(
        (n) => `
      <div class="broadcast-item-card">
        <div class="broadcast-item-head">
          <h4 class="broadcast-item-title">
            <svg class="ui-icon u-text-accent-blue" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/></svg>
            <span>${escapeHtml(n.title)}</span>
          </h4>
          <span class="term-badge broadcast-item-scope">${escapeHtml(n.scope || "CAMPUS")}</span>
        </div>
        <p class="broadcast-item-msg">${escapeHtml(n.message)}</p>
        <div class="broadcast-item-meta">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
          <span>Published: ${new Date(n.created_at).toLocaleString()}</span>
        </div>
      </div>
    `
      )
      .join("");
  } catch (e) {
    console.error("Failed to load broadcasts:", e);
    container.innerHTML = `<div class="u-text-danger u-text-082">Failed to load broadcasts: ${escapeHtml(e.message)}</div>`;
  }
}

async function handleCreateBroadcast(e) {
  e.preventDefault();
  const titleInput = document.getElementById("bcTitle");
  const messageInput = document.getElementById("bcMessage");
  const submitBtn = document.getElementById("submitBroadcastBtn");

  const title = titleInput ? titleInput.value.trim() : "";
  const message = messageInput ? messageInput.value.trim() : "";

  if (!title || !message) {
    showToast("Please provide both a headline and details for the announcement.", "error");
    return;
  }

  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.innerHTML = `
      <svg class="ui-icon icon-spin-md" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
      <span>Publishing...</span>
    `;
  }

  try {
    await ApiClient.createBroadcast(title, message, "CAMPUS_WIDE");
    document.getElementById("createBroadcastForm").reset();
    showToast("Campus-wide bulletin published successfully!", "success");
    await loadBroadcasts();
    if (typeof window !== "undefined" && window.CampusFixCollab && typeof window.CampusFixCollab.refreshNotifications === "function") {
      window.CampusFixCollab.refreshNotifications(false);
    }
  } catch (err) {
    console.error("Broadcast error:", err);
    showToast("Broadcast error: " + err.message, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = `
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
        <span>Publish Campus Bulletin</span>
      `;
    }
  }
}

async function openAuditModal() {
  const exportBtn = document.getElementById("exportAuditBtn");
  if (exportBtn) exportBtn.disabled = true;

  try {
    const report = await ApiClient.getAuditReport();
    document.getElementById("auditInstitution").textContent = report.institution;
    document.getElementById("auditGenerated").textContent = new Date(report.generated_at).toLocaleString();
    document.getElementById("auditReceived").textContent = report.total_grievances_received;
    document.getElementById("auditResolved").textContent = report.total_grievances_resolved;
    const hasAuditRate = report.total_grievances_received > 0 && report.resolution_percentage !== null && report.resolution_percentage !== undefined;
    document.getElementById("auditRate").textContent = hasAuditRate ? `${report.resolution_percentage}%` : "N/A";
    document.getElementById("auditInterventions").textContent = report.lecture_critical_interventions;
    document.getElementById("auditCompliance").textContent = report.statutory_compliance_status;

    document.getElementById("auditModal").classList.add("open");
  } catch (e) {
    console.error("Failed to generate audit report:", e);
    showToast("Failed to generate audit report: " + e.message, "error");
  } finally {
    if (exportBtn) exportBtn.disabled = false;
  }
}

function closeAuditModal() {
  document.getElementById("auditModal").classList.remove("open");
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    checkAdminAuthGuard,
    applyAdminRoleVisibility,
    setupAdminControls,
    openAuditModal,
    closeAuditModal,
    renderDeptLeagueTable,
    loadBroadcasts,
  };
}
