/**
 * CampusFix Teacher / Faculty Portal Controller
 * Aligned with Google Stitch Civic Collegiate Design System
 */

// In-Memory State
let allLoadedIssues = [];
let currentTeacherScope = "ALL"; // "ALL" | "DEPARTMENT_ONLY" | "FACULTY_ROOM" | "CAMPUS_WIDE"
let activeSignOffIssueId = null;
let activeReopenIssueId = null;
let lastFocusedElement = null;

/**
 * Frontend Role Guard
 * Restricts access strictly to TEACHER, HOD, and ADMIN roles.
 * Redirects unauthenticated sessions to index.html and other roles to their dashboards.
 */
function checkTeacherAuthGuard() {
  const user = ApiClient.getUser();

  // If unauthenticated, redirect to index.html
  if (!user) {
    window.location.href = "index.html";
    return false;
  }

  // Allowed roles for faculty portal
  const allowedRoles = ["TEACHER", "HOD", "ADMIN"];
  if (!allowedRoles.includes(user.role)) {
    if (typeof redirectToDashboard === "function") {
      redirectToDashboard(user.role);
    } else {
      switch (user.role) {
        case "STUDENT":
          window.location.href = "student-dashboard.html";
          break;
        case "TECHNICIAN":
        case "SUPERVISOR":
          window.location.href = "technician-workboard.html";
          break;
        default:
          window.location.href = "student-dashboard.html";
      }
    }
    return false;
  }

  return true;
}

let teacherControlsBound = false;

function handleTeacherDelegatedClick(event) {
  const target = event && event.target;
  if (!target || typeof target.closest !== "function") return;

  const uploadLink = target.closest("[data-protected-upload]");
  if (uploadLink) {
    openProtectedUploadImage(event, uploadLink);
    return;
  }

  const actionEl = target.closest("[data-teacher-action]");
  if (!actionEl) return;

  const action = actionEl.getAttribute("data-teacher-action");
  const issueId = Number(actionEl.getAttribute("data-issue-id"));

  switch (action) {
    case "dismiss-broadcast": {
      const banner = document.getElementById("broadcastBanner");
      if (banner) banner.style.display = "none";
      break;
    }
    case "open-lc-modal":
      openLectureCriticalModal();
      break;
    case "close-lc-modal":
      closeLectureCriticalModal();
      break;
    case "open-fr-modal":
      openFacultyRoomModal();
      break;
    case "close-fr-modal":
      closeFacultyRoomModal();
      break;
    case "close-verify-modal":
      closeVerifyModal();
      break;
    case "submit-teacher-verification":
      submitTeacherVerification();
      break;
    case "close-reopen-modal":
      closeReopenModal();
      break;
    case "open-signoff":
      if (Number.isInteger(issueId) && issueId > 0) openSignOffModal(issueId);
      break;
    case "open-reopen":
      if (Number.isInteger(issueId) && issueId > 0) openReopenModal(issueId);
      break;
    default:
      break;
  }
}

function setupTeacherControls() {
  if (typeof document === "undefined" || teacherControlsBound) return;
  teacherControlsBound = true;
  document.addEventListener("click", handleTeacherDelegatedClick);
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", async () => {
    // 1. Authenticate & Role Guard
    if (!checkTeacherAuthGuard()) return;
    if (typeof ApiClient.verifySession === "function" && !(await ApiClient.verifySession())) return;

    setupDashboardHeader();
    setupTeacherIdentity();
    setupTeacherControls();

    // 2. Load Broadcast Notices & Departments
    await loadBroadcastNotice();
    await loadDepartmentsDropdown();

    // 3. Load Real Faculty Data from APIs
    await loadAllDashboardData();

    // 4. Bind Navigation, Filter & Modal Listeners
    setupNavigationTabs();
    setupFilterPills();
    setupSearchAndFilters();
    setupModalAccessibility();

    // 5. Bind Form Submissions
    const lectureCriticalForm = document.getElementById("lectureCriticalForm");
    if (lectureCriticalForm) lectureCriticalForm.addEventListener("submit", handleLectureCriticalSubmit);

    const facultyRoomForm = document.getElementById("facultyRoomForm");
    if (facultyRoomForm) facultyRoomForm.addEventListener("submit", handleFacultyRoomSubmit);

    const reopenForm = document.getElementById("reopenForm");
    if (reopenForm) reopenForm.addEventListener("submit", handleReopenSubmit);
  });
}

/**
 * Configure teacher and HOD identity, subtitles, and executive console styling
 */
function setupTeacherIdentity() {
  const user = ApiClient.getUser();
  if (!user) return;

  const isHOD = user.role === "HOD";
  const fullName = user.full_name || (isHOD ? "Department HOD" : "Faculty Member");
  const cleanName = fullName.replace(/\s*\((Demo\s+)?(HOD|Teacher|Faculty)\)/i, "").trim();
  const deptName = user.academic_department_name;

  const welcomeEl = document.getElementById("welcomeTeacherName");
  if (welcomeEl) welcomeEl.textContent = cleanName;

  const deptSubEl = document.getElementById("facultyDeptSubtitle");
  if (deptSubEl) {
    if (isHOD) {
      deptSubEl.textContent = `${deptName || "Academic Department"} | HOD Management Console`;
    } else if (deptName) {
      deptSubEl.textContent = `${deptName} | Faculty Portal`;
    } else {
      deptSubEl.textContent = `General Faculty | Faculty Portal`;
    }
  }

  // Set explicit role tag
  const roleEl = document.getElementById("navUserRole");
  if (roleEl) roleEl.textContent = user.role;

  const userDeptEl = document.getElementById("navUserDept");
  if (userDeptEl) {
    userDeptEl.textContent = isHOD ? `${deptName || "Department"} (HOD)` : (deptName || "Faculty Portal");
  }

  // Distinct HOD Console UI Enhancements
  if (isHOD) {
    document.title = "Department HOD Console — CampusFix";

    const brandSub = document.querySelector(".stitch-brand-subtitle");
    if (brandSub) {
      brandSub.textContent = "HOD Console";
      if (brandSub.classList) brandSub.classList.add("hod-mode-pill");
    }

    const termBadge = document.querySelector(".term-badge");
    if (termBadge) {
      termBadge.textContent = "Department Executive Console";
      if (termBadge.classList) termBadge.classList.add("hod-mode-pill");
    }

    const welcomeDesc = document.querySelector(".stitch-welcome-desc");
    if (welcomeDesc) {
      welcomeDesc.innerHTML = `Department governance: supervise faculty facilities, expedite lecture emergencies, and monitor resolution SLAs. <span class="stitch-dept-highlight" id="facultyDeptSubtitle">${escapeHtml(deptName || "Department")}</span>`;
    }

    const queueTitle = document.getElementById("teacherQueueTitle");
    if (queueTitle) {
      queueTitle.textContent = "Department Infrastructure & Faculty Grievance Queue";
    }

    const queueDesc = document.getElementById("teacherQueueDesc");
    if (queueDesc) {
      queueDesc.textContent = "Department-level supervision: classroom teaching hubs, research labs, and faculty work orders.";
    }

    // Navigation tab labels for HOD
    const tabDash = document.getElementById("tabFacultyDashboard");
    if (tabDash) {
      tabDash.innerHTML = `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="3" width="7" height="7" rx="1.5"/><rect x="14" y="14" width="7" height="7" rx="1.5"/><rect x="3" y="14" width="7" height="7" rx="1.5"/></svg><span>Command Center</span>`;
    }
    const tabSignOff = document.getElementById("tabSignOffNav");
    if (tabSignOff) {
      tabSignOff.innerHTML = `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-4z"/><path d="m9 12 2 2 4-4"/></svg><span>Pending Approvals</span>`;
    }
  }

  const officeTextEl = document.getElementById("assignedOfficeText");
  if (officeTextEl) {
    if (deptName) {
      officeTextEl.textContent = `${deptName} ${isHOD ? "HOD Executive Suite" : "Faculty Lounge & Suites"}`;
    } else {
      officeTextEl.textContent = `General Faculty Lounge & Suites`;
    }
  }
}

/**
 * Load Campus Broadcast Notice via API
 */
async function loadBroadcastNotice() {
  try {
    const notices = await ApiClient.getBroadcasts();
    const banner = document.getElementById("broadcastBanner");
    if (banner && notices && notices.length > 0) {
      const latest = notices[0];
      document.getElementById("broadcastTitle").textContent = latest.title;
      document.getElementById("broadcastMsg").textContent = latest.message;
      banner.style.display = "flex";
      const notifList = document.getElementById("notifPopoverList");
      if (notifList) {
        notifList.innerHTML = notices.slice(0, 4).map((n) => `
          <div class="notif-item">
            <strong>${escapeHtml(n.title || "Campus Notice")}</strong>
            <span class="notif-item-meta">${escapeHtml(n.message || "")}</span>
          </div>
        `).join("");
      }
    } else if (banner) {
      banner.style.display = "none";
    }
  } catch (e) {
    console.error("Failed to load broadcast notice:", e);
  }
}

/**
 * Populate Department Selects in Emergency and Faculty Modals
 */
async function loadDepartmentsDropdown() {
  const user = ApiClient.getUser();
  const selects = [document.getElementById("lcDept"), document.getElementById("frDept")];

  try {
    const depts = await ApiClient.getDepartments();
    selects.forEach(sel => {
      if (!sel) return;
      sel.innerHTML = (Array.isArray(depts) ? depts : []).map(d => {
        const numId = Number(d && d.id);
        if (!Number.isInteger(numId) || numId <= 0) return "";
        const safeIdStr = escapeHtml(String(numId));
        const isSelected = user && numId === Number(user.academic_department_id) ? "selected" : "";
        return `<option value="${safeIdStr}" ${isSelected}>${escapeHtml(d.name)} (${escapeHtml(d.code)})</option>`;
      }).join("");
    });
  } catch (e) {
    console.error("Failed to load departments:", e);
  }
}

/**
 * Fetch Issues Queue, Compute Real KPIs, and Render Feeds
 */
async function loadAllDashboardData() {
  try {
    // Teachers are authorized to fetch scope_view=ALL, receiving dept, faculty-room, and campus issues
    const issues = await ApiClient.getIssues({ scope_view: "ALL" });
    allLoadedIssues = Array.isArray(issues) ? issues : [];

    // Calculate Real KPI Metrics with Strict Scoping
    calculateAndRenderTeacherKPIs();

    // Render Urgent Lecture Disruption Alert Banner
    renderLectureDisruptionBanner();

    // Render Distinct HOD Executive Console (if role is HOD)
    renderHODConsoleIfApplicable();

    // Render Faculty Issues Queue
    renderTeacherQueue();

    // Render Verification / Sign-Off Section
    renderSignOffSection();

    // Render Right Panel Private Faculty Quarters List
    renderPrivateQuartersPanel();

    // Render Live Department Analytics & Escalation Watch
    renderTeacherAnalytics();
    if (typeof window !== "undefined" && window.CampusFixCollab && typeof window.CampusFixCollab.refreshNotifications === "function") {
      window.CampusFixCollab.refreshNotifications(false);
    }

  } catch (err) {
    console.error("Failed to load faculty dashboard data:", err);
    const container = document.getElementById("teacherFeedContainer");
    if (container) {
      container.innerHTML = `<div class="badge badge-sla-breached feed-error-banner">Failed to load faculty issues: ${escapeHtml(err.message)}</div>`;
    }
    showToast("Failed to load dashboard data: " + err.message, "error");
  }
}

function renderTeacherAnalytics() {
  const chartEl = document.getElementById("teacherStatusChart");
  if (chartEl) {
    const total = allLoadedIssues.length || 0;
    const submitted = allLoadedIssues.filter((i) => i.status === "SUBMITTED").length;
    const inProgress = allLoadedIssues.filter((i) => i.status === "ASSIGNED" || i.status === "IN_PROGRESS").length;
    const resolved = allLoadedIssues.filter((i) => i.status === "RESOLVED" || i.status === "CLOSED").length;
    const critical = allLoadedIssues.filter((i) => (i.priority === "LECTURE_CRITICAL" || i.priority === "CRITICAL") && i.status !== "CLOSED").length;
    const pct = (n) => (total > 0 ? Math.round((n / total) * 100) : 0);
    const rows = [
      { label: "Awaiting Dispatch", count: submitted, mod: "chart-progress--blue" },
      { label: "Assigned / In Progress", count: inProgress, mod: "chart-progress--amber" },
      { label: "Resolved & Closed", count: resolved, mod: "chart-progress--teal" },
      { label: "Active Critical / 15m SLA", count: critical, mod: "chart-progress--danger" },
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

  const activityEl = document.getElementById("teacherActivityList");
  if (activityEl) {
    const user = ApiClient.getUser();
    const watch = allLoadedIssues
      .filter((i) => (i.status === "RESOLVED" && canFacultyVerifyIssue(user, i)) || ((i.priority === "LECTURE_CRITICAL" || i.is_sla_breached) && i.status !== "CLOSED"))
      .slice(0, 4);
    if (watch.length === 0) {
      activityEl.innerHTML = `<div class="notif-item">All priority alerts and sign-offs are clear.</div>`;
    } else {
      activityEl.innerHTML = watch.map((item) => {
        const badgeCls = item.status === "RESOLVED" ? "stitch-badge-emerald" : "stitch-badge-danger";
        const badgeLabel = item.status === "RESOLVED" ? "Sign-Off Ready" : (item.is_sla_breached ? "SLA Overdue" : "15m Priority");
        return `
          <div class="activity-item">
            <div class="activity-main">
              <div class="activity-title">${escapeHtml(item.title || "Issue Alert")}</div>
              <div class="activity-meta">${escapeHtml(item.location_room_or_block || "Department")} • ${escapeHtml(item.service_trade || "General")}</div>
            </div>
            <span class="stitch-badge ${badgeCls}">${escapeHtml(badgeLabel)}</span>
          </div>
        `;
      }).join("");
    }
  }
}

/**
 * Calculate KPI Metrics Strictly From Real API Data
 * Department and Role Scoping Enforced
 */
function calculateAndRenderTeacherKPIs() {
  const user = ApiClient.getUser();
  const userId = user ? user.user_id : null;
  const userDeptId = user ? user.academic_department_id : null;
  const isAdmin = user && user.role === "ADMIN";

  // 1. My Open Requests (Reported by this teacher and not closed)
  const myRequests = allLoadedIssues.filter(i => userId && i.reported_by_user_id === userId);
  const myOpenRequests = myRequests.filter(i => i.status !== "CLOSED");

  const kpiMyReqEl = document.getElementById("kpiMyRequestsCount");
  if (kpiMyReqEl) kpiMyReqEl.textContent = myOpenRequests.length;

  const kpiMyReqSub = document.getElementById("kpiMyRequestsSubtext");
  if (kpiMyReqSub) kpiMyReqSub.textContent = `${myRequests.length} Total Filed (${myOpenRequests.length} Active)`;

  // 2. Active Lecture Disruptions (Scoped to teacher's dept or campus-wide, or all if admin)
  const activeLc = allLoadedIssues.filter(i => {
    if (i.priority !== "LECTURE_CRITICAL" || i.status === "CLOSED") return false;
    if (!isAdmin && userDeptId && i.academic_department_id && i.academic_department_id !== userDeptId && i.scope !== "CAMPUS_WIDE") {
      return false;
    }
    return true;
  });

  const kpiLcEl = document.getElementById("kpiLectureCriticalCount");
  if (kpiLcEl) kpiLcEl.textContent = activeLc.length;

  const kpiLcSub = document.getElementById("kpiLectureCriticalSubtext");
  if (kpiLcSub) {
    kpiLcSub.textContent = activeLc.length > 0 ? "🚨 In-Session Alert Active" : "No Active Emergencies";
  }

  const kpiLcBadge = document.getElementById("kpiLectureCriticalBadge");
  if (kpiLcBadge) {
    kpiLcBadge.textContent = activeLc.length > 0 ? "15m SLA Active" : "15m Target";
  }

  // 3. Requests In Progress (Scoped to teacher's dept or campus-wide, or all if admin)
  const inProgress = allLoadedIssues.filter(i => {
    if (i.status !== "IN_PROGRESS" && i.status !== "ASSIGNED") return false;
    if (!isAdmin && userDeptId && i.academic_department_id && i.academic_department_id !== userDeptId && i.scope !== "CAMPUS_WIDE") {
      return false;
    }
    return true;
  });

  const kpiProgEl = document.getElementById("kpiInProgressCount");
  if (kpiProgEl) kpiProgEl.textContent = inProgress.length;

  const kpiProgSub = document.getElementById("kpiInProgressSubtext");
  if (kpiProgSub) kpiProgSub.textContent = `${inProgress.length} Assigned Orders`;

  // 4. Resolved Requests (Completed & Awaiting Sign-off)
  const resolvedAll = allLoadedIssues.filter(i => {
    if (i.status !== "RESOLVED" && i.status !== "CLOSED") return false;
    if (!isAdmin && userDeptId && i.academic_department_id && i.academic_department_id !== userDeptId && i.scope !== "CAMPUS_WIDE") {
      return false;
    }
    return true;
  });

  // Pending Sign-Off: strictly issues authorized for this user to verify
  const pendingSignOff = allLoadedIssues.filter(i => {
    if (i.status !== "RESOLVED") return false;
    return canFacultyVerifyIssue(i, user);
  });

  const isHOD = user && user.role === "HOD";

  // When HOD is active, calculate distinct Department Leadership Metrics
  if (isHOD) {
    const deptIssues = allLoadedIssues.filter(i => userDeptId && i.academic_department_id === userDeptId);
    // Open in-field tickets (SUBMITTED, ASSIGNED, IN_PROGRESS) matching Admin Dashboard definition
    const deptOpen = deptIssues.filter(i => i.status === "SUBMITTED" || i.status === "ASSIGNED" || i.status === "IN_PROGRESS");
    // Active lifecycle tickets not yet closed (includes RESOLVED pending verification)
    const deptActive = deptIssues.filter(i => i.status !== "CLOSED");
    // Resolved and Closed issues (repaired by technician or officially signed off)
    const deptResolved = deptIssues.filter(i => i.status === "RESOLVED" || i.status === "CLOSED").length;
    const deptRate = deptIssues.length > 0 ? `${Math.round((deptResolved / deptIssues.length) * 1000) / 10}%` : "N/A";

    const kpiMyReqEl = document.getElementById("kpiMyRequestsCount");
    if (kpiMyReqEl) kpiMyReqEl.textContent = deptOpen.length;

    const kpiMyReqCard = document.getElementById("kpiCardMyRequests");
    if (kpiMyReqCard) {
      const label = kpiMyReqCard.querySelector(".kpi-card-label");
      if (label) label.textContent = "Department Open Tickets";
      const badge = kpiMyReqCard.querySelector(".kpi-status-tag");
      if (badge) badge.textContent = "Open Queue";
      kpiMyReqCard.title = `${deptOpen.length} Open In-Field + ${pendingSignOff.length} Pending Sign-Off = ${deptActive.length} Active Lifecycle (${deptIssues.length} Total Grievances)`;
    }
    const kpiMyReqSub = document.getElementById("kpiMyRequestsSubtext");
    if (kpiMyReqSub) {
      kpiMyReqSub.textContent = deptIssues.length > 0 
        ? `${deptIssues.length} Total Grievances (${deptActive.length} Active)`
        : "No Grievances Recorded";
    }

    const kpiLcEl = document.getElementById("kpiLectureCriticalCount");
    if (kpiLcEl) kpiLcEl.textContent = activeLc.length;
    const kpiLcSub = document.getElementById("kpiLectureCriticalSubtext");
    if (kpiLcSub) kpiLcSub.textContent = activeLc.length > 0 ? "🚨 In-Session Alert Active" : "No Active Emergencies";
    const kpiLcBadge = document.getElementById("kpiLectureCriticalBadge");
    if (kpiLcBadge) kpiLcBadge.textContent = activeLc.length > 0 ? "15m SLA Active" : "15m Target";

    const kpiProgEl = document.getElementById("kpiInProgressCount");
    if (kpiProgEl) kpiProgEl.textContent = pendingSignOff.length;
    const kpiProgCard = document.getElementById("kpiCardInProgress");
    if (kpiProgCard) {
      const label = kpiProgCard.querySelector(".kpi-card-label");
      if (label) label.textContent = "Pending Approvals";
      const icon = kpiProgCard.querySelector(".kpi-card-icon");
      if (icon) {
        icon.className = "kpi-card-icon purple";
        icon.innerHTML = `<svg class="ui-icon ui-icon-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-4z"/><path d="m9 12 2 2 4-4"/></svg>`;
      }
      const badge = kpiProgCard.querySelector(".kpi-status-tag");
      if (badge) badge.textContent = "Sign-Off";
    }
    const kpiProgSub = document.getElementById("kpiInProgressSubtext");
    if (kpiProgSub) kpiProgSub.textContent = pendingSignOff.length > 0 ? `${pendingSignOff.length} Repairs Need Verification` : "All Verified";

    const kpiResEl = document.getElementById("kpiResolvedCount");
    if (kpiResEl) kpiResEl.textContent = deptRate;
    const kpiResCard = document.getElementById("kpiCardResolved");
    if (kpiResCard) {
      const label = kpiResCard.querySelector(".kpi-card-label");
      if (label) label.textContent = "Department Resolution Rate";
    }
    const kpiResSub = document.getElementById("kpiResolvedSubtext");
    if (kpiResSub) {
      kpiResSub.textContent = deptIssues.length > 0
        ? `${deptResolved} of ${deptIssues.length} Resolved/Closed`
        : "No Grievances Recorded";
    }

    const badgeSignOff = document.getElementById("pendingSignOffBadge");
    if (badgeSignOff) {
      badgeSignOff.textContent = `${pendingSignOff.length} Pending Sign-Off`;
    }
    return;
  }

  const kpiResEl = document.getElementById("kpiResolvedCount");
  if (kpiResEl) kpiResEl.textContent = resolvedAll.length;

  const kpiResSub = document.getElementById("kpiResolvedSubtext");
  if (kpiResSub) {
    kpiResSub.textContent = pendingSignOff.length > 0 ? `${pendingSignOff.length} Awaiting Sign-Off` : "All Verified";
  }

  const badgeSignOff = document.getElementById("pendingSignOffBadge");
  if (badgeSignOff) {
    badgeSignOff.textContent = `${pendingSignOff.length} Pending Sign-Off`;
  }
}

function canFacultyVerifyIssue(issue, user) {
  if (!issue || !user) return false;
  const userRole = String(user.role || "").trim().toUpperCase();
  const userId = user.user_id !== undefined ? user.user_id : user.id;
  const userDeptId = user.academic_department_id;
  if (userRole === "ADMIN" || userRole === "SUPERVISOR") return true;
  if (userId && issue.reported_by_user_id === userId) return true;
  if (
    (userRole === "TEACHER" || userRole === "HOD") &&
    userDeptId &&
    issue.academic_department_id === userDeptId
  ) {
    return true;
  }
  return false;
}

function renderLectureDisruptionActionHtml(topEmergency, safeEmergencyId, user) {
  const issueStatus = String(topEmergency && topEmergency.status ? topEmergency.status : "")
    .trim()
    .toUpperCase();

  if (issueStatus === "RESOLVED" && canFacultyVerifyIssue(topEmergency, user)) {
    return `
      <button type="button" class="btn btn-outline btn-sm u-justify-center" data-teacher-action="open-signoff" data-issue-id="${safeEmergencyId}">
        <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/></svg>
        <span>Approve &amp; Sign Off</span>
      </button>
    `;
  }

  const statusPillMap = {
    SUBMITTED: { badgeClass: "stitch-badge-amber", label: "Awaiting Technician Dispatch" },
    ASSIGNED: { badgeClass: "stitch-badge-blue-soft", label: "Technician Assigned" },
    IN_PROGRESS: { badgeClass: "stitch-badge-blue-soft", label: "Repair In Progress" },
    REOPENED: { badgeClass: "stitch-badge-danger", label: "Rework Requested" },
    RESOLVED: { badgeClass: "stitch-badge-surface", label: "Resolved • Awaiting Dept Sign-Off" },
  };
  const pill = statusPillMap[issueStatus] || {
    badgeClass: "stitch-badge-surface",
    label: `Status: ${issueStatus || "OPEN"}`,
  };

  return `
    <span class="stitch-badge ${pill.badgeClass} u-justify-center">
      <span>${escapeHtml(pill.label)}</span>
    </span>
  `;
}

/**
 * Render Prominent Urgent Lecture Disruption Alert Banner
 */
function renderLectureDisruptionBanner() {
  const container = document.getElementById("lectureDisruptionContainer");
  if (!container) return;

  const user = ApiClient.getUser();
  const userDeptId = user ? user.academic_department_id : null;
  const isAdmin = user && user.role === "ADMIN";

  const activeLc = allLoadedIssues.filter(i => {
    if (i.priority !== "LECTURE_CRITICAL" || i.status === "CLOSED") return false;
    if (!isAdmin && userDeptId && i.academic_department_id && i.academic_department_id !== userDeptId && i.scope !== "CAMPUS_WIDE") {
      return false;
    }
    return true;
  });

  if (activeLc.length === 0) {
    container.innerHTML = `
      <div class="emergency-ok-banner">
        <div class="u-flex u-items-center u-gap-md">
          <div class="emergency-ok-icon">
            <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/></svg>
          </div>
          <div>
            <span class="emergency-ok-title">All Classroom & Lecture AV Systems Operational</span>
            <span class="u-text-078 u-text-secondary">Zero active in-session lecture disruptions logged across department facilities.</span>
          </div>
        </div>
        <span class="stitch-badge stitch-badge-emerald-sm">
          Rapid Dispatch Ready (15m SLA)
        </span>
      </div>
    `;
    return;
  }

  // Active Lecture Disruption
  const topEmergency = activeLc[0];
  const safeEmergencyId = Number.isInteger(Number(topEmergency.id)) && Number(topEmergency.id) > 0 ? Number(topEmergency.id) : 0;
  const assignedTech = topEmergency.assigned_technician_name ? `Technician Assigned: ${topEmergency.assigned_technician_name}` : "Dispatched to Duty Technician";

  container.innerHTML = `
    <div class="lc-banner-top">
      <div class="lc-banner-title">
        <svg class="ui-icon ui-icon-lg u-text-amber-gold" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 3 21 19 3 19 12 3"/><line x1="12" y1="10" x2="12" y2="14"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
        <span>Active Lecture Disruption & Academic Priority Incident</span>
      </div>
      <div class="lc-sla-pill">
        <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="13" r="8"/><line x1="12" y1="9" x2="12" y2="13"/><line x1="9" y1="2" x2="15" y2="2"/></svg>
        <span>Classroom Emergency Response SLA Target: 15-Minute Rapid AV Dispatch</span>
      </div>
    </div>

    <div class="lc-banner-body">
      <div class="lc-banner-details">
        <div class="u-flex u-items-center u-gap-sm u-flex-wrap">
          <span class="stitch-badge badge-priority-critical">
            <span class="live-dot emergency-dot-danger"></span>
            <span>Critical Priority • In-Session Class</span>
          </span>
          <span class="stitch-badge stitch-badge-blue-soft">
            <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="13 17 18 12 13 7"/><polyline points="6 17 11 12 6 7"/></svg>
            <span>${escapeHtml(assignedTech)}</span>
          </span>
          <span class="u-text-075 u-text-secondary">Ticket #${safeEmergencyId}</span>
        </div>

        <div>
          <div class="lc-hall-title">
            <svg class="ui-icon u-text-danger-hex" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M4 21h16"/><path d="M6 21V5a2 2 0 0 1 2-2h8a2 2 0 0 1 2 2v16"/><circle cx="14" cy="12" r="1"/></svg>
            <span>${escapeHtml(topEmergency.location_room_or_block)}</span>
          </div>
          <p class="lc-hall-desc">
            <strong>${escapeHtml(topEmergency.title)}:</strong> ${escapeHtml(topEmergency.description)}
          </p>
        </div>

        <div class="lc-progress-track">
          <div class="lc-progress-bar">
            <div class="lc-progress-fill"></div>
          </div>
          <div class="emergency-meta-row">
            <span>Reported: ${escapeHtml(new Date(topEmergency.created_at).toLocaleTimeString([], {hour: '2-digit', minute:'2-digit'}))}</span>
            <span class="u-text-danger-hex-bold">Status: ${escapeHtml(topEmergency.status)}</span>
            <span>Target: 15 Mins</span>
          </div>
        </div>
      </div>

      <div class="lc-banner-actions">
        <a href="tel:4410" class="btn btn-primary emergency-call-primary">
          <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M22 16.9v3a2 2 0 0 1-2.2 2 19.8 19.8 0 0 1-8.6-3.1 19.5 19.5 0 0 1-6-6A19.8 19.8 0 0 1 2.1 4.2 2 2 0 0 1 4.1 2h3a2 2 0 0 1 2 1.7c.1 1 .4 1.9.7 2.8a2 2 0 0 1-.4 2.1L8.1 9.9a16 16 0 0 0 6 6l1.3-1.3a2 2 0 0 1 2.1-.4c.9.3 1.8.6 2.8.7A2 2 0 0 1 22 16.9z"/></svg>
          <span>Call AV Desk (Ext. 4410)</span>
        </a>
        ${renderLectureDisruptionActionHtml(topEmergency, safeEmergencyId, user)}
      </div>
    </div>
  `;
}

/**
 * Render Distinct HOD Executive Department Governance Console
 * Provides deep departmental analytics, SLA health, facility breakdown, and pending approvals
 */
function renderHODConsoleIfApplicable() {
  const container = document.getElementById("hodDepartmentConsoleContainer");
  if (!container) return;

  const user = ApiClient.getUser();
  const isHOD = user && user.role === "HOD";

  if (!isHOD) {
    container.style.display = "none";
    container.innerHTML = "";
    return;
  }

  const deptName = user.academic_department_name || "Academic Department";
  const deptId = user.academic_department_id;
  const deptIssues = allLoadedIssues.filter(i => deptId && i.academic_department_id === deptId);
  const deptOpen = deptIssues.filter(i => i.status === "SUBMITTED" || i.status === "ASSIGNED" || i.status === "IN_PROGRESS");
  const deptActive = deptIssues.filter(i => i.status !== "CLOSED");
  const deptResolved = deptIssues.filter(i => i.status === "RESOLVED" || i.status === "CLOSED").length;
  const deptRate = deptIssues.length > 0 ? `${Math.round((deptResolved / deptIssues.length) * 1000) / 10}%` : "N/A";
  const pendingApprovals = allLoadedIssues.filter(
    i => i.status === "RESOLVED" && canFacultyVerifyIssue(i, user)
  );
  const activeLc = deptIssues.filter(i => i.priority === "LECTURE_CRITICAL" && i.status !== "CLOSED");

  // Facility distribution
  const classrooms = deptIssues.filter(i => i.scope === "DEPARTMENT_ONLY");
  const facultyQuarters = deptIssues.filter(i => i.scope === "FACULTY_ROOM");

  container.style.display = "block";
  container.innerHTML = `
    <div class="hod-console-card">
      <div class="hod-console-header">
        <div class="u-flex u-items-center u-gap-085">
          <div class="hod-console-icon">
            <svg class="ui-icon icon-26" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 3v18h18"/><path d="m7 15 4-4 3 3 5-6"/></svg>
          </div>
          <div>
            <div class="u-flex u-items-center u-gap-06 u-flex-wrap">
              <h2 class="hod-console-title">
                ${escapeHtml(deptName)} • HOD Department Command &amp; Oversight
              </h2>
              <span class="stitch-badge stitch-badge-purple">Executive Authority</span>
            </div>
            <p class="hod-console-subtitle">
              Real-time departmental governance, laboratory infrastructure health, faculty accountability, and pending repair sign-offs.
            </p>
          </div>
        </div>
        <div class="u-flex u-items-center u-gap-lg u-flex-wrap">
          <button class="btn btn-sm btn-outline hod-escalate-btn" data-teacher-action="open-lc-modal" type="button">
            <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polygon points="12 3 21 19 3 19 12 3"/><line x1="12" y1="10" x2="12" y2="14"/><line x1="12" y1="17" x2="12.01" y2="17"/></svg>
            <span>Escalate Disruption</span>
          </button>
          <a href="#verificationSection" class="btn btn-sm btn-primary hod-review-link">
            <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-4z"/><path d="m9 12 2 2 4-4"/></svg>
            <span>Review Sign-Offs (${pendingApprovals.length})</span>
          </a>
        </div>
      </div>

      <!-- 3-Column Executive Insight Cards -->
      <div class="hod-metrics-grid">
        <!-- Card 1: Department SLA & Resolution Rate -->
        <div class="hod-metric-card">
          <div class="u-flex u-justify-between u-items-center u-mb-065">
            <span class="hod-metric-label">Resolution Efficiency</span>
            <span class="u-text-078-bold ${deptRate !== 'N/A' && parseFloat(deptRate) >= 70 ? 'u-text-success' : 'u-text-accent-blue'}">${deptRate}</span>
          </div>
          <div class="hod-metric-value">
            ${deptIssues.length > 0 ? `${deptResolved} / ${deptIssues.length} <span class="hod-metric-sub">Resolved</span>` : '<span class="hod-metric-empty">No Grievances</span>'}
          </div>
          <progress class="hod-progress" value="${deptRate !== 'N/A' ? Math.min(Math.max(parseFloat(deptRate) || 0, 0), 100) : 0}" max="100" aria-label="Department resolution efficiency"></progress>
          <span class="hod-metric-caption">
            ${deptIssues.length === 0 ? 'No recorded departmental tickets' : `${deptOpen.length} open tickets in field • ${pendingApprovals.length} awaiting verification (${deptActive.length} active lifecycle)`}
          </span>
        </div>

        <!-- Card 2: Faculty & Lab Accountability -->
        <div class="hod-metric-card">
          <span class="hod-metric-label hod-metric-label--block">Faculty &amp; Facility Breakdown</span>
          <div class="hod-breakdown-list">
            <div class="u-flex u-justify-between u-items-center">
              <span class="u-text-secondary">Classrooms &amp; Labs:</span>
              <span class="u-font-bold u-text-main">${classrooms.length}</span>
            </div>
            <div class="u-flex u-justify-between u-items-center">
              <span class="u-text-secondary">Private Faculty Suites:</span>
              <span class="u-font-bold u-text-main">${facultyQuarters.length}</span>
            </div>
            <div class="u-flex u-justify-between u-items-center">
              <span class="u-text-secondary">Disruption Emergencies:</span>
              <span class="u-font-bold ${activeLc.length > 0 ? 'u-text-danger' : 'u-text-success'}">${activeLc.length}</span>
            </div>
          </div>
        </div>

        <!-- Card 3: Pending Sign-Off Pipeline -->
        <div class="hod-metric-card">
          <span class="hod-metric-label hod-metric-label--block">Sign-Off &amp; Audit Status</span>
          <div class="hod-metric-value ${pendingApprovals.length > 0 ? 'u-text-amber-brown' : 'u-text-success'}">
            ${pendingApprovals.length} <span class="hod-metric-sub">Awaiting Sign-Off</span>
          </div>
          <p class="u-text-078 u-text-secondary u-m-0 u-leading-snug">
            ${pendingApprovals.length > 0 ? 'Technicians have uploaded proof photos. Faculty or HOD verification is required to officially close.' : 'All completed departmental repairs are verified and closed.'}
          </p>
        </div>
      </div>
    </div>
  `;
}

/**
 * Filter & Render Faculty Issues Queue
 */
function renderTeacherQueue() {
  const container = document.getElementById("teacherFeedContainer");
  if (!container) return;

  const searchInput = document.getElementById("searchTeacherInput");
  const searchTerm = searchInput ? searchInput.value.trim().toLowerCase() : "";

  const prioritySelect = document.getElementById("filterTeacherPriority");
  const selectedPriority = prioritySelect ? prioritySelect.value : "ALL";

  const user = ApiClient.getUser();
  const userDeptId = user ? user.academic_department_id : null;
  const isAdmin = user && user.role === "ADMIN";

  // Filter Issues
  let filtered = allLoadedIssues.filter(issue => {
    // Dept scoping for department-level items (unless campus-wide or admin)
    if (!isAdmin && userDeptId && issue.academic_department_id && issue.academic_department_id !== userDeptId && issue.scope !== "CAMPUS_WIDE") {
      return false;
    }

    // Scope Filter
    if (currentTeacherScope === "DEPARTMENT_ONLY" && issue.scope !== "DEPARTMENT_ONLY") {
      return false;
    }
    if (currentTeacherScope === "FACULTY_ROOM" && issue.scope !== "FACULTY_ROOM") {
      return false;
    }
    if (currentTeacherScope === "CAMPUS_WIDE" && issue.scope !== "CAMPUS_WIDE") {
      return false;
    }

    // Priority Filter
    if (selectedPriority !== "ALL" && issue.priority !== selectedPriority) {
      return false;
    }

    // Search Query
    if (searchTerm) {
      const titleMatch = (issue.title || "").toLowerCase().includes(searchTerm);
      const descMatch = (issue.description || "").toLowerCase().includes(searchTerm);
      const locMatch = (issue.location_room_or_block || "").toLowerCase().includes(searchTerm);
      const tradeMatch = (issue.service_trade || "").toLowerCase().includes(searchTerm);
      const reporterMatch = (issue.reported_by_name || "").toLowerCase().includes(searchTerm);
      if (!titleMatch && !descMatch && !locMatch && !tradeMatch && !reporterMatch) return false;
    }

    return true;
  });

  const badge = document.getElementById("queueActiveBadge");
  if (badge) badge.textContent = `${filtered.length} Requests in View`;

  if (filtered.length === 0) {
    container.innerHTML = `
      <div class="empty-state feed-empty-box">
        <div class="empty-state-icon">✅</div>
        <h3 class="feed-empty-title">No Active Issues</h3>
        <p class="feed-empty-desc">Everything in this category is currently operating properly.</p>
      </div>
    `;
    return;
  }

  container.innerHTML = filtered.map(renderFacultyCard).join("");
}

/**
 * Validate uploaded image path strictly against the backend /uploads/ contract.
 */
function sanitizeUploadImageUrl(url) {
  if (typeof url !== "string") return "";
  const trimmed = url.trim();
  if (/^\/uploads\/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$/i.test(trimmed)) {
    return trimmed;
  }
  return "";
}

function resolveApiAssetUrl(safePath) {
  if (!safePath) return "";
  if (typeof ApiClient !== "undefined" && typeof ApiClient.resolveAssetUrl === "function") {
    return ApiClient.resolveAssetUrl(safePath);
  }
  const loc = typeof window !== "undefined" && window.location ? window.location : null;
  const origin = loc && loc.protocol === "https:" && loc.origin ? loc.origin.replace(/\/+$/, "") : "http://127.0.0.1:8000";
  return `${origin}${safePath}`;
}

const pendingProtectedImagePaths = new Set();

function openProtectedUploadImage(event, anchorEl) {
  if (event && typeof event.preventDefault === "function") {
    event.preventDefault();
  }
  const path = anchorEl && typeof anchorEl.getAttribute === "function"
    ? anchorEl.getAttribute("data-protected-upload")
    : "";
  if (!path || typeof ApiClient === "undefined" || typeof ApiClient.openProtectedImage !== "function") {
    return Promise.resolve(false);
  }
  if (pendingProtectedImagePaths.has(path)) {
    return Promise.resolve(false);
  }
  pendingProtectedImagePaths.add(path);
  return ApiClient.openProtectedImage(event, path)
    .then(() => true)
    .catch((err) => {
      const userMessage = typeof ApiClient.getProtectedImageErrorMessage === "function"
        ? ApiClient.getProtectedImageErrorMessage(err)
        : "Unable to load the proof image right now. Please try again later.";
      showToast(userMessage, "error", 4500, `protected-image:${userMessage}`);
      console.error("Failed to open protected proof image:", err);
      return false;
    })
    .finally(() => {
      pendingProtectedImagePaths.delete(path);
    });
}

/**
 * Render a Single Faculty Issue Card
 */
function renderFacultyCard(issue) {
  const user = ApiClient.getUser();
  const safeId = Number.isInteger(Number(issue.id)) && Number(issue.id) > 0 ? Number(issue.id) : 0;

  const canVerify = canFacultyVerifyIssue(issue, user);

  const isFacultyRoom = issue.scope === "FACULTY_ROOM";
  const isLectureCritical = issue.priority === "LECTURE_CRITICAL";

  let cardClasses = "stitch-issue-card";
  if (isLectureCritical) cardClasses += " lecture-critical-card";
  else if (isFacultyRoom) cardClasses += " faculty-private-card";

  // Priority Badge
  let priorityClass = "badge-priority-low";
  let priorityLabel = issue.priority || "LOW";
  if (isLectureCritical) {
    priorityClass = "badge-priority-critical";
    priorityLabel = "🚨 LECTURE-CRITICAL (15m SLA)";
  } else if (issue.priority === "CRITICAL") {
    priorityClass = "badge-priority-critical";
  } else if (issue.priority === "HIGH") {
    priorityClass = "badge-priority-high";
  } else if (issue.priority === "MEDIUM") {
    priorityClass = "badge-priority-medium";
  }

  // Status Badge
  let statusClass = "badge-status-submitted";
  let statusLabel = issue.status || "SUBMITTED";
  if (issue.status === "ASSIGNED") {
    statusClass = "badge-status-assigned";
    statusLabel = "Technician Assigned";
  } else if (issue.status === "IN_PROGRESS") {
    statusClass = "badge-status-in_progress";
    statusLabel = "In Progress";
  } else if (issue.status === "RESOLVED") {
    statusClass = "badge-status-resolved";
    statusLabel = "Resolved • Fix Uploaded";
  } else if (issue.status === "CLOSED") {
    statusClass = "badge-status-closed";
    statusLabel = "Closed";
  } else if (issue.status === "REOPENED") {
    statusClass = "badge-status-reopened";
    statusLabel = "Reopened";
  }

  // Scope Badge
  const scopeBadgeHtml = isFacultyRoom
    ? `<span class="stitch-badge badge-faculty-private">🔒 Staff Room (Private)</span>`
    : `<span class="stitch-badge stitch-badge-dept">🏢 ${escapeHtml(issue.academic_department_name || "Department")}</span>`;

  // Free Slot Banner if present
  let slotHtml = "";
  if (issue.teacher_availability_slot) {
    slotHtml = `
      <div class="teacher-slot-box">
        <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>
        <span><strong>Teacher Access Window:</strong> ${escapeHtml(issue.teacher_availability_slot)}</span>
      </div>
    `;
  }

  // Fix Proof Preview (validate URL strictly & escape resolution_note)
  let proofHtml = "";
  const safeProofUrl = sanitizeUploadImageUrl(issue.resolution_proof_url);
  if (safeProofUrl) {
    const safeHref = escapeHtml(resolveApiAssetUrl(safeProofUrl));
    proofHtml = `
      <div class="stitch-proof-box">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
        <span>
          <strong>Fix Proof:</strong> ${escapeHtml(issue.resolution_note || "Repair completed.")}
          <a class="proof-link-verified" href="${safeHref}" target="_blank" rel="noopener noreferrer" data-protected-upload="${escapeHtml(safeProofUrl)}">View Full Image</a>
        </span>
      </div>
    `;
  } else if (issue.resolution_proof_url) {
    proofHtml = `
      <div class="stitch-proof-box">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
        <span>
          <strong>Fix Proof:</strong> ${escapeHtml(issue.resolution_note || "Repair completed.")}
        </span>
      </div>
    `;
  }

  // Verification Prompt for Authorized Faculty
  let signoffHtml = "";
  if (issue.status === "RESOLVED" && canVerify) {
    signoffHtml = `
      <div class="stitch-verify-action-box verify-box-emerald">
        <div class="u-flex u-items-center u-gap-sm">
          <svg class="ui-icon u-text-emerald" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M12 2l8 4v6c0 5-3.5 8.5-8 10-4.5-1.5-8-5-8-10V6l8-4z"/><path d="m9 12 2 2 4-4"/></svg>
          <span class="verify-box-emerald-text">Technician completed repair. Sign off on work order:</span>
        </div>
        <div class="u-flex u-gap-sm">
          <button class="btn btn-sm btn-success" type="button" data-teacher-action="open-signoff" data-issue-id="${safeId}">
            Approve & Close (5★)
          </button>
          <button class="btn btn-sm btn-danger" type="button" data-teacher-action="open-reopen" data-issue-id="${safeId}">
            Reject & Reopen
          </button>
        </div>
      </div>
    `;
  }

  const createdDate = issue.created_at ? new Date(issue.created_at).toLocaleDateString() : "Recent";
  const ticketIdStr = `#TICKET-${safeId}`;

  return `
    <article class="${cardClasses}" id="issue-card-${safeId}">
      <div class="stitch-card-top-row">
        <div class="stitch-badges-cluster">
          <span class="stitch-badge ${priorityClass}">${escapeHtml(priorityLabel)}</span>
          <span class="stitch-badge ${statusClass}">${escapeHtml(statusLabel)}</span>
          ${scopeBadgeHtml}
          <span class="stitch-ticket-number">${escapeHtml(ticketIdStr)}</span>
        </div>
        <span class="stitch-card-time">${escapeHtml(createdDate)}</span>
      </div>

      <div>
        <h3 class="stitch-card-title">${escapeHtml(issue.title)}</h3>
        <div class="stitch-card-location u-mt-4px">
          <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 10c0 7-9 12-9 12S3 17 3 10a9 9 0 1 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
          <span>${escapeHtml(issue.location_room_or_block)}</span>
        </div>
      </div>

      <p class="stitch-card-desc">${escapeHtml(issue.description || "")}</p>

      ${slotHtml}
      ${proofHtml}
      ${signoffHtml}

      <div class="stitch-card-meta">
        <span class="stitch-meta-chip">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.3 2.3-2-2 2.3-2.3z"/></svg>
          <span>Trade: ${escapeHtml(issue.service_trade || "General")}</span>
        </span>
        <span class="stitch-meta-chip">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
          <span>Reported By: ${escapeHtml(issue.reported_by_name || "Faculty")} (${escapeHtml(issue.reported_by_role || "TEACHER")})</span>
        </span>
        ${issue.assigned_technician_name ? `
          <span class="stitch-meta-chip u-text-accent-blue-semibold">
            <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.65 1.65 0 0 0 .33 1.82l.06.06a2 2 0 1 1-2.83 2.83l-.06-.06a1.65 1.65 0 0 0-1.82-.33 1.65 1.65 0 0 0-1 1.51V21a2 2 0 0 1-4 0v-.09a1.65 1.65 0 0 0-1-1.51 1.65 1.65 0 0 0-1.82.33l-.06.06a2 2 0 1 1-2.83-2.83l.06-.06a1.65 1.65 0 0 0 .33-1.82 1.65 1.65 0 0 0-1.51-1H3a2 2 0 0 1 0-4h.09a1.65 1.65 0 0 0 1.51-1 1.65 1.65 0 0 0-.33-1.82l-.06-.06a2 2 0 1 1 2.83-2.83l.06.06a1.65 1.65 0 0 0 1.82.33H9a1.65 1.65 0 0 0 1-1.51V3a2 2 0 0 1 4 0v.09a1.65 1.65 0 0 0 1 1.51 1.65 1.65 0 0 0 1.82-.33l.06-.06a2 2 0 1 1 2.83 2.83l-.06.06a1.65 1.65 0 0 0-.33 1.82V9c.26.6.77 1 1.51 1H21a2 2 0 0 1 0 4h-.09c-.74 0-1.25.4-1.51 1z"/></svg>
            <span>Tech: ${escapeHtml(issue.assigned_technician_name)}</span>
          </span>` : ""}
      </div>

      <div class="stitch-card-footer">
        <button class="comments-trigger-btn" type="button" data-collab-action="open-discussion" data-issue-id="${safeId}">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
          <span>Comments (<span data-comment-count-for="${safeId}">${Array.isArray(issue.comments) ? issue.comments.length : 0}</span>)</span>
        </button>
      </div>
    </article>
  `;
}

/**
 * Render Classroom & Lab Repair Sign-Off Subsection
 * Scoped strictly to issues authorized for current faculty member to verify
 */
function renderSignOffSection() {
  const container = document.getElementById("signOffContainer");
  if (!container) return;

  const user = ApiClient.getUser();

  const resolvedIssues = allLoadedIssues.filter(i => {
    if (i.status !== "RESOLVED") return false;
    return canFacultyVerifyIssue(i, user);
  });

  if (resolvedIssues.length === 0) {
    container.innerHTML = `
      <div class="signoff-empty-box">
        <svg class="ui-icon signoff-empty-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/></svg>
        <span>Zero work orders awaiting faculty sign-off. All classroom repairs are up to date.</span>
      </div>
    `;
    return;
  }

  container.innerHTML = resolvedIssues.map(issue => {
    const safeId = Number.isInteger(Number(issue.id)) && Number(issue.id) > 0 ? Number(issue.id) : 0;
    const safeProofUrl = sanitizeUploadImageUrl(issue.resolution_proof_url);
    const proofLinkHtml = safeProofUrl
      ? `<a class="proof-link-accent" href="${escapeHtml(resolveApiAssetUrl(safeProofUrl))}" target="_blank" rel="noopener noreferrer" data-protected-upload="${escapeHtml(safeProofUrl)}">Inspect Photo</a>`
      : "";
    return `
    <div class="stitch-signoff-card" id="signoff-card-${safeId}">
      <div class="u-flex u-justify-between u-items-start u-flex-wrap u-gap-sm">
        <div>
          <span class="stitch-badge stitch-badge-emerald-bold">
            Work Order Awaiting Faculty Sign-Off
          </span>
          <h4 class="signoff-card-title">
            #${safeId}: ${escapeHtml(issue.title)}
          </h4>
          <span class="u-text-080 u-text-secondary">
            📍 ${escapeHtml(issue.location_room_or_block)} • Reported By: ${escapeHtml(issue.reported_by_name)}
          </span>
        </div>
        <span class="stitch-badge stitch-badge-surface">SLA Completed</span>
      </div>

      <div class="signoff-proof-preview">
        <div class="signoff-proof-thumb">
          <svg class="ui-icon ui-icon-lg" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
        </div>
        <div class="u-flex-1">
          <span class="signoff-proof-title">
            Technician Resolution Proof
          </span>
          <p class="modal-subtitle">
            ${escapeHtml(issue.resolution_note || "Work order marked completed.")}
            ${proofLinkHtml}
          </p>
        </div>
      </div>

      <div class="signoff-actions-row">
        <button class="btn btn-outline btn-sm u-text-danger-dark" type="button" data-teacher-action="open-reopen" data-issue-id="${safeId}">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><line x1="18" y1="6" x2="6" y2="18"/><line x1="6" y1="6" x2="18" y2="18"/></svg>
          <span>Request Rework / Reopen</span>
        </button>
        <button class="btn btn-success btn-sm" type="button" data-teacher-action="open-signoff" data-issue-id="${safeId}">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/></svg>
          <span>Approve & Close Ticket</span>
        </button>
      </div>
    </div>
  `;
  }).join("");
}

/**
 * Render Right Sidebar Private Faculty Quarters Panel
 * Strictly restricted to faculty member's department
 */
function renderPrivateQuartersPanel() {
  const container = document.getElementById("facultyRoomListContainer");
  if (!container) return;

  const user = ApiClient.getUser();
  const userDeptId = user ? user.academic_department_id : null;
  const isAdmin = user && user.role === "ADMIN";

  const facultyRoomIssues = allLoadedIssues.filter(i => {
    if (i.scope !== "FACULTY_ROOM") return false;
    if (isAdmin) return true;
    return Boolean(userDeptId && i.academic_department_id === userDeptId);
  });

  if (facultyRoomIssues.length === 0) {
    container.innerHTML = `
      <div class="quarters-empty-box">
        No active private faculty room tickets logged.
      </div>
    `;
    return;
  }

  container.innerHTML = facultyRoomIssues.slice(0, 3).map(iss => {
    const safeIssId = Number.isInteger(Number(iss.id)) && Number(iss.id) > 0 ? Number(iss.id) : 0;
    const safeStatusSlug = String(iss.status || "").toLowerCase().replace(/[^a-z0-9_-]/g, "");
    return `
    <div class="quarters-item-card">
      <div class="u-flex u-justify-between u-items-center">
        <span class="u-text-075 u-font-bold u-text-secondary">#TICKET-${safeIssId}</span>
        <span class="stitch-badge badge-status-${safeStatusSlug}">${escapeHtml(iss.status)}</span>
      </div>
      <span class="u-text-085 u-font-bold u-text-primary">${escapeHtml(iss.title)}</span>
      <span class="u-text-075 u-text-secondary">📍 ${escapeHtml(iss.location_room_or_block)}</span>
    </div>
  `;
  }).join("");
}

/**
 * Form Submission: Lecture-Critical Emergency (15m SLA)
 * Replaced native alert with accessible inline feedback and duplicate-prevention
 */
async function handleLectureCriticalSubmit(e) {
  e.preventDefault();
  clearModalFeedback("lcModalFeedback");

  const titleEl = document.getElementById("lcTitle");
  const descEl = document.getElementById("lcDesc");
  const deptEl = document.getElementById("lcDept");
  const locEl = document.getElementById("lcLocation");
  const tradeEl = document.getElementById("lcTrade");

  const title = titleEl ? titleEl.value.trim() : "";
  const description = descEl ? descEl.value.trim() : "";
  const deptId = deptEl ? parseInt(deptEl.value) : NaN;
  const location = locEl ? locEl.value.trim() : "";
  const trade = tradeEl ? tradeEl.value : "";

  if (!title || !description || !location || isNaN(deptId)) {
    showModalFeedback("lcModalFeedback", "Please fill in all required fields before triggering dispatch.", "error");
    if (!title && titleEl) titleEl.focus();
    else if (!location && locEl) locEl.focus();
    else if (!description && descEl) descEl.focus();
    return;
  }

  const submitBtn = document.getElementById("lcSubmitBtn");
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.dataset.originalHtml = submitBtn.innerHTML;
    submitBtn.innerHTML = `
      <svg class="ui-icon icon-spin-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
      <span>Dispatching 15m Alert...</span>
    `;
  }

  try {
    await ApiClient.createIssue({
      title,
      description,
      academic_department_id: deptId,
      service_trade: trade,
      priority: "LECTURE_CRITICAL",
      location_room_or_block: location,
      scope: "DEPARTMENT_ONLY"
    });

    closeLectureCriticalModal();
    document.getElementById("lectureCriticalForm").reset();
    await loadAllDashboardData();
    showToast("🚨 Urgent Lecture-Critical alert dispatched to duty technician! 15-minute response SLA active.", "success", 5000);
  } catch (err) {
    showModalFeedback("lcModalFeedback", "Failed to submit alert: " + err.message, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = submitBtn.dataset.originalHtml;
    }
  }
}

/**
 * Form Submission: Private Faculty Room Maintenance
 * Replaced native alert with accessible inline feedback and duplicate-prevention
 */
async function handleFacultyRoomSubmit(e) {
  e.preventDefault();
  clearModalFeedback("frModalFeedback");

  const titleEl = document.getElementById("frTitle");
  const descEl = document.getElementById("frDesc");
  const deptEl = document.getElementById("frDept");
  const locEl = document.getElementById("frLocation");
  const slotEl = document.getElementById("frSlot");
  const tradeEl = document.getElementById("frTrade");

  const title = titleEl ? titleEl.value.trim() : "";
  const description = descEl ? descEl.value.trim() : "";
  const deptId = deptEl ? parseInt(deptEl.value) : NaN;
  const location = locEl ? locEl.value.trim() : "";
  const slot = slotEl ? slotEl.value.trim() : "";
  const trade = tradeEl ? tradeEl.value : "";

  if (!title || !description || !location || isNaN(deptId)) {
    showModalFeedback("frModalFeedback", "Please fill in all required fields before filing request.", "error");
    if (!title && titleEl) titleEl.focus();
    else if (!location && locEl) locEl.focus();
    else if (!description && descEl) descEl.focus();
    return;
  }

  const submitBtn = document.getElementById("frSubmitBtn");
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.dataset.originalHtml = submitBtn.innerHTML;
    submitBtn.innerHTML = `
      <svg class="ui-icon icon-spin-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
      <span>Filing Private Ticket...</span>
    `;
  }

  try {
    await ApiClient.createIssue({
      title,
      description,
      academic_department_id: deptId,
      service_trade: trade,
      priority: "MEDIUM",
      location_room_or_block: location,
      teacher_availability_slot: slot,
      scope: "FACULTY_ROOM"
    });

    closeFacultyRoomModal();
    document.getElementById("facultyRoomForm").reset();
    await loadAllDashboardData();
    showToast("☕ Private faculty ticket created! Guaranteed hidden from student feeds.", "success", 5000);
  } catch (err) {
    showModalFeedback("frModalFeedback", "Failed to submit faculty room issue: " + err.message, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = submitBtn.dataset.originalHtml;
    }
  }
}

/**
 * Verification & Sign-Off Modals
 * Replaced native alerts with accessible feedback and loading states
 */
function openSignOffModal(issueId) {
  activeSignOffIssueId = issueId;
  lastFocusedElement = document.activeElement;
  clearModalFeedback("verifyModalFeedback");

  const modal = document.getElementById("verifyModal");
  if (modal) {
    modal.classList.add("open");
    document.body.style.overflow = "hidden";
    const ratingEl = document.getElementById("verifyRating");
    if (ratingEl) ratingEl.focus();
  }
}

function closeVerifyModal() {
  activeSignOffIssueId = null;
  clearModalFeedback("verifyModalFeedback");

  const modal = document.getElementById("verifyModal");
  if (modal) {
    modal.classList.remove("open");
    document.body.style.overflow = "";
  }
  if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
    lastFocusedElement.focus();
  }
}

async function submitTeacherVerification() {
  if (!activeSignOffIssueId) return;
  clearModalFeedback("verifyModalFeedback");

  const ratingEl = document.getElementById("verifyRating");
  const commentEl = document.getElementById("verifyComment");
  const rating = ratingEl ? parseInt(ratingEl.value) : 5;
  const comment = commentEl ? commentEl.value.trim() : "Faculty approved and closed.";

  const submitBtn = document.getElementById("verifySubmitBtn");
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.dataset.originalHtml = submitBtn.innerHTML;
    submitBtn.innerHTML = `
      <svg class="ui-icon icon-spin-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
      <span>Signing Off...</span>
    `;
  }

  try {
    await ApiClient.verifyIssue(activeSignOffIssueId, "ACCEPT", rating, comment);
    closeVerifyModal();
    await loadAllDashboardData();
    showToast("Work order signed off and closed successfully!", "success", 4000);
  } catch (e) {
    showModalFeedback("verifyModalFeedback", "Sign-off failed: " + e.message, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = submitBtn.dataset.originalHtml;
    }
  }
}

/**
 * Work Order Rework / Reopen Modal
 * Replaces native browser prompt dialog with an accessible, styled modal
 */
function openReopenModal(issueId) {
  activeReopenIssueId = issueId;
  lastFocusedElement = document.activeElement;
  clearModalFeedback("reopenModalFeedback");

  const reasonEl = document.getElementById("reopenReason");
  if (reasonEl) reasonEl.value = "";

  const modal = document.getElementById("reopenModal");
  if (modal) {
    modal.classList.add("open");
    document.body.style.overflow = "hidden";
    if (reasonEl) reasonEl.focus();
  }
}

function closeReopenModal() {
  activeReopenIssueId = null;
  clearModalFeedback("reopenModalFeedback");

  const modal = document.getElementById("reopenModal");
  if (modal) {
    modal.classList.remove("open");
    document.body.style.overflow = "";
  }
  if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
    lastFocusedElement.focus();
  }
}

async function handleReopenSubmit(e) {
  e.preventDefault();
  if (!activeReopenIssueId) return;
  clearModalFeedback("reopenModalFeedback");

  const reasonEl = document.getElementById("reopenReason");
  const reason = reasonEl ? reasonEl.value.trim() : "";

  if (!reason) {
    showModalFeedback("reopenModalFeedback", "Please provide specific rework instructions so technicians know what to address.", "error");
    if (reasonEl) reasonEl.focus();
    return;
  }

  const submitBtn = document.getElementById("reopenSubmitBtn");
  if (submitBtn) {
    submitBtn.disabled = true;
    submitBtn.dataset.originalHtml = submitBtn.innerHTML;
    submitBtn.innerHTML = `
      <svg class="ui-icon icon-spin-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><polyline points="23 4 23 10 17 10"/><polyline points="1 20 1 14 7 14"/><path d="M3.51 9a9 9 0 0 1 14.85-3.36L23 10M1 14l4.64 4.36A9 9 0 0 0 20.49 15"/></svg>
      <span>Reopening Ticket...</span>
    `;
  }

  try {
    await ApiClient.verifyIssue(activeReopenIssueId, "REOPEN", null, reason);
    closeReopenModal();
    await loadAllDashboardData();
    showToast("Ticket reopened and flagged for maintenance rework.", "info", 4500);
  } catch (e) {
    showModalFeedback("reopenModalFeedback", "Reopen failed: " + e.message, "error");
  } finally {
    if (submitBtn) {
      submitBtn.disabled = false;
      submitBtn.innerHTML = submitBtn.dataset.originalHtml;
    }
  }
}

// Backward compatibility alias for any existing trigger button
function reopenIssue(issueId) {
  openReopenModal(issueId);
}

/**
 * Setup Navigation Tabs (Top Header Bar)
 */
function setupNavigationTabs() {
  const tabDashboard = document.getElementById("tabFacultyDashboard");
  const tabDept = document.getElementById("tabDept");
  const tabFacultyRoom = document.getElementById("tabFacultyRoom");
  const tabCampus = document.getElementById("tabCampus");
  const tabSignOff = document.getElementById("tabSignOffNav");

  const tabs = [
    { btn: tabDashboard, scope: "ALL" },
    { btn: tabDept, scope: "DEPARTMENT_ONLY" },
    { btn: tabFacultyRoom, scope: "FACULTY_ROOM" },
    { btn: tabCampus, scope: "CAMPUS_WIDE" },
    { btn: tabSignOff, scope: "SIGNOFF" }
  ];

  tabs.forEach(({ btn, scope }) => {
    if (!btn) return;
    btn.addEventListener("click", () => {
      tabs.forEach(t => { if (t.btn) t.btn.classList.toggle("active", t.scope === scope); });

      if (scope === "SIGNOFF") {
        const sec = document.getElementById("verificationSection");
        if (sec) {
          sec.scrollIntoView({ behavior: "smooth", block: "start" });
          sec.style.outline = "2px solid #10b981";
          setTimeout(() => { sec.style.outline = "none"; }, 2500);
        }
      } else {
        currentTeacherScope = scope;
        syncFilterPills(scope);
        renderTeacherQueue();
      }
    });
  });

  // KPI card clicks
  const kpiMyReq = document.getElementById("kpiCardMyRequests");
  if (kpiMyReq) {
    kpiMyReq.addEventListener("click", () => {
      const search = document.getElementById("searchTeacherInput");
      const user = ApiClient.getUser();
      if (search && user) {
        search.value = user.full_name || "";
        renderTeacherQueue();
      }
    });
  }

  const kpiRes = document.getElementById("kpiCardResolved");
  if (kpiRes && tabSignOff) {
    kpiRes.addEventListener("click", () => tabSignOff.click());
  }
}

/**
 * Setup Queue Filter Pills Bar
 */
function setupFilterPills() {
  const pillAll = document.getElementById("pillAllRequests");
  const pillClassrooms = document.getElementById("pillClassrooms");
  const pillFacultyRoom = document.getElementById("pillFacultyRoom");
  const pillCampusWide = document.getElementById("pillCampusWide");

  const pills = [
    { btn: pillAll, scope: "ALL" },
    { btn: pillClassrooms, scope: "DEPARTMENT_ONLY" },
    { btn: pillFacultyRoom, scope: "FACULTY_ROOM" },
    { btn: pillCampusWide, scope: "CAMPUS_WIDE" }
  ];

  pills.forEach(({ btn, scope }) => {
    if (!btn) return;
    btn.addEventListener("click", () => {
      pills.forEach(p => { if (p.btn) p.btn.classList.toggle("active", p.scope === scope); });
      currentTeacherScope = scope;
      renderTeacherQueue();
    });
  });
}

function syncFilterPills(scope) {
  const pills = [
    { id: "pillAllRequests", scope: "ALL" },
    { id: "pillClassrooms", scope: "DEPARTMENT_ONLY" },
    { id: "pillFacultyRoom", scope: "FACULTY_ROOM" },
    { id: "pillCampusWide", scope: "CAMPUS_WIDE" }
  ];
  pills.forEach(({ id, scope: s }) => {
    const el = document.getElementById(id);
    if (el) el.classList.toggle("active", s === scope);
  });
}

/**
 * Setup Search & Filter Toolbar
 */
function setupSearchAndFilters() {
  const searchInput = document.getElementById("searchTeacherInput");
  const prioritySelect = document.getElementById("filterTeacherPriority");
  const resetBtn = document.getElementById("resetTeacherFiltersBtn");

  if (searchInput) {
    searchInput.addEventListener("input", debounce(() => {
      renderTeacherQueue();
    }, 200));
  }

  if (prioritySelect) {
    prioritySelect.addEventListener("change", () => {
      renderTeacherQueue();
    });
  }

  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      if (searchInput) searchInput.value = "";
      if (prioritySelect) prioritySelect.value = "ALL";
      currentTeacherScope = "ALL";
      syncFilterPills("ALL");
      renderTeacherQueue();
    });
  }
}

/**
 * Keyboard & Focus Modal Accessibility
 */
function setupModalAccessibility() {
  document.addEventListener("keydown", (e) => {
    if (e.key === "Escape") {
      const reopenModal = document.getElementById("reopenModal");
      if (reopenModal && reopenModal.classList.contains("open")) {
        closeReopenModal();
        return;
      }

      const verifyModal = document.getElementById("verifyModal");
      if (verifyModal && verifyModal.classList.contains("open")) {
        closeVerifyModal();
        return;
      }

      const lcModal = document.getElementById("lectureCriticalModal");
      if (lcModal && lcModal.classList.contains("open")) {
        closeLectureCriticalModal();
        return;
      }

      const frModal = document.getElementById("facultyRoomModal");
      if (frModal && frModal.classList.contains("open")) {
        closeFacultyRoomModal();
        return;
      }
    }
  });
}

/**
 * Modal Open & Close Helpers
 */
function openLectureCriticalModal() {
  lastFocusedElement = document.activeElement;
  clearModalFeedback("lcModalFeedback");
  const modal = document.getElementById("lectureCriticalModal");
  if (modal) {
    modal.classList.add("open");
    document.body.style.overflow = "hidden";
    const titleEl = document.getElementById("lcTitle");
    if (titleEl) titleEl.focus();
  }
}

function closeLectureCriticalModal() {
  clearModalFeedback("lcModalFeedback");
  const modal = document.getElementById("lectureCriticalModal");
  if (modal) {
    modal.classList.remove("open");
    document.body.style.overflow = "";
  }
  if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
    lastFocusedElement.focus();
  }
}

function openFacultyRoomModal() {
  lastFocusedElement = document.activeElement;
  clearModalFeedback("frModalFeedback");
  const modal = document.getElementById("facultyRoomModal");
  if (modal) {
    modal.classList.add("open");
    document.body.style.overflow = "hidden";
    const titleEl = document.getElementById("frTitle");
    if (titleEl) titleEl.focus();
  }
}

function closeFacultyRoomModal() {
  clearModalFeedback("frModalFeedback");
  const modal = document.getElementById("facultyRoomModal");
  if (modal) {
    modal.classList.remove("open");
    document.body.style.overflow = "";
  }
  if (lastFocusedElement && typeof lastFocusedElement.focus === "function") {
    lastFocusedElement.focus();
  }
}

/**
 * Toast & Feedback Banner Utilities
 */
function showToast(message, type = "success", duration = 4000, dedupeKey = "") {
  if (typeof ApiClient !== "undefined" && typeof ApiClient.showToast === "function") {
    return ApiClient.showToast(message, type, duration, dedupeKey);
  }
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

function showModalFeedback(elementId, message, type = "error") {
  const el = document.getElementById(elementId);
  if (!el) return;
  el.className = `modal-feedback-banner ${type}`;
  const iconSvg = type === "error"
    ? '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>'
    : '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/>';
  el.innerHTML = `
    <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconSvg}</svg>
    <span>${escapeHtml(message)}</span>
  `;
  el.style.display = "flex";
}

function clearModalFeedback(elementId) {
  const el = document.getElementById(elementId);
  if (!el) return;
  el.style.display = "none";
  el.textContent = "";
}

// Utility: Escape HTML
function escapeHtml(text) {
  if (text === null || text === undefined || text === "") return "";
  return String(text)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#039;");
}

// Utility: Debounce
function debounce(fn, delay) {
  let timer = null;
  return function (...args) {
    clearTimeout(timer);
    timer = setTimeout(() => fn.apply(this, args), delay);
  };
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = {
    canFacultyVerifyIssue,
    renderFacultyCard,
    renderHODConsoleIfApplicable,
    renderSignOffSection,
    renderPrivateQuartersPanel,
    renderLectureDisruptionBanner,
    loadDepartmentsDropdown,
    sanitizeUploadImageUrl,
    openProtectedUploadImage,
    escapeHtml,
    setupTeacherControls,
    handleTeacherDelegatedClick,
    setLoadedIssuesForTest: (issues) => {
      allLoadedIssues = Array.isArray(issues) ? issues : [];
    },
  };
}
