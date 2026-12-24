/**
 * CampusFix Student Dashboard Controller
 * Aligned with Google Stitch "Civic Collegiate" Design System
 */

// In-Memory State
let allLoadedIssues = [];
let allLoadedSuggestions = [];
let currentTab = "all"; // "all" | "my_dept" | "campus_wide" | "my_reports" | "suggestions"
let currentScopeView = "ALL";
let activeVerifyIssueId = null;

let studentControlsBound = false;

function handleStudentDelegatedClick(event) {
  const target = event && event.target;
  if (!target || typeof target.closest !== "function") return;

  const uploadLink = target.closest("[data-protected-upload]");
  if (uploadLink) {
    openProtectedUploadImage(event, uploadLink);
    return;
  }

  const actionEl = target.closest("[data-student-action]");
  if (!actionEl) return;

  const action = actionEl.getAttribute("data-student-action");
  const issueId = Number(actionEl.getAttribute("data-issue-id"));
  const suggId = Number(actionEl.getAttribute("data-sugg-id"));

  switch (action) {
    case "dismiss-broadcast": {
      const banner = document.getElementById("broadcastBanner");
      if (banner) banner.style.display = "none";
      break;
    }
    case "open-report-modal":
      openReportModal();
      break;
    case "close-report-modal":
      closeReportModal();
      break;
    case "open-suggestion-modal":
      openSuggestionModal();
      break;
    case "close-suggestion-modal":
      closeSuggestionModal();
      break;
    case "close-verify-modal":
      closeVerifyModal();
      break;
    case "submit-verification":
      submitVerification();
      break;
    case "open-verify":
      if (Number.isInteger(issueId) && issueId > 0) openVerifyModal(issueId);
      break;
    case "reopen-issue":
      if (Number.isInteger(issueId) && issueId > 0) reopenIssue(issueId);
      break;
    case "toggle-upvote":
      if (Number.isInteger(issueId) && issueId > 0) handleUpvote(issueId, event);
      break;
    case "toggle-suggestion-upvote":
      if (Number.isInteger(suggId) && suggId > 0) handleSuggestionUpvote(suggId);
      break;
    default:
      break;
  }
}

function setupStudentControls() {
  if (typeof document === "undefined" || studentControlsBound) return;
  studentControlsBound = true;

  document.addEventListener("click", handleStudentDelegatedClick);

  const reportForm = document.getElementById("reportIssueForm");
  if (reportForm) {
    reportForm.addEventListener("submit", handleCreateIssue);
  }
  const suggestionForm = document.getElementById("suggestionForm");
  if (suggestionForm) {
    suggestionForm.addEventListener("submit", handleCreateSuggestion);
  }
}

if (typeof document !== "undefined") {
  document.addEventListener("DOMContentLoaded", async () => {
    // 1. Authenticate & Setup Header
    setupDashboardHeader();
    if (typeof ApiClient.verifySession === "function" && !(await ApiClient.verifySession())) return;
    setupStudentGreeting();
    setupStudentControls();

    // 2. Load Static Dropdowns & Broadcasts
    await loadBroadcastNotice();
    await loadDepartmentsDropdown();

    // 3. Load Real Data from APIs
    await loadAllDashboardData();

    // 4. Bind Search, Filters & Navigation
    setupNavigationTabs();
    setupSearchAndFilters();
    setupDuplicateDetection();
  });
}

/**
 * Configure student-specific welcome greeting & subtitles
 */
function setupStudentGreeting() {
  const user = ApiClient.getUser();
  if (!user) return;

  const firstName = user.full_name ? user.full_name.split(" ")[0] : "Student";
  const deptName = user.academic_department_name || "Academic Department";

  const welcomeEl = document.getElementById("welcomeStudentName");
  if (welcomeEl) welcomeEl.textContent = firstName;

  const subtitleEl = document.getElementById("studentDeptSubtitle");
  if (subtitleEl) subtitleEl.textContent = `${deptName} | Student Portal`;

  const deptHeaderEl = document.getElementById("deptHeaderName");
  if (deptHeaderEl) deptHeaderEl.textContent = deptName;
}

/**
 * Load Broadcast Notice Banner via API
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
 * Populate Department Select in Report Modal
 */
async function loadDepartmentsDropdown() {
  const select = document.getElementById("issueDepartment");
  const user = ApiClient.getUser();
  if (!select) return;

  try {
    const depts = await ApiClient.getDepartments();
    select.innerHTML = depts.map(d => {
      const safeDeptId = Number.isFinite(Number(d.id)) ? Number(d.id) : "";
      const isSelected = user && d.id === user.academic_department_id ? "selected" : "";
      return `<option value="${escapeHtml(safeDeptId)}" ${isSelected}>${escapeHtml(d.name)} (${escapeHtml(d.code)})</option>`;
    }).join("");
  } catch (e) {
    console.error("Failed to load departments dropdown:", e);
  }
}

/**
 * Fetch All Issues and Suggestions, Calculate Real KPIs, and Render Feeds
 */
async function loadAllDashboardData() {
  try {
    const [issues, suggestions] = await Promise.all([
      ApiClient.getIssues({ scope_view: "ALL" }),
      ApiClient.getSuggestions ? ApiClient.getSuggestions().catch(() => []) : Promise.resolve([])
    ]);

    allLoadedIssues = Array.isArray(issues) ? issues : [];
    allLoadedSuggestions = Array.isArray(suggestions) ? suggestions : [];

    // Calculate Real KPI Metrics
    calculateAndRenderKPIs();

    // Render Feeds
    renderFeeds();

    // Render Suggestions Panel
    renderSuggestionsPanel();

    // Render Live Analytics, Activity & Notification Popover
    renderStudentAnalytics();
    if (typeof window !== "undefined" && window.CampusFixCollab && typeof window.CampusFixCollab.refreshNotifications === "function") {
      window.CampusFixCollab.refreshNotifications(false);
    }

  } catch (err) {
    console.error("Failed to load dashboard data:", err);
    const deptContainer = document.getElementById("deptIssuesContainer");
    if (deptContainer) {
      deptContainer.innerHTML = `<div class="badge badge-sla-breached feed-error-banner">Failed to load issues: ${escapeHtml(err && err.message ? err.message : "Unknown error")}</div>`;
    }
  }
}

function getStudentUserId(user) {
  if (!user || typeof user !== "object") return null;
  if (user.user_id !== undefined && user.user_id !== null) return user.user_id;
  if (user.id !== undefined && user.id !== null) return user.id;
  return null;
}

/**
 * Strictly Calculate Metric KPI Summary Cards using Real API Data
 */
function calculateAndRenderKPIs() {
  const user = ApiClient.getUser();
  const userId = getStudentUserId(user);

  // 1. My Reported Issues
  const myIssues = allLoadedIssues.filter(i => userId && i.reported_by_user_id === userId);
  const myUnderReview = myIssues.filter(i => i.status === "SUBMITTED").length;
  const myActive = myIssues.filter(i => i.status !== "CLOSED" && i.status !== "RESOLVED").length;

  const kpiMyIssuesEl = document.getElementById("kpiMyIssuesCount");
  if (kpiMyIssuesEl) kpiMyIssuesEl.textContent = myIssues.length;

  const kpiMyIssuesSub = document.getElementById("kpiMyIssuesSubtext");
  if (kpiMyIssuesSub) kpiMyIssuesSub.textContent = `${myUnderReview} Under Review`;

  const kpiMyIssuesBadge = document.getElementById("kpiMyIssuesBadge");
  if (kpiMyIssuesBadge) kpiMyIssuesBadge.textContent = `${myActive} Active`;

  // 2. In Progress Issues (Assigned or In Progress)
  const inProgressIssues = allLoadedIssues.filter(i => i.status === "IN_PROGRESS" || i.status === "ASSIGNED");
  const kpiInProgressEl = document.getElementById("kpiInProgressCount");
  if (kpiInProgressEl) kpiInProgressEl.textContent = inProgressIssues.length;

  const kpiInProgressSub = document.getElementById("kpiInProgressSubtext");
  if (kpiInProgressSub) kpiInProgressSub.textContent = `${inProgressIssues.length} Assigned Technicians`;

  // 3. Resolved Issues
  const resolvedIssues = allLoadedIssues.filter(i => i.status === "RESOLVED" || i.status === "CLOSED");
  const awaitingVerify = allLoadedIssues.filter(i => i.status === "RESOLVED" && userId && i.reported_by_user_id === userId).length;

  const kpiResolvedEl = document.getElementById("kpiResolvedCount");
  if (kpiResolvedEl) kpiResolvedEl.textContent = resolvedIssues.length;

  const kpiResolvedSub = document.getElementById("kpiResolvedSubtext");
  if (kpiResolvedSub) {
    kpiResolvedSub.textContent = awaitingVerify > 0 ? `${awaitingVerify} Awaiting Verification` : "Fixes Completed";
  }

  // 4. Suggestions Count
  const approvedSuggestions = allLoadedSuggestions.filter(s => s.status === "APPROVED").length;
  const kpiSuggestionsEl = document.getElementById("kpiSuggestionsCount");
  if (kpiSuggestionsEl) kpiSuggestionsEl.textContent = allLoadedSuggestions.length;

  const kpiSuggestionsSub = document.getElementById("kpiSuggestionsSubtext");
  if (kpiSuggestionsSub) kpiSuggestionsSub.textContent = `${approvedSuggestions} Senate Approved`;
}

/**
 * Filter and Render Department & Campus Common Feeds
 */
function renderFeeds() {
  const user = ApiClient.getUser();
  const userDeptId = user ? user.academic_department_id : null;
  const userId = getStudentUserId(user);

  const searchInput = document.getElementById("searchIssuesInput");
  const searchTerm = searchInput ? searchInput.value.trim().toLowerCase() : "";

  const prioritySelect = document.getElementById("filterPriority");
  const selectedPriority = prioritySelect ? prioritySelect.value : "ALL";

  const scopeSelect = document.getElementById("filterScope");
  const selectedScope = scopeSelect ? scopeSelect.value : "ALL";

  // Filter Issues
  let filtered = allLoadedIssues.filter(issue => {
    // Priority Filter
    if (selectedPriority !== "ALL" && issue.priority !== selectedPriority) {
      return false;
    }

    // Scope Select Filter
    if (selectedScope === "DEPARTMENT_ONLY" && issue.scope !== "DEPARTMENT_ONLY") {
      return false;
    }
    if (selectedScope === "CAMPUS_WIDE" && issue.scope !== "CAMPUS_WIDE") {
      return false;
    }
    if (selectedScope === "MY_REPORTS" && (!userId || issue.reported_by_user_id !== userId)) {
      return false;
    }

    // Search Query
    if (searchTerm) {
      const titleMatch = (issue.title || "").toLowerCase().includes(searchTerm);
      const descMatch = (issue.description || "").toLowerCase().includes(searchTerm);
      const locMatch = (issue.location_room_or_block || "").toLowerCase().includes(searchTerm);
      const tradeMatch = (issue.service_trade || "").toLowerCase().includes(searchTerm);
      if (!titleMatch && !descMatch && !locMatch && !tradeMatch) return false;
    }

    return true;
  });

  // Split into Department, Campus, and My Reports
  const deptIssues = filtered.filter(i => i.scope === "DEPARTMENT_ONLY" || (userDeptId && i.academic_department_id === userDeptId));
  const campusIssues = filtered.filter(i => i.scope === "CAMPUS_WIDE");
  const myIssues = filtered.filter(i => userId && i.reported_by_user_id === userId);

  // Section Visibility Based on Current Tab
  const deptSection = document.getElementById("deptSection");
  const campusSection = document.getElementById("campusSection");
  const myReportsSection = document.getElementById("myReportsSection");

  if (currentTab === "my_dept") {
    if (deptSection) deptSection.style.display = "block";
    if (campusSection) campusSection.style.display = "none";
    if (myReportsSection) myReportsSection.style.display = "none";
  } else if (currentTab === "campus_wide") {
    if (deptSection) deptSection.style.display = "none";
    if (campusSection) campusSection.style.display = "block";
    if (myReportsSection) myReportsSection.style.display = "none";
  } else if (currentTab === "my_reports") {
    if (deptSection) deptSection.style.display = "none";
    if (campusSection) campusSection.style.display = "none";
    if (myReportsSection) myReportsSection.style.display = "block";
  } else {
    // All
    if (deptSection) deptSection.style.display = "block";
    if (campusSection) campusSection.style.display = "block";
    if (myReportsSection) myReportsSection.style.display = "none";
  }

  // Update Section Badges
  const deptBadge = document.getElementById("deptActiveCountBadge");
  if (deptBadge) deptBadge.textContent = `${deptIssues.length} in Department`;

  const campusBadge = document.getElementById("campusActiveCountBadge");
  if (campusBadge) campusBadge.textContent = `${campusIssues.length} Public Tickets`;

  const myReportsBadge = document.getElementById("myReportsCountBadge");
  if (myReportsBadge) myReportsBadge.textContent = `${myIssues.length} Reported`;

  // Render Department Container
  const deptContainer = document.getElementById("deptIssuesContainer");
  if (deptContainer) {
    if (deptIssues.length === 0) {
      deptContainer.innerHTML = renderEmptyState("🏢 No department complaints found matching your filters.");
    } else {
      deptContainer.innerHTML = deptIssues.map(renderStitchIssueCard).join("");
    }
  }

  // Render Campus Container
  const campusContainer = document.getElementById("campusIssuesContainer");
  if (campusContainer) {
    if (campusIssues.length === 0) {
      campusContainer.innerHTML = renderEmptyState("🌐 No common campus issues found matching your filters.");
    } else {
      campusContainer.innerHTML = campusIssues.map(renderStitchIssueCard).join("");
    }
  }

  // Render My Reports Container
  const myReportsContainer = document.getElementById("myReportsIssuesContainer");
  if (myReportsContainer) {
    if (myIssues.length === 0) {
      myReportsContainer.innerHTML = renderEmptyState("👤 You have not submitted any complaints yet. Use '+ Report an Issue' to file a request.");
    } else {
      myReportsContainer.innerHTML = myIssues.map(renderStitchIssueCard).join("");
    }
  }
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

function showToast(message, type = "info", duration = 4000, dedupeKey = "") {
  if (typeof ApiClient !== "undefined" && typeof ApiClient.showToast === "function") {
    return ApiClient.showToast(message, type, duration, dedupeKey);
  }
  return null;
}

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
 * Render a Single Issue Card matching Google Stitch Civic Collegiate Design
 */
function renderIssueTimeline(status) {
  const normalized = String(status || "SUBMITTED").toUpperCase();
  const steps = [
    { key: "SUBMITTED", label: "Submitted" },
    { key: "ASSIGNED", label: "Assigned" },
    { key: "IN_PROGRESS", label: "In Progress" },
    { key: "RESOLVED", label: "Resolved" },
    { key: "CLOSED", label: "Closed" },
  ];
  const order = { SUBMITTED: 0, ASSIGNED: 1, IN_PROGRESS: 2, RESOLVED: 3, CLOSED: 4 };
  const isReopened = normalized === "REOPENED";
  const currentIdx = isReopened ? 2 : (Object.prototype.hasOwnProperty.call(order, normalized) ? order[normalized] : 0);

  return `
    <div class="issue-timeline" aria-label="Ticket progress">
      ${steps.map((step, idx) => {
        let cls = "";
        if (isReopened && idx === 2) cls = "is-reopened";
        else if (idx < currentIdx || normalized === "CLOSED") cls = "is-done";
        else if (idx === currentIdx) cls = "is-current";
        const label = isReopened && idx === 2 ? "Reopened" : step.label;
        const line = idx < steps.length - 1
          ? `<span class="timeline-line ${idx < currentIdx || normalized === "CLOSED" ? "is-done" : ""}"></span>`
          : "";
        return `
          <span class="timeline-step ${cls}">
            <span class="timeline-dot"></span>
            <span>${escapeHtml(label)}</span>
          </span>${line}
        `;
      }).join("")}
    </div>
  `;
}

function renderStudentAnalytics() {
  const chartEl = document.getElementById("studentStatusChart");
  if (chartEl) {
    const total = allLoadedIssues.length || 0;
    const submitted = allLoadedIssues.filter((i) => i.status === "SUBMITTED").length;
    const active = allLoadedIssues.filter((i) => i.status === "ASSIGNED" || i.status === "IN_PROGRESS").length;
    const resolved = allLoadedIssues.filter((i) => i.status === "RESOLVED" || i.status === "CLOSED").length;
    const reopened = allLoadedIssues.filter((i) => i.status === "REOPENED").length;
    const pct = (n) => (total > 0 ? Math.round((n / total) * 100) : 0);
    const rows = [
      { label: "Submitted / Awaiting", count: submitted, mod: "chart-progress--blue" },
      { label: "Assigned / In Progress", count: active, mod: "chart-progress--amber" },
      { label: "Resolved & Closed", count: resolved, mod: "chart-progress--teal" },
      { label: "Reopened", count: reopened, mod: "chart-progress--danger" },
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

  const activityEl = document.getElementById("studentActivityList");
  if (activityEl) {
    const recent = [...allLoadedIssues]
      .sort((a, b) => new Date(b.updated_at || b.created_at || 0) - new Date(a.updated_at || a.created_at || 0))
      .slice(0, 4);
    if (recent.length === 0) {
      activityEl.innerHTML = `<div class="notif-item">No recent ticket updates yet.</div>`;
    } else {
      activityEl.innerHTML = recent.map((item) => {
        const safeStatus = String(item.status || "SUBMITTED").toLowerCase().replace(/[^a-z0-9_-]/g, "");
        const dateStr = item.updated_at || item.created_at ? new Date(item.updated_at || item.created_at).toLocaleDateString() : "Recent";
        return `
          <div class="activity-item">
            <div class="activity-main">
              <div class="activity-title">${escapeHtml(item.title || "Campus Ticket")}</div>
              <div class="activity-meta">${escapeHtml(item.location_room_or_block || "Campus")} • ${escapeHtml(dateStr)}</div>
            </div>
            <span class="stitch-badge badge-status-${safeStatus}">${escapeHtml(item.status || "SUBMITTED")}</span>
          </div>
        `;
      }).join("");
    }
  }
}

function renderStitchIssueCard(issue) {
  const user = ApiClient.getUser();
  const userId = getStudentUserId(user);
  const safeId = Number.isFinite(Number(issue.id)) ? Number(issue.id) : 0;
  const isReporter = userId && issue.reported_by_user_id === userId;
  const isVoted = issue.user_has_upvoted;

  // Priority Badge
  let priorityClass = "badge-priority-low";
  let priorityLabel = issue.priority || "LOW";
  if (issue.priority === "CRITICAL" || issue.priority === "LECTURE_CRITICAL") {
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

  // SLA Breached Pill
  const slaBadgeHtml = issue.is_sla_breached
    ? `<span class="stitch-badge badge-priority-critical">⚠️ SLA BREACHED</span>`
    : "";

  // Scope Pill
  const scopeBadgeHtml = issue.scope === "CAMPUS_WIDE"
    ? `<span class="stitch-badge stitch-badge-campus">🌐 Campus Shared</span>`
    : `<span class="stitch-badge stitch-badge-dept">🏢 ${escapeHtml(issue.academic_department_name || "Department")}</span>`;

  // Fix Proof Banner (validate URL strictly & escape resolution_note)
  let proofHtml = "";
  const safeProofUrl = sanitizeUploadImageUrl(issue.resolution_proof_url);
  if (safeProofUrl) {
    const safeHref = escapeHtml(resolveApiAssetUrl(safeProofUrl));
    proofHtml = `
      <div class="stitch-proof-box">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
        <span>
          <strong>Fix Proof:</strong> ${escapeHtml(issue.resolution_note || "Repair work completed.")}
          <a class="proof-link-verified" href="${safeHref}" target="_blank" rel="noopener noreferrer" data-protected-upload="${escapeHtml(safeProofUrl)}">View Photo</a>
        </span>
      </div>
    `;
  } else if (issue.resolution_proof_url) {
    proofHtml = `
      <div class="stitch-proof-box">
        <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M23 19a2 2 0 0 1-2 2H3a2 2 0 0 1-2-2V8a2 2 0 0 1 2-2h4l2-3h6l2 3h4a2 2 0 0 1 2 2z"/><circle cx="12" cy="13" r="4"/></svg>
        <span>
          <strong>Fix Proof:</strong> ${escapeHtml(issue.resolution_note || "Repair work completed.")}
        </span>
      </div>
    `;
  }

  // Verification Prompt for Reporter on Resolved Tickets
  let verifyActionHtml = "";
  if (issue.status === "RESOLVED" && isReporter) {
    verifyActionHtml = `
      <div class="stitch-verify-action-box">
        <div class="u-flex u-items-center u-gap-sm">
          <svg class="ui-icon u-text-sky" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/></svg>
          <span class="stitch-verify-text">Technician completed repair. Please verify:</span>
        </div>
        <div class="u-flex u-gap-sm">
          <button class="btn btn-sm btn-success" type="button" data-student-action="open-verify" data-issue-id="${safeId}">
            Accept & Rate (★)
          </button>
          <button class="btn btn-sm btn-danger" type="button" data-student-action="reopen-issue" data-issue-id="${safeId}">
            Reopen Ticket
          </button>
        </div>
      </div>
    `;
  }

  // Star Rating Display if ticket is Closed with rating
  let ratingHtml = "";
  if (issue.star_rating) {
    const clampedRating = Math.max(0, Math.min(5, parseInt(issue.star_rating, 10) || 0));
    const stars = "★".repeat(clampedRating) + "☆".repeat(5 - clampedRating);
    ratingHtml = `<span class="rating-gold-label">Rating: ${stars}</span>`;
  }

  const createdDate = issue.created_at ? new Date(issue.created_at).toLocaleDateString() : "Recent";
  const ticketIdStr = `#TICKET-${safeId}`;
  const safeUpvotes = Number.isFinite(Number(issue.upvotes_count)) ? Number(issue.upvotes_count) : 0;

  return `
    <article class="stitch-issue-card" id="issue-card-${safeId}">
      <!-- Top Badges Row -->
      <div class="stitch-card-top-row">
        <div class="stitch-badges-cluster">
          <span class="stitch-badge ${priorityClass}">${escapeHtml(priorityLabel)}</span>
          <span class="stitch-badge ${statusClass}">${escapeHtml(statusLabel)}</span>
          ${scopeBadgeHtml}
          ${slaBadgeHtml}
          <span class="stitch-ticket-number">${escapeHtml(ticketIdStr)}</span>
        </div>
        <span class="stitch-card-time">${escapeHtml(createdDate)}</span>
      </div>

      <!-- Card Title & Location -->
      <div>
        <h3 class="stitch-card-title">${escapeHtml(issue.title)}</h3>
        <div class="stitch-card-location u-mt-4px">
          <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 10c0 7-9 12-9 12S3 17 3 10a9 9 0 1 1 18 0z"/><circle cx="12" cy="10" r="3"/></svg>
          <span>${escapeHtml(issue.location_room_or_block || "Campus Facility")}</span>
        </div>
      </div>

      <!-- Description -->
      <p class="stitch-card-desc">${escapeHtml(issue.description || "")}</p>

      <!-- Live Tracking Timeline -->
      ${renderIssueTimeline(issue.status)}

      <!-- Proof & Verification Banners -->
      ${proofHtml}
      ${verifyActionHtml}

      <!-- Metadata Chips -->
      <div class="stitch-card-meta">
        <span class="stitch-meta-chip">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14.7 6.3a4 4 0 0 0-5.4 5.4L3 18l3 3 6.3-6.3a4 4 0 0 0 5.4-5.4l-2.3 2.3-2-2 2.3-2.3z"/></svg>
          <span>Trade: ${escapeHtml(issue.service_trade || "General")}</span>
        </span>
        <span class="stitch-meta-chip">
          <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M20 21v-2a4 4 0 0 0-4-4H8a4 4 0 0 0-4 4v2"/><circle cx="12" cy="7" r="4"/></svg>
          <span>By: ${escapeHtml(issue.reported_by_name || "Student")}</span>
        </span>
        ${ratingHtml}
      </div>

      <!-- Footer with Upvote & Comments Buttons -->
      <div class="stitch-card-footer">
        <div class="u-flex u-items-center u-gap-sm u-flex-wrap">
          <button class="stitch-upvote-btn ${isVoted ? 'voted' : ''}" id="upvote-btn-${safeId}" data-student-action="toggle-upvote" data-issue-id="${safeId}" type="button">
            <svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/></svg>
            <span>Me Too (<span id="upvote-count-${safeId}" class="vote-num font-bold">${safeUpvotes}</span>)</span>
          </button>
          <button class="comments-trigger-btn" type="button" data-collab-action="open-discussion" data-issue-id="${safeId}">
            <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/></svg>
            <span>Comments (<span data-comment-count-for="${safeId}">${Array.isArray(issue.comments) ? issue.comments.length : 0}</span>)</span>
          </button>
        </div>

        <span class="u-text-078 u-text-secondary">
          ${issue.assigned_technician_name ? `Technician: ${escapeHtml(issue.assigned_technician_name)}` : "Status: Scoped to Grounds"}
        </span>
      </div>
    </article>
  `;
}

/**
 * Render Empty State Placeholder
 */
function renderEmptyState(message) {
  return `
    <div class="empty-state feed-empty-box">
      <div class="empty-state-icon">🎉</div>
      <h3 class="feed-empty-title">Feed Up to Date</h3>
      <p class="feed-empty-desc">${escapeHtml(message)}</p>
    </div>
  `;
}

/**
 * Handle "Me Too" Upvote Toggle via API
 */
async function handleUpvote(issueId, event) {
  if (event) event.preventDefault();

  try {
    const res = await ApiClient.toggleUpvote(issueId);

    // Update In-Memory Issue
    const targetIssue = allLoadedIssues.find(i => i.id === issueId);
    if (targetIssue) {
      targetIssue.upvotes_count = res.upvotes_count;
      targetIssue.user_has_upvoted = res.upvoted;
    }

    // Update DOM
    const btn = document.getElementById(`upvote-btn-${issueId}`);
    const countSpan = document.getElementById(`upvote-count-${issueId}`);

    if (btn && countSpan) {
      countSpan.textContent = res.upvotes_count;
      btn.classList.toggle("voted", res.upvoted);
    }

    // Also update backward-compatible upvote-box if present
    const oldBox = document.querySelector(`#issue-card-${issueId} .upvote-box`);
    if (oldBox) {
      oldBox.classList.toggle("upvoted", res.upvoted);
    }

  } catch (err) {
    alert("Could not register upvote: " + err.message);
  }
}

/**
 * Render Right Sidebar: Campus Suggestions Panel
 */
function renderSuggestionsPanel() {
  const container = document.getElementById("suggestionsContainer");
  if (!container) return;

  if (allLoadedSuggestions.length === 0) {
    container.innerHTML = `
      <div class="suggestions-empty-state">
        No campus suggestions posted yet. Be the first to submit one!
      </div>
    `;
    return;
  }

  // Show top suggestions (up to 4)
  const topSuggestions = allLoadedSuggestions.slice(0, 4);

  container.innerHTML = topSuggestions.map(sugg => {
    const safeSuggId = Number.isInteger(Number(sugg.id)) && Number(sugg.id) > 0 ? Number(sugg.id) : 0;
    const safeSuggUpvotes = Number.isFinite(Number(sugg.upvotes_count)) ? Number(sugg.upvotes_count) : 0;
    const isVoted = sugg.user_has_upvoted;
    let statusPill = "";
    if (sugg.status === "APPROVED") {
      statusPill = `<span class="stitch-badge stitch-badge-emerald">Approved • Pilot</span>`;
    } else if (sugg.status === "REJECTED") {
      statusPill = `<span class="stitch-badge stitch-badge-danger">Closed</span>`;
    } else {
      statusPill = `<span class="stitch-badge stitch-badge-amber">Under Review</span>`;
    }

    return `
      <div class="suggestion-item-card" id="suggestion-card-${safeSuggId}">
        <div class="broadcast-item-head">
          <h4 class="suggestion-title">${escapeHtml(sugg.title)}</h4>
        </div>
        <p class="suggestion-desc">${escapeHtml(sugg.description)}</p>
        <div class="suggestion-footer">
          ${statusPill}
          <button class="suggestion-endorsements ${isVoted ? 'voted' : ''}" type="button" data-student-action="toggle-suggestion-upvote" data-sugg-id="${safeSuggId}" title="Endorse suggestion">
            <svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M14 9V5a3 3 0 0 0-3-3l-4 9v11h11.28a2 2 0 0 0 2-1.7l1.38-9a2 2 0 0 0-2-2.3zM7 22H4a2 2 0 0 1-2-2v-7a2 2 0 0 1 2-2h3"/></svg>
            <span id="sugg-count-${safeSuggId}">${safeSuggUpvotes}</span>
          </button>
        </div>
      </div>
    `;
  }).join("");
}

/**
 * Handle Suggestion Endorsement Upvote
 */
async function handleSuggestionUpvote(suggestionId) {
  try {
    const res = await ApiClient.toggleSuggestionUpvote(suggestionId);

    // Update in-memory
    const target = allLoadedSuggestions.find(s => s.id === suggestionId);
    if (target) {
      target.upvotes_count = res.upvotes_count;
      target.user_has_upvoted = res.upvoted;
    }

    // Update DOM
    const countSpan = document.getElementById(`sugg-count-${suggestionId}`);
    const card = document.getElementById(`suggestion-card-${suggestionId}`);
    const btn = card ? card.querySelector(".suggestion-endorsements") : null;

    if (countSpan) countSpan.textContent = res.upvotes_count;
    if (btn) btn.classList.toggle("voted", res.upvoted);

  } catch (err) {
    alert("Could not endorse suggestion: " + err.message);
  }
}

/**
 * Handle Submitting a New Suggestion
 */
async function handleCreateSuggestion(e) {
  e.preventDefault();
  const title = document.getElementById("suggestionTitle").value.trim();
  const category = document.getElementById("suggestionCategory").value;
  const description = document.getElementById("suggestionDesc").value.trim();
  const isAnonymous = document.getElementById("suggestionAnonymous").checked;

  if (!title || !description) return;

  try {
    await ApiClient.createSuggestion({
      title,
      category,
      description,
      is_anonymous: isAnonymous
    });

    closeSuggestionModal();
    document.getElementById("suggestionForm").reset();

    // Reload Suggestions & KPIs
    const suggestions = await ApiClient.getSuggestions();
    allLoadedSuggestions = Array.isArray(suggestions) ? suggestions : [];
    calculateAndRenderKPIs();
    renderSuggestionsPanel();

    alert("Suggestion submitted successfully! It will be reviewed in the monthly Senate session.");
  } catch (err) {
    alert("Error submitting suggestion: " + err.message);
  }
}

/**
 * Handle Issue Creation Form Submission
 */
async function handleCreateIssue(e) {
  e.preventDefault();
  const title = document.getElementById("issueTitle").value.trim();
  const description = document.getElementById("issueDesc").value.trim();
  const deptId = parseInt(document.getElementById("issueDepartment").value);
  const trade = document.getElementById("issueTrade").value;
  const priority = document.getElementById("issuePriority").value;
  const location = document.getElementById("issueLocation").value.trim();
  const scope = document.getElementById("issueScope").value;
  const isAnonymous = document.getElementById("issueAnonymous").checked;

  if (!title || !description || !location || isNaN(deptId)) {
    alert("Please fill in all required fields.");
    return;
  }

  try {
    await ApiClient.createIssue({
      title,
      description,
      academic_department_id: deptId,
      service_trade: trade,
      priority,
      location_room_or_block: location,
      scope,
      is_anonymous: isAnonymous
    });

    closeReportModal();
    document.getElementById("reportIssueForm").reset();
    const warningBox = document.getElementById("duplicateWarningBox");
    if (warningBox) warningBox.style.display = "none";

    await loadAllDashboardData();
    alert("Grievance ticket created successfully! Dispatched to facilities technicians.");
  } catch (err) {
    alert("Error creating issue: " + err.message);
  }
}

/**
 * Real-Time Client-Side Duplicate Detection
 */
function setupDuplicateDetection() {
  const titleInput = document.getElementById("issueTitle");
  const warningBox = document.getElementById("duplicateWarningBox");
  const warningText = document.getElementById("duplicateWarningText");
  const viewBtn = document.getElementById("duplicateViewBtn");

  if (!titleInput || !warningBox || !warningText) return;

  titleInput.addEventListener("input", () => {
    const rawVal = titleInput.value.trim().toLowerCase();

    if (rawVal.length < 4) {
      warningBox.style.display = "none";
      return;
    }

    // Clean tokens (>3 chars)
    const tokens = rawVal.split(/\s+/).filter(w => w.length > 3);
    if (tokens.length === 0) {
      warningBox.style.display = "none";
      return;
    }

    // Check open issues
    const match = allLoadedIssues.find(issue => {
      if (issue.status === "CLOSED" || issue.status === "RESOLVED") return false;
      const issueTitle = (issue.title || "").toLowerCase();
      const issueLoc = (issue.location_room_or_block || "").toLowerCase();

      // Check if substring matches or multiple tokens match
      if (issueTitle.includes(rawVal) || rawVal.includes(issueTitle)) return true;

      const matchingTokens = tokens.filter(t => issueTitle.includes(t) || issueLoc.includes(t));
      return matchingTokens.length >= 2;
    });

    if (match) {
      warningText.innerHTML = `
        <strong>${escapeHtml(match.title)}</strong> at <em>${escapeHtml(match.location_room_or_block)}</em> (${match.upvotes_count || 0} upvotes).
      `;
      warningBox.style.display = "flex";

      if (viewBtn) {
        viewBtn.onclick = () => {
          closeReportModal();
          const targetCard = document.getElementById(`issue-card-${match.id}`);
          if (targetCard) {
            targetCard.scrollIntoView({ behavior: "smooth", block: "center" });
            targetCard.style.outline = "2px solid var(--accent-blue)";
            setTimeout(() => { targetCard.style.outline = "none"; }, 3000);
          }
        };
      }
    } else {
      warningBox.style.display = "none";
    }
  });
}

/**
 * Ticket Verification (Accept / Reopen)
 */
function openVerifyModal(issueId) {
  activeVerifyIssueId = issueId;
  const modal = document.getElementById("verifyModal");
  if (modal) modal.classList.add("open");
}

function closeVerifyModal() {
  activeVerifyIssueId = null;
  const modal = document.getElementById("verifyModal");
  if (modal) modal.classList.remove("open");
}

async function submitVerification() {
  if (!activeVerifyIssueId) return;
  const ratingEl = document.getElementById("verifyRating");
  const commentEl = document.getElementById("verifyComment");
  const rating = ratingEl ? parseInt(ratingEl.value) : 5;
  const comment = commentEl ? commentEl.value.trim() : "";

  try {
    await ApiClient.verifyIssue(activeVerifyIssueId, "ACCEPT", rating, comment);
    closeVerifyModal();
    await loadAllDashboardData();
    alert("Thank you! Work order confirmed verified and closed.");
  } catch (e) {
    alert("Failed to submit verification: " + e.message);
  }
}

async function reopenIssue(issueId) {
  const reason = prompt("Please provide reason for reopening the ticket (e.g. equipment still not working):");
  if (!reason || !reason.trim()) return;

  try {
    await ApiClient.verifyIssue(issueId, "REOPEN", null, reason.trim());
    await loadAllDashboardData();
    alert("Ticket reopened and flagged for maintenance review.");
  } catch (e) {
    alert("Failed to reopen ticket: " + e.message);
  }
}

/**
 * Setup Navigation Tabs (Stitch Top Navigation Bar)
 */
function setupNavigationTabs() {
  const tabAll = document.getElementById("tabAllIssues");
  const tabDept = document.getElementById("tabMyDept");
  const tabCampus = document.getElementById("tabCampusWide");
  const tabReports = document.getElementById("tabMyReports");
  const tabSugg = document.getElementById("tabSuggestions");

  const tabs = [
    { btn: tabAll, key: "all" },
    { btn: tabDept, key: "my_dept" },
    { btn: tabCampus, key: "campus_wide" },
    { btn: tabReports, key: "my_reports" },
    { btn: tabSugg, key: "suggestions" }
  ];

  tabs.forEach(({ btn, key }) => {
    if (!btn) return;
    btn.addEventListener("click", () => {
      tabs.forEach(t => { if (t.btn) t.btn.classList.toggle("active", t.key === key); });
      currentTab = key;

      if (key === "suggestions") {
        const panel = document.getElementById("suggestionsPanel");
        if (panel) {
          panel.scrollIntoView({ behavior: "smooth", block: "start" });
          panel.style.boxShadow = "0 0 0 3px rgba(0, 88, 190, 0.3)";
          setTimeout(() => { panel.style.boxShadow = ""; }, 2500);
        }
      } else {
        renderFeeds();
      }
    });
  });

  // KPI card clicks
  const kpiMyIssues = document.getElementById("kpiCardMyIssues");
  if (kpiMyIssues) {
    kpiMyIssues.addEventListener("click", () => {
      if (tabReports) tabReports.click();
    });
  }

  const kpiSuggestions = document.getElementById("kpiCardSuggestions");
  if (kpiSuggestions) {
    kpiSuggestions.addEventListener("click", () => {
      if (tabSugg) tabSugg.click();
    });
  }
}

/**
 * Setup Search & Filter Toolbar Listeners
 */
function setupSearchAndFilters() {
  const searchInput = document.getElementById("searchIssuesInput");
  const prioritySelect = document.getElementById("filterPriority");
  const scopeSelect = document.getElementById("filterScope");
  const resetBtn = document.getElementById("resetFiltersBtn");

  if (searchInput) {
    searchInput.addEventListener("input", debounce(() => {
      renderFeeds();
    }, 200));
  }

  if (prioritySelect) {
    prioritySelect.addEventListener("change", () => {
      renderFeeds();
    });
  }

  if (scopeSelect) {
    scopeSelect.addEventListener("change", () => {
      renderFeeds();
    });
  }

  if (resetBtn) {
    resetBtn.addEventListener("click", () => {
      if (searchInput) searchInput.value = "";
      if (prioritySelect) prioritySelect.value = "ALL";
      if (scopeSelect) scopeSelect.value = "ALL";
      renderFeeds();
    });
  }
}

/**
 * Modal Open & Close Helpers
 */
function openReportModal() {
  const modal = document.getElementById("reportModal");
  if (modal) {
    modal.classList.add("open");
    document.body.style.overflow = "hidden";
  }
}

function closeReportModal() {
  const modal = document.getElementById("reportModal");
  if (modal) {
    modal.classList.remove("open");
    document.body.style.overflow = "";
  }
}

function openSuggestionModal() {
  const modal = document.getElementById("suggestionModal");
  if (modal) {
    modal.classList.add("open");
    document.body.style.overflow = "hidden";
  }
}

function closeSuggestionModal() {
  const modal = document.getElementById("suggestionModal");
  if (modal) {
    modal.classList.remove("open");
    document.body.style.overflow = "";
  }
}

// Utility: Escape HTML to avoid XSS
function escapeHtml(text) {
  if (!text) return "";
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
    renderStitchIssueCard,
    renderSuggestionsPanel,
    renderEmptyState,
    loadAllDashboardData,
    sanitizeUploadImageUrl,
    openProtectedUploadImage,
    escapeHtml,
    setupStudentControls,
    handleStudentDelegatedClick,
    setLoadedSuggestionsForTest: (suggestions) => {
      allLoadedSuggestions = Array.isArray(suggestions) ? suggestions : [];
    },
  };
}
