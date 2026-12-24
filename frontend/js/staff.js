/**
 * CampusFix Supervisor & Ground Staff Workboard Controller
 * Aligned with Google Stitch Civic Collegiate Design System
 */

let techniciansList = [];
let allLoadedTasks = [];
let currentTaskTab = "ALL"; // "ALL" | "CRITICAL" | "MY_ASSIGNED"
let currentStatusFilter = "ALL";
let currentTradeFilter = "ALL";
let currentSearchTerm = "";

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
 * Frontend Role Guard for Maintenance & Ground Staff Workboard
 * Restricts access strictly to TECHNICIAN, SUPERVISOR, and ADMIN roles (matching backend /staff routes).
 * Redirects unauthenticated sessions to index.html and other roles to their authorized dashboard.
 */
function checkTechnicianAuthGuard() {
  const user = typeof ApiClient !== "undefined" ? ApiClient.getUser() : null;

  // If unauthenticated, redirect to index.html
  if (!user) {
    window.location.href = "index.html";
    return false;
  }

  // Allowed roles matching backend /api/v1/staff/my-tasks
  const allowedRoles = ["TECHNICIAN", "SUPERVISOR", "ADMIN"];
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
        case "HOD":
          window.location.href = "teacher-dashboard.html";
          break;
        default:
          window.location.href = "index.html";
      }
    }
    return false;
  }

  return true;
}

let staffControlsBound = false;

function handleTasksContainerClick(event) {
  const target = event && event.target;
  if (!target || typeof target.closest !== "function") return;
  const actionBtn = target.closest("[data-task-action]");
  if (!actionBtn) return;

  const taskId = Number(actionBtn.getAttribute("data-task-id"));
  if (!Number.isInteger(taskId) || taskId <= 0) return;

  const action = actionBtn.getAttribute("data-task-action");
  if (action === "assign") {
    handleAssignWorker(taskId);
  } else if (action === "start-work") {
    updateTaskStatus(taskId, "IN_PROGRESS");
  } else if (action === "open-proof") {
    openProofModal(taskId);
  }
}

function setupStaffControls() {
  if (typeof document === "undefined" || staffControlsBound) return;
  staffControlsBound = true;

  const refreshBtn = document.getElementById("refreshTasksBtn");
  if (refreshBtn) {
    refreshBtn.addEventListener("click", loadStaffTasks);
  }
  const submitProofBtn = document.getElementById("submitProofBtn");
  if (submitProofBtn) {
    submitProofBtn.addEventListener("click", submitProof);
  }
  const tasksContainer = document.getElementById("tasksContainer");
  if (tasksContainer) {
    tasksContainer.addEventListener("click", handleTasksContainerClick);
  }
  document.addEventListener("click", (event) => {
    const target = event && event.target;
    if (!target || typeof target.closest !== "function") return;
    if (target.closest('[data-staff-action="close-proof-modal"]')) {
      closeProofModal();
    }
  });
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", async () => {
    // 1. Authenticate & Role Guard
    if (!checkTechnicianAuthGuard()) return;
    if (typeof ApiClient.verifySession === "function" && !(await ApiClient.verifySession())) return;

    setupDashboardHeader();
    setupStaffControls();
    await loadTechnicians();
    await loadStaffTasks();

    // 2. Setup Role Notice Banner & Visual Identity
    const user = ApiClient.getUser();
    if (user) {
      const techNotice = document.getElementById("techRoleNotice");
      const techNoticeText = document.getElementById("techRoleNoticeText");
      const titleEl = document.getElementById("workboardTitle");
      const descEl = document.getElementById("workboardDesc");
      const myTasksLabel = document.getElementById("tabMyTasksLabel");

      if (user.role === "SUPERVISOR") {
        if (techNotice) {
          if (techNoticeText) {
            techNoticeText.textContent = `Operations Supervisor: ${user.full_name} | Shift Dispatch & Ground Workboard`;
          }
          if (techNotice.classList) techNotice.classList.add("tech-role-notice--supervisor");
          techNotice.style.display = "flex";
        }
        if (titleEl) titleEl.textContent = "Supervisor Dispatch & Operations Workboard";
        if (descEl) descEl.textContent = "Assign specialist technicians, monitor live repair queues, and track field resolution progress.";
        if (myTasksLabel) myTasksLabel.textContent = "Assigned to Team";
      } else if (user.role === "TECHNICIAN") {
        if (techNotice) {
          if (techNoticeText) {
            techNoticeText.textContent = `Active Ground Staff: ${user.full_name} (${user.trade_specialty || "Maintenance Specialist"})`;
          }
          techNotice.style.display = "flex";
        }
        if (titleEl) titleEl.textContent = "Field Operations & Work Orders";
        if (descEl) descEl.textContent = "Active repair queue: view assigned jobs, start work on site, and submit photographic proof of completion.";
        if (myTasksLabel) myTasksLabel.textContent = "My Assigned Tasks";
      }
    }

    // 3. Bind Search & Filter Controls
    setupTaskFilters();
  });
}

function setupTaskFilters() {
  const searchInput = document.getElementById("taskSearchInput");
  if (searchInput) {
    searchInput.addEventListener("input", (e) => {
      currentSearchTerm = (e.target.value || "").trim().toLowerCase();
      filterAndRenderTasks();
    });
  }

  const statusSelect = document.getElementById("taskStatusFilter");
  if (statusSelect) {
    statusSelect.addEventListener("change", (e) => {
      currentStatusFilter = e.target.value;
      filterAndRenderTasks();
    });
  }

  const tradeSelect = document.getElementById("taskTradeFilter");
  if (tradeSelect) {
    tradeSelect.addEventListener("change", (e) => {
      currentTradeFilter = e.target.value;
      filterAndRenderTasks();
    });
  }

  // Nav Tabs
  const tabAll = document.getElementById("tabAllTasks");
  const tabCritical = document.getElementById("tabCriticalTasks");
  const tabMy = document.getElementById("tabMyTasks");

  const setTab = (tabName, el) => {
    currentTaskTab = tabName;
    [tabAll, tabCritical, tabMy].forEach((t) => t && t.classList.remove("active"));
    if (el) el.classList.add("active");
    filterAndRenderTasks();
  };

  if (tabAll) tabAll.addEventListener("click", () => setTab("ALL", tabAll));
  if (tabCritical) tabCritical.addEventListener("click", () => setTab("CRITICAL", tabCritical));
  if (tabMy) tabMy.addEventListener("click", () => setTab("MY_ASSIGNED", tabMy));
}

async function loadTechnicians() {
  const user = ApiClient.getUser();
  if (user && ["SUPERVISOR", "ADMIN", "HOD"].includes((user.role || "").toUpperCase())) {
    try {
      techniciansList = await ApiClient.getTechnicians();
    } catch (e) {
      techniciansList = [];
    }
  } else {
    techniciansList = [];
  }
}

async function loadStaffTasks() {
  const container = document.getElementById("tasksContainer");
  if (!container) return;

  container.innerHTML = `
    <div class="u-text-center u-p-3 u-text-secondary">
      <svg class="ui-icon icon-spin-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
      <div>Refreshing maintenance assignments...</div>
    </div>
  `;

  try {
    const tasks = await ApiClient.getMyTasks();
    allLoadedTasks = tasks || [];

    // Calculate Quick Queue KPIs
    updateQueueKPIs(allLoadedTasks);

    // Render Live Operations Charts & Workload Breakdown
    renderStaffInsights(allLoadedTasks);

    // Render Filtered Tasks
    filterAndRenderTasks();
    if (typeof window !== "undefined" && window.CampusFixCollab && typeof window.CampusFixCollab.refreshNotifications === "function") {
      window.CampusFixCollab.refreshNotifications(false);
    }
  } catch (e) {
    console.error("Failed to load tasks:", e);
    container.innerHTML = `
      <div class="staff-error-box">
        <svg class="ui-icon staff-error-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/></svg>
        <div class="u-font-bold">Failed to load maintenance tasks</div>
        <div class="staff-error-msg">${escapeHtml(e.message)}</div>
      </div>
    `;
    showToast("Failed to load maintenance queue: " + e.message, "error");
  }
}

function updateQueueKPIs(tasks) {
  const kpiTotal = document.getElementById("kpiQueueTotal");
  const kpiCritical = document.getElementById("kpiQueueCritical");
  const kpiInProgress = document.getElementById("kpiQueueInProgress");
  const kpiSubmitted = document.getElementById("kpiQueueSubmitted");

  const total = tasks.length;
  const critical = tasks.filter((t) => t.priority === "LECTURE_CRITICAL").length;
  const inProgress = tasks.filter((t) => t.status === "IN_PROGRESS").length;
  const submitted = tasks.filter((t) => t.status === "SUBMITTED").length;

  if (kpiTotal) kpiTotal.textContent = total;
  if (kpiCritical) kpiCritical.textContent = critical;
  if (kpiInProgress) kpiInProgress.textContent = inProgress;
  if (kpiSubmitted) kpiSubmitted.textContent = submitted;
}

function renderStaffInsights(tasks) {
  const safeTasks = Array.isArray(tasks) ? tasks : [];
  const total = safeTasks.length;
  const pct = (n) => (total > 0 ? Math.round((n / total) * 100) : 0);

  const chartEl = document.getElementById("staffStatusChart");
  if (chartEl) {
    const submitted = safeTasks.filter((t) => t.status === "SUBMITTED").length;
    const assigned = safeTasks.filter((t) => t.status === "ASSIGNED").length;
    const inProgress = safeTasks.filter((t) => t.status === "IN_PROGRESS").length;
    const breached = safeTasks.filter((t) => Boolean(t.is_sla_breached)).length;
    const rows = [
      { label: "Awaiting Dispatch", count: submitted, mod: "chart-progress--amber" },
      { label: "Assigned", count: assigned, mod: "chart-progress--blue" },
      { label: "In Progress", count: inProgress, mod: "chart-progress--teal" },
      { label: "SLA Breached", count: breached, mod: "chart-progress--danger" },
    ];
    chartEl.innerHTML = rows.map((r) => `
      <div class="chart-bar-item">
        <div class="chart-bar-meta">
          <span>${escapeHtml(r.label)}</span>
          <span class="chart-bar-count">${r.count} (${pct(r.count)}%)</span>
        </div>
        <progress class="chart-progress ${r.mod}" value="${pct(r.count)}" max="100"></progress>
      </div>
    `).join("");
  }

  const workloadEl = document.getElementById("staffWorkloadList");
  const workloadSub = document.getElementById("staffWorkloadSub");
  if (workloadEl) {
    if (Array.isArray(techniciansList) && techniciansList.length > 0) {
      if (workloadSub) workloadSub.textContent = "Technician load";
      const counts = techniciansList.map((tech) => ({
        name: tech.full_name || "Technician",
        trade: tech.trade_specialty || "General",
        count: safeTasks.filter((t) => t.assigned_technician_id === tech.id).length,
      })).sort((a, b) => b.count - a.count).slice(0, 4);
      const maxLoad = Math.max(1, ...counts.map((c) => c.count));
      workloadEl.innerHTML = counts.map((c) => `
        <div class="chart-bar-item">
          <div class="chart-bar-meta">
            <span>${escapeHtml(c.name)} (${escapeHtml(c.trade)})</span>
            <span class="chart-bar-count">${c.count} active</span>
          </div>
          <progress class="chart-progress chart-progress--purple" value="${Math.round((c.count / maxLoad) * 100)}" max="100"></progress>
        </div>
      `).join("");
    } else {
      if (workloadSub) workloadSub.textContent = "By priority";
      const priorities = [
        { label: "Lecture-Critical", count: safeTasks.filter((t) => t.priority === "LECTURE_CRITICAL").length, mod: "chart-progress--danger" },
        { label: "Critical / High", count: safeTasks.filter((t) => t.priority === "CRITICAL" || t.priority === "HIGH").length, mod: "chart-progress--amber" },
        { label: "Medium / Low", count: safeTasks.filter((t) => t.priority === "MEDIUM" || t.priority === "LOW").length, mod: "chart-progress--blue" },
      ];
      workloadEl.innerHTML = priorities.map((p) => `
        <div class="chart-bar-item">
          <div class="chart-bar-meta">
            <span>${escapeHtml(p.label)}</span>
            <span class="chart-bar-count">${p.count} (${pct(p.count)}%)</span>
          </div>
          <progress class="chart-progress ${p.mod}" value="${pct(p.count)}" max="100"></progress>
        </div>
      `).join("");
    }
  }
}

function renderTaskProgressSteps(status) {
  const normalized = String(status || "SUBMITTED").toUpperCase();
  const steps = [
    { key: "SUBMITTED", label: "Queued" },
    { key: "ASSIGNED", label: "Dispatched" },
    { key: "IN_PROGRESS", label: "On Site" },
    { key: "RESOLVED", label: "Resolved" },
  ];
  const order = { SUBMITTED: 0, ASSIGNED: 1, IN_PROGRESS: 2, RESOLVED: 3, CLOSED: 3 };
  const currentIdx = Object.prototype.hasOwnProperty.call(order, normalized) ? order[normalized] : 0;
  return `
    <div class="issue-timeline" aria-label="Work order progress">
      ${steps.map((step, idx) => {
        const cls = idx < currentIdx ? "is-done" : (idx === currentIdx ? "is-current" : "");
        const line = idx < steps.length - 1 ? `<span class="timeline-line ${idx < currentIdx ? "is-done" : ""}"></span>` : "";
        return `<span class="timeline-step ${cls}"><span class="timeline-dot"></span><span>${escapeHtml(step.label)}</span></span>${line}`;
      }).join("")}
    </div>
  `;
}

function filterAndRenderTasks() {
  const container = document.getElementById("tasksContainer");
  if (!container) return;

  const user = ApiClient.getUser();
  const userId = user ? user.user_id : null;

  let filtered = [...allLoadedTasks];

  // 1. Tab Filter
  if (currentTaskTab === "CRITICAL") {
    filtered = filtered.filter((t) => t.priority === "LECTURE_CRITICAL");
  } else if (currentTaskTab === "MY_ASSIGNED") {
    const userRole = user ? (user.role || "").toUpperCase() : "";
    const isSupervisor = userRole === "SUPERVISOR" || userRole === "ADMIN";
    if (isSupervisor) {
      filtered = filtered.filter((t) => Boolean(t.assigned_technician_id));
    } else {
      filtered = filtered.filter((t) => userId && t.assigned_technician_id === userId);
    }
  }

  // 2. Status Select Filter
  if (currentStatusFilter !== "ALL") {
    filtered = filtered.filter((t) => t.status === currentStatusFilter);
  }

  // 3. Trade Select Filter
  if (currentTradeFilter !== "ALL") {
    filtered = filtered.filter((t) => (t.service_trade || "").toUpperCase() === currentTradeFilter);
  }

  // 4. Keyword Search Filter
  if (currentSearchTerm) {
    filtered = filtered.filter((t) => {
      const title = (t.title || "").toLowerCase();
      const desc = (t.description || "").toLowerCase();
      const loc = (t.location_room_or_block || "").toLowerCase();
      const trade = (t.service_trade || "").toLowerCase();
      const dept = (t.academic_department_name || "").toLowerCase();
      return (
        title.includes(currentSearchTerm) ||
        desc.includes(currentSearchTerm) ||
        loc.includes(currentSearchTerm) ||
        trade.includes(currentSearchTerm) ||
        dept.includes(currentSearchTerm)
      );
    });
  }

  if (filtered.length === 0) {
    container.innerHTML = `
      <div class="staff-empty-box">
        <svg class="ui-icon staff-empty-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/></svg>
        <h3 class="staff-empty-title">No Active Tasks In This View</h3>
        <p class="staff-empty-desc">
          All work orders matching your filters have either been resolved or cleared from the queue.
        </p>
      </div>
    `;
    return;
  }

  container.innerHTML = filtered.map(renderTaskCard).join("");
}

function renderTaskCard(task) {
  const user = ApiClient.getUser();
  const userId = user ? user.user_id : null;
  const userRole = user ? (user.role || "").toUpperCase() : "";
  const isSupervisor = userRole === "SUPERVISOR" || userRole === "ADMIN";
  const isTechnician = userRole === "TECHNICIAN";
  const isAssignedTech = isTechnician && Boolean(task.assigned_technician_id) && userId === task.assigned_technician_id;
  const isUnassigned = task.status === "SUBMITTED" || !task.assigned_technician_id;

  const isLectureCritical = task.priority === "LECTURE_CRITICAL";
  const cardCriticalClass = isLectureCritical ? "tech-card-critical" : "";

  const safeTaskId = Number.isInteger(Number(task.id)) && Number(task.id) > 0 ? Number(task.id) : 0;
  const safeStatusSlug = String(task.status || "submitted").toLowerCase().replace(/[^a-z0-9_-]/g, "");

  const priorityBadge = isLectureCritical
    ? `<span class="badge badge-lecture-critical u-inline-flex u-items-center u-gap-03"><svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 3 21 19 3 19 12 3"/><line x1="12" y1="10" x2="12" y2="14"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg><span>🚨 LECTURE-CRITICAL (15m SLA)</span></span>`
    : `<span class="badge u-font-bold">${escapeHtml(task.priority)}</span>`;

  const statusBadge = `badge badge-${safeStatusSlug}`;

  // Supervisor Assignment Dropdown (Strictly on SUBMITTED or unassigned tickets)
  let assignControlsHtml = "";
  if (isSupervisor && isUnassigned) {
    const techOptions = techniciansList
      .map((t) => {
        const safeTechId = Number.isInteger(Number(t && t.id)) && Number(t.id) > 0 ? Number(t.id) : "";
        if (safeTechId === "") return "";
        return `<option value="${safeTechId}">${escapeHtml(t.full_name)} (${escapeHtml(t.trade_specialty || "General")})</option>`;
      })
      .join("");

    assignControlsHtml = `
      <div class="staff-dispatch-panel">
        <span class="staff-dispatch-label">
          <svg class="ui-icon u-text-accent-blue" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
          <span>Dispatch Ground Worker:</span>
        </span>
        <select id="assignTech-${safeTaskId}" class="form-control staff-dispatch-select">
          <option value="">-- Choose Specialist --</option>
          ${techOptions}
        </select>
        <button class="btn btn-sm btn-primary u-btn-icon-bold" type="button" data-task-action="assign" data-task-id="${safeTaskId}">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="22" y1="2" x2="11" y2="13"/><polygon points="22 2 15 22 11 13 2 9 22 2"/></svg>
          <span>Dispatch Order</span>
        </button>
      </div>
    `;
  }

  // Action Buttons:
  // 1. SUBMITTED or unassigned ticket: Hide Start Work (only supervisor sees dispatch controls)
  // 2. ASSIGNED ticket: Start Work is available ONLY to the assigned technician (not supervisor or another technician)
  // 3. IN_PROGRESS ticket: Upload Fix Photo & Complete is available to the assigned technician (or supervisor)
  let workerActionsHtml = "";
  if (task.status === "ASSIGNED" && isAssignedTech) {
    workerActionsHtml = `
      <button class="btn btn-primary btn-inline-icon u-font-bold" type="button" data-task-action="start-work" data-task-id="${safeTaskId}">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="6 4 20 12 6 20 6 4"/></svg>
        <span>🟢 Start Work</span>
      </button>
    `;
  } else if (task.status === "IN_PROGRESS" && (isAssignedTech || isSupervisor)) {
    workerActionsHtml = `
      <button class="btn btn-success btn-inline-icon u-font-bold" type="button" data-task-action="open-proof" data-task-id="${safeTaskId}">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
        <span>📸 Upload Fix Photo &amp; Complete</span>
      </button>
    `;
  }

  let slotHtml = "";
  if (task.teacher_availability_slot) {
    slotHtml = `
      <div class="staff-assigned-note">
        <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
        <span><strong>Teacher Availability Window:</strong> ${escapeHtml(task.teacher_availability_slot)}</span>
      </div>
    `;
  }

  // Worker detail formatting
  let workerDisplay = "";
  if (task.assigned_technician_name) {
    const isMe = isTechnician && userId === task.assigned_technician_id;
    workerDisplay = `<span class="u-text-green-bold">${escapeHtml(task.assigned_technician_name)}${isMe ? " (You)" : ""}</span>`;
  } else {
    workerDisplay = `<span class="u-text-orange-bold">Awaiting Dispatch</span>`;
  }

  const actionsContainerHtml = workerActionsHtml ? `
    <div class="tech-mobile-actions staff-mobile-actions-row">
      ${workerActionsHtml}
    </div>
  ` : "";

  return `
    <div class="tech-card-modern ${cardCriticalClass} tech-mobile-card" id="task-card-${safeTaskId}">
      <div class="staff-card-top">
        <span class="badge staff-card-dept-badge">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="12" height="17" rx="1"/><rect x="15" y="9" width="6" height="12" rx="1"/></svg>
          <span>${escapeHtml(task.academic_department_name || "Campus Facility")}</span>
        </span>
        <div class="staff-card-badges">
          ${priorityBadge}
          <span class="${statusBadge} u-font-bold">${escapeHtml(task.status)}</span>
        </div>
      </div>

      <h3 class="staff-card-title">${escapeHtml(task.title)}</h3>
      <p class="staff-card-desc">${escapeHtml(task.description)}</p>

      ${renderTaskProgressSteps(task.status)}

      <div class="tech-meta-grid">
        <div class="u-flex u-items-center u-gap-035">
          <svg class="ui-icon u-text-accent-blue" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 10c0 7-9 12-9 12S3 17 3 10a9 9 0 1 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
          <span><strong>Location:</strong> ${escapeHtml(task.location_room_or_block)}</span>
        </div>
        <div class="u-flex u-items-center u-gap-035">
          <svg class="ui-icon u-text-amber-brown" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.3 2.3-2-2 2.3-2.3z"/></svg>
          <span><strong>Trade:</strong> ${escapeHtml(task.service_trade)}</span>
        </div>
        <div class="u-flex u-items-center u-gap-035">
          <svg class="ui-icon u-text-forest" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="14" rx="2"/><circle cx="9" cy="12" r="2"/><line x1="14" y1="10" x2="18" y2="10"/><line x1="14" y1="14" x2="17" y2="14"/></svg>
          <span><strong>Worker:</strong> ${workerDisplay}</span>
        </div>
      </div>

      ${slotHtml}
      ${assignControlsHtml}
      <div class="stitch-card-footer">
        <button class="comments-trigger-btn" type="button" data-collab-action="open-discussion" data-issue-id="${safeTaskId}">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
          <span>Comments (<span data-comment-count-for="${safeTaskId}">${Array.isArray(task.comments) ? task.comments.length : 0}</span>)</span>
        </button>
        ${actionsContainerHtml}
      </div>
    </div>
  `;
}

async function handleAssignWorker(taskId) {
  const select = document.getElementById(`assignTech-${taskId}`);
  const techId = select ? select.value : null;
  if (!techId) {
    showToast("Please choose a ground worker from the list before dispatching.", "error");
    return;
  }

  try {
    const res = await ApiClient.assignTicket(taskId, parseInt(techId));
    const workerName = res && res.assigned_to ? res.assigned_to : "Specialist";
    showToast(`Work order dispatched to ${workerName} successfully!`, "success");
    await loadStaffTasks();
  } catch (e) {
    console.error("Dispatch error:", e);
    showToast("Dispatch error: " + e.message, "error");
  }
}

async function updateTaskStatus(taskId, status) {
  try {
    await ApiClient.updateStatus(taskId, status, "Technician on site, work in progress");
    showToast(`Status updated to ${status}. Work started!`, "success");
    await loadStaffTasks();
  } catch (e) {
    console.error("Status update error:", e);
    showToast("Status update error: " + e.message, "error");
  }
}

// ── Proof Modal & File Upload Logic (Batch 5C Integration Preserved) ──────────

let activeProofTaskId = null;

function openProofModal(taskId) {
  activeProofTaskId = taskId;

  const fileInput = document.getElementById("proofPhotoFile");
  const noteInput = document.getElementById("proofNote");
  const hiddenUrl = document.getElementById("proofPhotoUrl");
  const previewBox = document.getElementById("proofPreviewContainer");
  const statusBox = document.getElementById("proofStatusMessage");
  const submitBtn = document.getElementById("submitProofBtn");

  if (fileInput) {
    fileInput.value = "";
    fileInput.onchange = handleProofFileChange;
  }
  if (noteInput) noteInput.value = "";
  if (hiddenUrl) hiddenUrl.value = "";
  if (previewBox) previewBox.style.display = "none";
  if (statusBox) {
    statusBox.style.display = "none";
    statusBox.textContent = "";
  }
  if (submitBtn) {
    submitBtn.disabled = false;
    submitBtn.innerHTML = `
      <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l2.4 2.4 3.4-.3.9 3.3 2.9 1.8-1.3 3.2 1.3 3.2-2.9 1.8-.9 3.3-3.4-.3L12 22l-2.4-2.4-3.4.3-.9-3.3-2.9-1.8 1.3-3.2-1.3-3.2 2.9-1.8.9-3.3 3.4.3L12 2z"/><path d="m9 12 2 2 4-4"/></svg>
      <span>Verify &amp; Mark Resolved</span>
    `;
  }

  const modal = document.getElementById("proofModal");
  if (modal) modal.classList.add("open");
}

function closeProofModal() {
  activeProofTaskId = null;
  const modal = document.getElementById("proofModal");
  if (modal) modal.classList.remove("open");
}

function handleProofFileChange(e) {
  const fileInput = e ? e.target : document.getElementById("proofPhotoFile");
  if (!fileInput || !fileInput.files || fileInput.files.length === 0) return;

  const file = fileInput.files[0];
  const maxBytes = 10 * 1024 * 1024; // 10 MB

  if (file.size > maxBytes) {
    showProofStatus("File exceeds the 10 MB limit. Please select a smaller image.", "error");
    fileInput.value = "";
    const previewBox = document.getElementById("proofPreviewContainer");
    if (previewBox) previewBox.style.display = "none";
    return;
  }

  // Clear any existing error
  const statusBox = document.getElementById("proofStatusMessage");
  if (statusBox) statusBox.style.display = "none";

  // Show image preview
  const previewBox = document.getElementById("proofPreviewContainer");
  const previewImg = document.getElementById("proofPreviewImg");
  const fileInfo = document.getElementById("proofFileInfo");

  if (previewImg && typeof URL !== "undefined" && URL.createObjectURL) {
    previewImg.src = URL.createObjectURL(file);
    if (previewBox) previewBox.style.display = "block";
  }

  if (fileInfo) {
    const sizeKb = (file.size / 1024).toFixed(1);
    fileInfo.textContent = `📷 ${escapeHtml(file.name)} (${sizeKb} KB)`;
  }
}

function showProofStatus(message, type) {
  const statusBox = document.getElementById("proofStatusMessage");
  if (!statusBox) return;

  statusBox.textContent = message;
  statusBox.style.display = "block";

  if (type === "error") {
    statusBox.style.background = "#fee2e2";
    statusBox.style.color = "#991b1b";
    statusBox.style.border = "1px solid #f87171";
  } else if (type === "success") {
    statusBox.style.background = "#dcfce7";
    statusBox.style.color = "#166534";
    statusBox.style.border = "1px solid #86efac";
  } else {
    statusBox.style.background = "#e0f2fe";
    statusBox.style.color = "#075985";
    statusBox.style.border = "1px solid #7dd3fc";
  }
}

function setProofLoading(isLoading, label = "Processing...") {
  const submitBtn = document.getElementById("submitProofBtn");
  const cancelBtn = document.getElementById("cancelProofBtn");

  if (submitBtn) {
    submitBtn.disabled = isLoading;
    submitBtn.innerHTML = isLoading
      ? `<svg class="ui-icon icon-spin-md" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg><span>${escapeHtml(label)}</span>`
      : `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l2.4 2.4 3.4-.3.9 3.3 2.9 1.8-1.3 3.2 1.3 3.2-2.9 1.8-.9 3.3-3.4-.3L12 22l-2.4-2.4-3.4.3-.9-3.3-2.9-1.8 1.3-3.2-1.3-3.2 2.9-1.8.9-3.3 3.4.3L12 2z"/><path d="m9 12 2 2 4-4"/></svg><span>Verify &amp; Mark Resolved</span>`;
  }
  if (cancelBtn) {
    cancelBtn.disabled = isLoading;
  }
}

async function submitProof() {
  if (!activeProofTaskId) return;

  const fileInput = document.getElementById("proofPhotoFile");
  const noteInput = document.getElementById("proofNote");

  const file = fileInput && fileInput.files ? fileInput.files[0] : null;
  const note = noteInput ? noteInput.value.trim() : "";

  // 1. Client-Side Validations
  if (!file) {
    showProofStatus("Please select or capture a proof photo before resolving.", "error");
    return;
  }

  const maxBytes = 10 * 1024 * 1024;
  if (file.size > maxBytes) {
    showProofStatus("File exceeds the 10 MB limit. Please select a smaller image.", "error");
    return;
  }

  if (!note) {
    showProofStatus("Please provide a brief resolution summary note.", "error");
    return;
  }

  // 2. Set Loading State
  setProofLoading(true, "Uploading photo proof...");
  showProofStatus("Uploading image to server...", "info");

  try {
    // 3. Upload file via FormData to POST /api/v1/uploads
    const uploadRes = await ApiClient.uploadFile(file);
    if (!uploadRes || !uploadRes.url) {
      throw new Error("Upload did not return a valid photo URL.");
    }

    const hiddenUrl = document.getElementById("proofPhotoUrl");
    if (hiddenUrl) hiddenUrl.value = uploadRes.url;

    setProofLoading(true, "Recording resolution proof...");
    showProofStatus("Registering repair proof...", "info");

    // 4. Submit proof URL to POST /api/v1/staff/issues/{id}/proof
    await ApiClient.uploadProof(activeProofTaskId, uploadRes.url, note);

    showProofStatus("Proof verified! Ticket marked as RESOLVED.", "success");
    showToast("Repair proof verified and ticket closed!", "success");

    // Brief delay so user sees confirmation before queue refresh
    setTimeout(async () => {
      closeProofModal();
      await loadStaffTasks();
    }, 600);

  } catch (err) {
    console.error("Proof submission failed:", err);
    showProofStatus(`Failed to complete ticket: ${err.message}`, "error");
    setProofLoading(false);
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    checkTechnicianAuthGuard,
    submitProof,
    handleProofFileChange,
    renderTaskCard,
    setupStaffControls,
    handleTasksContainerClick,
  };
}
