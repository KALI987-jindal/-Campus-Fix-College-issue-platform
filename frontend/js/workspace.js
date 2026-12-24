/**
 * CampusFix Unified Workspace Experience (Phase 65)
 * Adds zero-duplication, CSP-safe shared controls across all dashboards:
 * 1. Profile & Account Settings (view/edit permitted fields + secure password change + logout)
 * 2. Global Issue Search, Multi-Filters & Sorting (role/privacy scoped)
 * 3. Announcements Center (scoped listing, details, ADMIN/SUPERVISOR create/edit, ADMIN delete)
 * 4. CSV & PDF Report Export (respecting active filters and backend authorization)
 */
(function () {
  var STAFF_FILTER_ROLES = { ADMIN: true, SUPERVISOR: true, HOD: true };
  var ANNOUNCE_WRITE_ROLES = { ADMIN: true, SUPERVISOR: true };

  var wsState = {
    mounted: false,
    bound: false,
    departments: [],
    technicians: [],
    announcements: [],
    editingNoticeId: null,
    searchDebounce: null,
  };

  function esc(val) {
    if (val === null || val === undefined || val === "") return "";
    return String(val)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function currentUser() {
    if (typeof ApiClient !== "undefined" && typeof ApiClient.getUser === "function") {
      return ApiClient.getUser();
    }
    return null;
  }

  function currentRole() {
    var u = currentUser();
    return u && u.role ? String(u.role).trim().toUpperCase() : "";
  }

  function formatDate(iso) {
    if (!iso) return "—";
    var d = new Date(iso);
    if (Number.isNaN(d.getTime())) return "—";
    return d.toLocaleString();
  }

  function setBanner(id, message, type) {
    var el = document.getElementById(id);
    if (!el) return;
    if (!message) {
      el.textContent = "";
      el.className = "ws-feedback u-hidden";
      return;
    }
    el.textContent = message;
    el.className = "ws-feedback ws-feedback--" + (type === "success" ? "success" : "error");
  }

  function openModal(id) {
    if (typeof window !== "undefined" && window.CampusFixTheme && typeof window.CampusFixTheme.closeAllPopovers === "function") {
      window.CampusFixTheme.closeAllPopovers(null);
    }
    var m = document.getElementById(id);
    if (m && m.classList) m.classList.add("open");
  }

  function closeModal(id) {
    var m = document.getElementById(id);
    if (m && m.classList) m.classList.remove("open");
  }

  function buildSearchParams() {
    var q = (document.getElementById("wsSearchInput")?.value || "").trim();
    var status = document.getElementById("wsFilterStatus")?.value || "";
    var priority = document.getElementById("wsFilterPriority")?.value || "";
    var trade = document.getElementById("wsFilterTrade")?.value || "";
    var dept = document.getElementById("wsFilterDept")?.value || "";
    var from = document.getElementById("wsFilterDateFrom")?.value || "";
    var to = document.getElementById("wsFilterDateTo")?.value || "";
    var tech = document.getElementById("wsFilterTech")?.value || "";
    var sort = document.getElementById("wsFilterSort")?.value || "newest";
    var params = { sort: sort };
    if (q) params.q = q;
    if (status) params.status = status;
    if (priority) params.priority = priority;
    if (trade) params.service_trade = trade;
    if (dept) params.department_id = dept;
    if (from) params.date_from = from;
    if (to) params.date_to = to;
    if (tech) params.assigned_technician_id = tech;
    return params;
  }

  function renderSearchResultsHtml(issues) {
    if (!Array.isArray(issues) || issues.length === 0) {
      return '<div class="ws-empty-state">No accessible issues match your current search and filters.</div>';
    }
    return issues.map(function (i) {
      var safeId = Number.isInteger(Number(i.id)) ? Number(i.id) : 0;
      var statusSlug = String(i.status || "submitted").toLowerCase().replace(/[^a-z0-9_-]/g, "");
      var prioritySlug = String(i.priority || "medium").toLowerCase().replace(/[^a-z0-9_-]/g, "");
      var updated = i.closed_at || i.resolved_at || i.created_at;
      var techLabel = i.assigned_technician_name || (i.assigned_technician_id ? "Assigned" : "Unassigned");
      return (
        '<button type="button" class="ws-result-row" data-ws-action="open-issue-detail" data-issue-id="' + safeId + '">' +
          '<div class="ws-result-head">' +
            '<span class="stitch-ticket-number">#TICKET-' + safeId + '</span>' +
            '<span class="stitch-badge badge-status-' + statusSlug + '">' + esc(i.status || "SUBMITTED") + '</span>' +
            '<span class="stitch-badge badge-priority-' + prioritySlug + '">' + esc(i.priority || "MEDIUM") + '</span>' +
            '<span class="ws-result-dept">' + esc(i.academic_department_name || "Campus") + '</span>' +
          '</div>' +
          '<div class="ws-result-title">' + esc(i.title || "Untitled issue") + '</div>' +
          '<div class="ws-result-meta">' +
            '<span>' + esc(i.service_trade || "GENERAL") + '</span>' +
            '<span>' + esc(i.location_room_or_block || "Campus") + '</span>' +
            '<span>Tech: ' + esc(techLabel) + '</span>' +
            '<span>Updated: ' + esc(formatDate(updated)) + '</span>' +
          '</div>' +
        '</button>'
      );
    }).join("");
  }

  function renderAnnouncementsHtml(notices, role) {
    if (!Array.isArray(notices) || notices.length === 0) {
      return '<div class="ws-empty-state">No active announcements for your campus or department right now.</div>';
    }
    var canEdit = Boolean(ANNOUNCE_WRITE_ROLES[role]);
    var canDelete = role === "ADMIN";
    return notices.map(function (n) {
      var safeId = Number.isInteger(Number(n.id)) ? Number(n.id) : 0;
      var scopeText = (n.scope || "CAMPUS_WIDE").toUpperCase();
      var actions = "";
      if (canEdit || canDelete) {
        actions = '<div class="ws-notice-actions">' +
          (canEdit ? '<button type="button" class="btn btn-outline btn-xs" data-ws-action="edit-notice" data-notice-id="' + safeId + '">Edit</button>' : "") +
          (canDelete ? '<button type="button" class="btn btn-outline btn-xs ws-btn-danger-outline" data-ws-action="delete-notice" data-notice-id="' + safeId + '">Delete</button>' : "") +
        '</div>';
      }
      return (
        '<article class="ws-notice-card">' +
          '<div class="ws-notice-head">' +
            '<h4 class="ws-notice-title">' + esc(n.title || "Announcement") + '</h4>' +
            '<span class="stitch-badge badge-scope">' + esc(scopeText) + '</span>' +
          '</div>' +
          '<p class="ws-notice-msg">' + esc(n.message || "") + '</p>' +
          '<div class="ws-notice-foot">' +
            '<span class="chart-card-sub">Published ' + esc(formatDate(n.created_at)) + '</span>' +
            actions +
          '</div>' +
        '</article>'
      );
    }).join("");
  }

  function injectTopbarAndMenuControls() {
    var topbarRight = document.querySelector(".topbar-right");
    if (topbarRight && !document.getElementById("globalSearchTriggerBtn")) {
      var anchor = topbarRight.querySelector("[data-theme-toggle]") || topbarRight.firstChild;

      var searchBtn = document.createElement("button");
      searchBtn.id = "globalSearchTriggerBtn";
      searchBtn.type = "button";
      searchBtn.className = "ws-topbar-btn";
      searchBtn.setAttribute("data-ws-action", "open-search");
      searchBtn.setAttribute("aria-label", "Search issues");
      searchBtn.title = "Search issues, filters & export (Ctrl+K)";
      searchBtn.innerHTML =
        '<svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="11" cy="11" r="7"/><line x1="21" y1="21" x2="16.65" y2="16.65"/></svg>' +
        '<span class="ws-topbar-label">Search</span>';

      var noticeBtn = document.createElement("button");
      noticeBtn.id = "announcementsTriggerBtn";
      noticeBtn.type = "button";
      noticeBtn.className = "ws-topbar-btn";
      noticeBtn.setAttribute("data-ws-action", "open-announcements");
      noticeBtn.setAttribute("aria-label", "Campus announcements");
      noticeBtn.title = "View announcements";
      noticeBtn.innerHTML =
        '<svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M3 11v2a1 1 0 0 0 1 1h3l5 4V6L7 10H4a1 1 0 0 0-1 1z"/><path d="M16 8.5a5 5 0 0 1 0 7"/></svg>' +
        '<span class="ws-topbar-label">Notices</span>';

      topbarRight.insertBefore(searchBtn, anchor);
      topbarRight.insertBefore(noticeBtn, anchor);
    }

    var profilePanel = document.getElementById("profileMenuPanel");
    if (profilePanel && !document.getElementById("openProfileSettingsBtn")) {
      var profileBtn = document.createElement("button");
      profileBtn.id = "openProfileSettingsBtn";
      profileBtn.type = "button";
      profileBtn.className = "profile-menu-action";
      profileBtn.setAttribute("data-ws-action", "open-profile");
      profileBtn.innerHTML =
        '<svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 3.6-6 8-6s8 2 8 6"/></svg>' +
        '<span>Profile &amp; Settings</span>';

      var logoutMenuBtn = document.createElement("button");
      logoutMenuBtn.type = "button";
      logoutMenuBtn.className = "profile-menu-action ws-menu-logout";
      logoutMenuBtn.setAttribute("data-ws-action", "logout");
      logoutMenuBtn.innerHTML =
        '<svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.9" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h4"/><polyline points="16 17 21 12 16 7"/><line x1="21" y1="12" x2="9" y2="12"/></svg>' +
        '<span>Logout</span>';

      var firstAction = profilePanel.querySelector(".profile-menu-action");
      if (firstAction) {
        profilePanel.insertBefore(profileBtn, firstAction);
      } else {
        profilePanel.appendChild(profileBtn);
      }
      profilePanel.appendChild(logoutMenuBtn);
    }
  }

  function injectSharedModals() {
    if (document.getElementById("profileSettingsModal")) return;
    var host = document.createElement("div");
    host.id = "workspaceSharedModals";
    host.innerHTML =
      // 1. Profile & Account Settings Modal
      '<div id="profileSettingsModal" class="modal-overlay" role="dialog" aria-modal="true" aria-labelledby="wsProfileTitle">' +
        '<div class="modal-box ws-modal-box">' +
          '<div class="modal-header u-m-0">' +
            '<h3 class="modal-title" id="wsProfileTitle">Profile &amp; Account Settings</h3>' +
            '<button class="close-btn" type="button" data-ws-action="close-modal" data-modal-id="profileSettingsModal" aria-label="Close profile">&times;</button>' +
          '</div>' +
          '<div class="ws-profile-readonly" id="wsProfileSummary">' +
            '<div><span class="detail-meta-label">Email</span><span class="detail-meta-val" id="wsProfEmail">—</span></div>' +
            '<div><span class="detail-meta-label">Role</span><span class="detail-meta-val" id="wsProfRole">—</span></div>' +
            '<div><span class="detail-meta-label">Department / Campus</span><span class="detail-meta-val" id="wsProfDept">—</span></div>' +
            '<div><span class="detail-meta-label">Trade Specialty</span><span class="detail-meta-val" id="wsProfTrade">Not Applicable</span></div>' +
          '</div>' +
          '<div id="wsProfileFeedback" class="ws-feedback u-hidden" role="status"></div>' +
          '<form id="wsProfileForm" class="ws-form-section">' +
            '<h4 class="ws-section-title">Personal Details</h4>' +
            '<div class="ws-form-grid">' +
              '<div class="form-group u-m-0"><label class="form-label" for="wsProfName">Full Name</label><input id="wsProfName" type="text" class="form-control" maxlength="100" required></div>' +
              '<div class="form-group u-m-0"><label class="form-label" for="wsProfDesignation">Designation / Program</label><input id="wsProfDesignation" type="text" class="form-control" maxlength="100" placeholder="e.g. B.Tech CSE 3rd Year"></div>' +
              '<div class="form-group u-m-0"><label class="form-label" for="wsProfPhone">Phone Number</label><input id="wsProfPhone" type="tel" class="form-control" maxlength="20" placeholder="Optional contact number"></div>' +
            '</div>' +
            '<p class="form-hint">Role, email, department, and permissions are managed by university administrators and cannot be modified here.</p>' +
            '<div class="ws-form-actions"><button type="submit" id="wsSaveProfileBtn" class="btn btn-primary btn-sm">Save Changes</button></div>' +
          '</form>' +
          '<form id="wsPasswordForm" class="ws-form-section">' +
            '<h4 class="ws-section-title">Change Password</h4>' +
            '<div class="ws-form-grid">' +
              '<div class="form-group u-m-0"><label class="form-label" for="wsCurrentPassword">Current Password</label><input id="wsCurrentPassword" type="password" class="form-control" autocomplete="current-password" required></div>' +
              '<div class="form-group u-m-0"><label class="form-label" for="wsNewPassword">New Password</label><input id="wsNewPassword" type="password" class="form-control" minlength="8" maxlength="128" autocomplete="new-password" required></div>' +
              '<div class="form-group u-m-0"><label class="form-label" for="wsConfirmPassword">Confirm New Password</label><input id="wsConfirmPassword" type="password" class="form-control" minlength="8" maxlength="128" autocomplete="new-password" required></div>' +
            '</div>' +
            '<div id="wsPasswordFeedback" class="ws-feedback u-hidden" role="status"></div>' +
            '<div class="ws-form-actions">' +
              '<button type="submit" id="wsChangePasswordBtn" class="btn btn-outline btn-sm">Update Password</button>' +
              '<button type="button" class="btn btn-outline btn-sm ws-btn-danger-outline" data-ws-action="logout">Log Out</button>' +
            '</div>' +
          '</form>' +
        '</div>' +
      '</div>' +

      // 2. Global Issue Search, Multi-Filters, Sorting & Export Modal
      '<div id="globalSearchModal" class="modal-overlay" role="dialog" aria-modal="true" aria-labelledby="wsSearchTitle">' +
        '<div class="modal-box ws-modal-box ws-modal-wide">' +
          '<div class="modal-header u-m-0">' +
            '<h3 class="modal-title" id="wsSearchTitle">Search, Filter &amp; Export Issues</h3>' +
            '<button class="close-btn" type="button" data-ws-action="close-modal" data-modal-id="globalSearchModal" aria-label="Close search">&times;</button>' +
          '</div>' +
          '<form id="wsSearchForm" class="ws-search-form">' +
            '<div class="ws-search-bar">' +
              '<input id="wsSearchInput" type="search" class="form-control" maxlength="120" placeholder="Search by title, description, #TICKET-ID, department, location, or status…">' +
              '<button type="button" id="wsClearSearchBtn" class="btn btn-outline btn-sm" data-ws-action="clear-search">Clear</button>' +
              '<button type="submit" id="wsApplySearchBtn" class="btn btn-primary btn-sm">Search</button>' +
            '</div>' +
            '<div class="ws-filter-grid">' +
              '<select id="wsFilterStatus" class="form-control" aria-label="Filter by status">' +
                '<option value="">All Statuses</option>' +
                '<option value="SUBMITTED">Submitted</option>' +
                '<option value="ASSIGNED">Assigned</option>' +
                '<option value="IN_PROGRESS">In Progress</option>' +
                '<option value="RESOLVED">Resolved</option>' +
                '<option value="CLOSED">Closed</option>' +
                '<option value="REOPENED">Reopened</option>' +
              '</select>' +
              '<select id="wsFilterPriority" class="form-control" aria-label="Filter by priority">' +
                '<option value="">All Priorities</option>' +
                '<option value="LECTURE_CRITICAL">Lecture-Critical</option>' +
                '<option value="CRITICAL">Critical</option>' +
                '<option value="HIGH">High</option>' +
                '<option value="MEDIUM">Medium</option>' +
                '<option value="LOW">Low</option>' +
              '</select>' +
              '<select id="wsFilterTrade" class="form-control" aria-label="Filter by category">' +
                '<option value="">All Categories</option>' +
                '<option value="IT">IT &amp; AV</option>' +
                '<option value="ELECTRICAL">Electrical</option>' +
                '<option value="PLUMBING">Plumbing</option>' +
                '<option value="CIVIL_CARPENTRY">Civil &amp; Carpentry</option>' +
                '<option value="SANITATION">Sanitation</option>' +
                '<option value="CLINICAL_EQUIPMENT">Clinical Equipment</option>' +
                '<option value="GENERAL">General</option>' +
              '</select>' +
              '<select id="wsFilterDept" class="form-control" aria-label="Filter by department"><option value="">All Departments</option></select>' +
              '<input id="wsFilterDateFrom" type="date" class="form-control" aria-label="Created from date">' +
              '<input id="wsFilterDateTo" type="date" class="form-control" aria-label="Created to date">' +
              '<select id="wsFilterTech" class="form-control u-hidden" aria-label="Filter by technician"><option value="">All Technicians</option></select>' +
              '<select id="wsFilterSort" class="form-control" aria-label="Sort issues">' +
                '<option value="newest">Sort: Newest first</option>' +
                '<option value="oldest">Sort: Oldest first</option>' +
                '<option value="priority">Sort: Highest priority</option>' +
                '<option value="updated">Sort: Recently updated</option>' +
              '</select>' +
            '</div>' +
          '</form>' +
          '<div class="ws-search-toolbar">' +
            '<span class="chart-card-sub" id="wsSearchSummary">Ready to search permitted issues</span>' +
            '<div class="ws-export-actions">' +
              '<button type="button" id="wsExportCsvBtn" class="btn btn-outline btn-xs" data-ws-action="export-csv">Export CSV</button>' +
              '<button type="button" id="wsExportPdfBtn" class="btn btn-outline btn-xs" data-ws-action="export-pdf">Export PDF</button>' +
            '</div>' +
          '</div>' +
          '<div id="wsSearchFeedback" class="ws-feedback u-hidden" role="status"></div>' +
          '<div id="wsSearchResults" class="ws-results-list"></div>' +
        '</div>' +
      '</div>' +

      // 3. Announcements Modal
      '<div id="announcementsModal" class="modal-overlay" role="dialog" aria-modal="true" aria-labelledby="wsAnnouncementsTitle">' +
        '<div class="modal-box ws-modal-box">' +
          '<div class="modal-header u-m-0">' +
            '<h3 class="modal-title" id="wsAnnouncementsTitle">Campus &amp; Department Announcements</h3>' +
            '<button class="close-btn" type="button" data-ws-action="close-modal" data-modal-id="announcementsModal" aria-label="Close announcements">&times;</button>' +
          '</div>' +
          '<div id="wsAnnounceFeedback" class="ws-feedback u-hidden" role="status"></div>' +
          '<form id="wsNoticeForm" class="ws-form-section u-hidden">' +
            '<h4 class="ws-section-title" id="wsNoticeFormTitle">Publish Announcement</h4>' +
            '<div class="form-group u-m-0"><label class="form-label" for="wsNoticeTitle">Headline</label><input id="wsNoticeTitle" type="text" class="form-control" maxlength="150" required></div>' +
            '<div class="form-group u-m-0"><label class="form-label" for="wsNoticeScope">Target Audience</label><select id="wsNoticeScope" class="form-control"><option value="CAMPUS_WIDE">Campus-Wide (All Users)</option></select></div>' +
            '<div class="form-group u-m-0"><label class="form-label" for="wsNoticeMessage">Details</label><textarea id="wsNoticeMessage" class="form-control" rows="3" maxlength="5000" required></textarea></div>' +
            '<div class="ws-form-actions">' +
              '<button type="submit" id="wsNoticeSubmitBtn" class="btn btn-primary btn-sm">Publish</button>' +
              '<button type="button" id="wsNoticeCancelEditBtn" class="btn btn-outline btn-sm u-hidden" data-ws-action="cancel-edit-notice">Cancel Edit</button>' +
            '</div>' +
          '</form>' +
          '<div id="wsAnnouncementsList" class="ws-announcements-list"></div>' +
        '</div>' +
      '</div>';

    document.body.appendChild(host);
  }

  async function ensureDepartmentsLoaded() {
    if (wsState.departments.length > 0) return wsState.departments;
    if (typeof ApiClient === "undefined" || typeof ApiClient.getDepartments !== "function") return [];
    try {
      wsState.departments = await ApiClient.getDepartments();
    } catch (_) {
      wsState.departments = [];
    }
    var deptSel = document.getElementById("wsFilterDept");
    if (deptSel && deptSel.options.length <= 1) {
      wsState.departments.forEach(function (d) {
        var opt = document.createElement("option");
        opt.value = String(d.id);
        opt.textContent = d.name + (d.code ? " (" + d.code + ")" : "");
        deptSel.appendChild(opt);
      });
    }
    var scopeSel = document.getElementById("wsNoticeScope");
    if (scopeSel && scopeSel.options.length <= 1) {
      wsState.departments.forEach(function (d) {
        if (!d.code) return;
        var opt = document.createElement("option");
        opt.value = String(d.code).toUpperCase();
        opt.textContent = d.name + " (" + String(d.code).toUpperCase() + ")";
        scopeSel.appendChild(opt);
      });
    }
    return wsState.departments;
  }

  async function ensureTechnicianFilterLoaded() {
    var techSel = document.getElementById("wsFilterTech");
    if (!techSel) return;
    var role = currentRole();
    if (!STAFF_FILTER_ROLES[role]) {
      techSel.classList.add("u-hidden");
      return;
    }
    techSel.classList.remove("u-hidden");
    if (wsState.technicians.length > 0) return;
    try {
      wsState.technicians = await ApiClient.getTechnicians();
      wsState.technicians.forEach(function (t) {
        var opt = document.createElement("option");
        opt.value = String(t.id);
        opt.textContent = t.full_name + (t.trade_specialty ? " (" + t.trade_specialty + ")" : "");
        techSel.appendChild(opt);
      });
    } catch (_) {}
  }

  function syncHeaderIdentity(user) {
    var navName = document.getElementById("navUserName");
    var sideName = document.getElementById("sidebarUserName");
    var menuName = document.getElementById("profileMenuName");
    if (navName) navName.textContent = user.full_name;
    if (sideName) sideName.textContent = user.full_name;
    if (menuName) menuName.textContent = user.full_name;
  }

  async function openProfileSettings() {
    openModal("profileSettingsModal");
    setBanner("wsProfileFeedback", "", "error");
    setBanner("wsPasswordFeedback", "", "error");
    try {
      var profile = await ApiClient.getProfile();
      document.getElementById("wsProfEmail").textContent = profile.email || "—";
      document.getElementById("wsProfRole").textContent = profile.role || "—";
      document.getElementById("wsProfDept").textContent = profile.academic_department_name || "Central Campus";
      document.getElementById("wsProfTrade").textContent = profile.trade_specialty || "Not Applicable";
      document.getElementById("wsProfName").value = profile.full_name || "";
      document.getElementById("wsProfDesignation").value = profile.designation || "";
      document.getElementById("wsProfPhone").value = profile.phone_number || "";
    } catch (err) {
      setBanner("wsProfileFeedback", err && err.message ? err.message : "Could not load profile.", "error");
    }
  }

  async function handleProfileSave(event) {
    event.preventDefault();
    setBanner("wsProfileFeedback", "", "error");
    var fullName = (document.getElementById("wsProfName")?.value || "").trim();
    var designation = (document.getElementById("wsProfDesignation")?.value || "").trim();
    var phone = (document.getElementById("wsProfPhone")?.value || "").trim();
    if (!fullName) {
      setBanner("wsProfileFeedback", "Full name is required.", "error");
      return;
    }
    var btn = document.getElementById("wsSaveProfileBtn");
    if (btn) btn.disabled = true;
    try {
      var updated = await ApiClient.updateProfile({
        full_name: fullName,
        designation: designation || null,
        phone_number: phone || null,
      });
      var existing = currentUser() || {};
      var merged = Object.assign({}, existing, {
        full_name: updated.full_name,
        academic_department_name: updated.academic_department_name || existing.academic_department_name || null,
      });
      if (typeof ApiClient.setUser === "function") ApiClient.setUser(merged);
      syncHeaderIdentity(updated);
      setBanner("wsProfileFeedback", "Profile updated successfully.", "success");
    } catch (err) {
      setBanner("wsProfileFeedback", err && err.message ? err.message : "Could not update profile.", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function handlePasswordChange(event) {
    event.preventDefault();
    setBanner("wsPasswordFeedback", "", "error");
    var cur = document.getElementById("wsCurrentPassword")?.value || "";
    var next = document.getElementById("wsNewPassword")?.value || "";
    var confirm = document.getElementById("wsConfirmPassword")?.value || "";
    if (!cur || !next) {
      setBanner("wsPasswordFeedback", "Please fill in current and new passwords.", "error");
      return;
    }
    if (next.length < 8) {
      setBanner("wsPasswordFeedback", "New password must be at least 8 characters long.", "error");
      return;
    }
    if (next !== confirm) {
      setBanner("wsPasswordFeedback", "New password and confirmation do not match.", "error");
      return;
    }
    var btn = document.getElementById("wsChangePasswordBtn");
    if (btn) btn.disabled = true;
    try {
      await ApiClient.changePassword(cur, next);
      document.getElementById("wsCurrentPassword").value = "";
      document.getElementById("wsNewPassword").value = "";
      document.getElementById("wsConfirmPassword").value = "";
      setBanner("wsPasswordFeedback", "Password updated securely.", "success");
    } catch (err) {
      setBanner("wsPasswordFeedback", err && err.message ? err.message : "Could not change password.", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  async function runGlobalSearch() {
    setBanner("wsSearchFeedback", "", "error");
    var listEl = document.getElementById("wsSearchResults");
    var summaryEl = document.getElementById("wsSearchSummary");
    if (listEl) listEl.innerHTML = '<div class="ws-empty-state">Searching issues…</div>';
    try {
      var params = buildSearchParams();
      var issues = await ApiClient.getIssues(params);
      var rows = Array.isArray(issues) ? issues : [];
      if (listEl) listEl.innerHTML = renderSearchResultsHtml(rows);
      if (summaryEl) {
        summaryEl.textContent = rows.length === 1 ? "1 matching issue" : String(rows.length) + " matching issues";
      }
    } catch (err) {
      setBanner("wsSearchFeedback", err && err.message ? err.message : "Search failed.", "error");
      if (listEl) listEl.innerHTML = '<div class="ws-empty-state">Unable to load results.</div>';
      if (summaryEl) summaryEl.textContent = "Search error";
    }
  }

  async function openGlobalSearch() {
    openModal("globalSearchModal");
    await Promise.all([ensureDepartmentsLoaded(), ensureTechnicianFilterLoaded()]);
    var input = document.getElementById("wsSearchInput");
    if (input && typeof input.focus === "function") input.focus();
    runGlobalSearch();
  }

  function clearGlobalSearch() {
    ["wsSearchInput", "wsFilterStatus", "wsFilterPriority", "wsFilterTrade", "wsFilterDept", "wsFilterDateFrom", "wsFilterDateTo", "wsFilterTech"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.value = "";
    });
    var sortEl = document.getElementById("wsFilterSort");
    if (sortEl) sortEl.value = "newest";
    runGlobalSearch();
  }

  async function handleExport(format) {
    setBanner("wsSearchFeedback", "", "error");
    var btn = document.getElementById(format === "pdf" ? "wsExportPdfBtn" : "wsExportCsvBtn");
    if (btn) btn.disabled = true;
    try {
      await ApiClient.downloadIssuesExport(format, buildSearchParams());
      setBanner("wsSearchFeedback", format.toUpperCase() + " report downloaded.", "success");
    } catch (err) {
      setBanner("wsSearchFeedback", err && err.message ? err.message : "Export failed.", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function resetNoticeForm() {
    wsState.editingNoticeId = null;
    var titleEl = document.getElementById("wsNoticeTitle");
    var msgEl = document.getElementById("wsNoticeMessage");
    var scopeEl = document.getElementById("wsNoticeScope");
    var heading = document.getElementById("wsNoticeFormTitle");
    var submitBtn = document.getElementById("wsNoticeSubmitBtn");
    var cancelBtn = document.getElementById("wsNoticeCancelEditBtn");
    if (titleEl) titleEl.value = "";
    if (msgEl) msgEl.value = "";
    if (scopeEl) scopeEl.value = "CAMPUS_WIDE";
    if (heading) heading.textContent = "Publish Announcement";
    if (submitBtn) submitBtn.textContent = "Publish";
    if (cancelBtn) cancelBtn.classList.add("u-hidden");
  }

  async function refreshAnnouncements() {
    var listEl = document.getElementById("wsAnnouncementsList");
    var role = currentRole();
    try {
      wsState.announcements = await ApiClient.getBroadcasts();
      if (listEl) listEl.innerHTML = renderAnnouncementsHtml(wsState.announcements, role);
    } catch (err) {
      setBanner("wsAnnounceFeedback", err && err.message ? err.message : "Could not load announcements.", "error");
      if (listEl) listEl.innerHTML = '<div class="ws-empty-state">Unable to load announcements.</div>';
    }
  }

  async function openAnnouncements() {
    openModal("announcementsModal");
    setBanner("wsAnnounceFeedback", "", "error");
    resetNoticeForm();
    var form = document.getElementById("wsNoticeForm");
    if (form) form.classList.toggle("u-hidden", !ANNOUNCE_WRITE_ROLES[currentRole()]);
    await ensureDepartmentsLoaded();
    await refreshAnnouncements();
  }

  async function handleNoticeSubmit(event) {
    event.preventDefault();
    setBanner("wsAnnounceFeedback", "", "error");
    var title = (document.getElementById("wsNoticeTitle")?.value || "").trim();
    var message = (document.getElementById("wsNoticeMessage")?.value || "").trim();
    var scope = (document.getElementById("wsNoticeScope")?.value || "CAMPUS_WIDE").trim().toUpperCase();
    if (!title || !message) {
      setBanner("wsAnnounceFeedback", "Headline and details are required.", "error");
      return;
    }
    var btn = document.getElementById("wsNoticeSubmitBtn");
    if (btn) btn.disabled = true;
    try {
      if (wsState.editingNoticeId) {
        await ApiClient.updateBroadcast(wsState.editingNoticeId, { title: title, message: message, scope: scope });
        setBanner("wsAnnounceFeedback", "Announcement updated.", "success");
      } else {
        await ApiClient.createBroadcast(title, message, scope);
        setBanner("wsAnnounceFeedback", "Announcement published.", "success");
      }
      resetNoticeForm();
      await refreshAnnouncements();
      if (window.CampusFixCollab && typeof window.CampusFixCollab.refreshNotifications === "function") {
        window.CampusFixCollab.refreshNotifications(false);
      }
    } catch (err) {
      setBanner("wsAnnounceFeedback", err && err.message ? err.message : "Could not save announcement.", "error");
    } finally {
      if (btn) btn.disabled = false;
    }
  }

  function bindEvents() {
    if (typeof document === "undefined" || wsState.bound) return;
    wsState.bound = true;

    document.addEventListener("click", function (event) {
      var target = event && event.target;
      if (!target || typeof target.closest !== "function") return;
      var actionEl = target.closest("[data-ws-action]");
      if (!actionEl) return;
      var action = actionEl.getAttribute("data-ws-action");

      if (action === "open-profile") openProfileSettings();
      else if (action === "open-search") openGlobalSearch();
      else if (action === "open-announcements") openAnnouncements();
      else if (action === "clear-search") clearGlobalSearch();
      else if (action === "export-csv") handleExport("csv");
      else if (action === "export-pdf") handleExport("pdf");
      else if (action === "cancel-edit-notice") resetNoticeForm();
      else if (action === "close-modal") closeModal(actionEl.getAttribute("data-modal-id"));
      else if (action === "logout") {
        if (typeof ApiClient !== "undefined" && typeof ApiClient.logout === "function") {
          ApiClient.logout();
        }
      } else if (action === "open-issue-detail") {
        var issueId = actionEl.getAttribute("data-issue-id");
        closeModal("globalSearchModal");
        if (window.CampusFixCollab && typeof window.CampusFixCollab.openIssueDiscussion === "function") {
          window.CampusFixCollab.openIssueDiscussion(issueId);
        }
      } else if (action === "edit-notice") {
        var editId = Number(actionEl.getAttribute("data-notice-id"));
        var found = wsState.announcements.find(function (n) { return Number(n.id) === editId; });
        if (found) {
          wsState.editingNoticeId = editId;
          document.getElementById("wsNoticeTitle").value = found.title || "";
          document.getElementById("wsNoticeMessage").value = found.message || "";
          document.getElementById("wsNoticeScope").value = (found.scope || "CAMPUS_WIDE").toUpperCase();
          document.getElementById("wsNoticeFormTitle").textContent = "Edit Announcement #" + editId;
          document.getElementById("wsNoticeSubmitBtn").textContent = "Save Changes";
          document.getElementById("wsNoticeCancelEditBtn").classList.remove("u-hidden");
        }
      } else if (action === "delete-notice") {
        var delId = Number(actionEl.getAttribute("data-notice-id"));
        ApiClient.deleteBroadcast(delId)
          .then(function () {
            setBanner("wsAnnounceFeedback", "Announcement deleted.", "success");
            refreshAnnouncements();
            if (window.CampusFixCollab && typeof window.CampusFixCollab.refreshNotifications === "function") {
              window.CampusFixCollab.refreshNotifications(false);
            }
          })
          .catch(function (err) {
            setBanner("wsAnnounceFeedback", err && err.message ? err.message : "Could not delete announcement.", "error");
          });
      }
    });

    document.addEventListener("keydown", function (event) {
      if (!event) return;
      if ((event.ctrlKey || event.metaKey) && String(event.key).toLowerCase() === "k") {
        event.preventDefault();
        openGlobalSearch();
      } else if (event.key === "Escape") {
        closeModal("profileSettingsModal");
        closeModal("globalSearchModal");
        closeModal("announcementsModal");
      }
    });

    ["profileSettingsModal", "globalSearchModal", "announcementsModal"].forEach(function (id) {
      var m = document.getElementById(id);
      if (m) {
        m.addEventListener("click", function (event) {
          if (event.target === m) closeModal(id);
        });
      }
    });

    var profForm = document.getElementById("wsProfileForm");
    if (profForm) profForm.addEventListener("submit", handleProfileSave);

    var pwForm = document.getElementById("wsPasswordForm");
    if (pwForm) pwForm.addEventListener("submit", handlePasswordChange);

    var searchForm = document.getElementById("wsSearchForm");
    if (searchForm) {
      searchForm.addEventListener("submit", function (e) {
        e.preventDefault();
        runGlobalSearch();
      });
    }

    ["wsFilterStatus", "wsFilterPriority", "wsFilterTrade", "wsFilterDept", "wsFilterDateFrom", "wsFilterDateTo", "wsFilterTech", "wsFilterSort"].forEach(function (id) {
      var el = document.getElementById(id);
      if (el) el.addEventListener("change", runGlobalSearch);
    });

    var qInput = document.getElementById("wsSearchInput");
    if (qInput) {
      qInput.addEventListener("input", function () {
        if (wsState.searchDebounce) clearTimeout(wsState.searchDebounce);
        wsState.searchDebounce = setTimeout(runGlobalSearch, 250);
      });
    }

    var noticeForm = document.getElementById("wsNoticeForm");
    if (noticeForm) noticeForm.addEventListener("submit", handleNoticeSubmit);
  }

  function mountWorkspace() {
    if (typeof document === "undefined" || wsState.mounted) return;
    wsState.mounted = true;
    injectTopbarAndMenuControls();
    injectSharedModals();
    bindEvents();
  }

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("DOMContentLoaded", mountWorkspace);
  }

  var api = {
    mountWorkspace: mountWorkspace,
    openProfileSettings: openProfileSettings,
    openGlobalSearch: openGlobalSearch,
    openAnnouncements: openAnnouncements,
    renderSearchResultsHtml: renderSearchResultsHtml,
    renderAnnouncementsHtml: renderAnnouncementsHtml,
    buildSearchParams: buildSearchParams,
    safeEscapeHtml: esc,
  };

  if (typeof window !== "undefined") {
    window.CampusFixWorkspace = api;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})();
