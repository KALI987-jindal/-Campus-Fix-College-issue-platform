/**
 * CampusFix Shared Notifications & Issue Discussion Controller
 * Reuses existing /api/v1/notifications and /api/v1/issues/{id}/comments APIs.
 * Strictly CSP-safe: zero inline JS/CSS, zero eval, strict HTML escaping.
 */
(function () {
  var STAFF_NOTE_ROLES = {
    TEACHER: true,
    HOD: true,
    TECHNICIAN: true,
    SUPERVISOR: true,
    ADMIN: true,
  };

  var collabState = {
    notifications: [],
    unreadCount: 0,
    activeIssueId: null,
    pollTimer: null,
    bound: false,
    loadingNotifs: false,
    activeBlobUrls: [],
  };

  function safeEscapeHtml(text) {
    if (text === null || text === undefined || text === "") return "";
    return String(text)
      .replace(/&/g, "&amp;")
      .replace(/</g, "&lt;")
      .replace(/>/g, "&gt;")
      .replace(/"/g, "&quot;")
      .replace(/'/g, "&#039;");
  }

  function formatRelativeTime(isoString) {
    if (!isoString) return "Recent";
    var date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return "Recent";
    var diffSec = Math.floor((Date.now() - date.getTime()) / 1000);
    if (diffSec < 60 && diffSec >= -60) return "Just now";
    if (diffSec >= 60 && diffSec < 3600) return Math.floor(diffSec / 60) + "m ago";
    if (diffSec >= 3600 && diffSec < 86400) return Math.floor(diffSec / 3600) + "h ago";
    if (diffSec >= 86400 && diffSec < 604800) return Math.floor(diffSec / 86400) + "d ago";
    return date.toLocaleDateString();
  }

  function formatFullTime(isoString) {
    if (!isoString) return "Recent";
    var date = new Date(isoString);
    if (Number.isNaN(date.getTime())) return "Recent";
    return date.toLocaleString();
  }

  function formatMessageCount(count) {
    var safeCount = Math.max(0, Number(count) || 0);
    return safeCount === 1 ? "1 message" : String(safeCount) + " messages";
  }

  function getNotificationCategoryIcon(category) {
    switch (category) {
      case "sla_breach":
      case "escalation":
        return '<polygon points="12 3 21 19 3 19 12 3"/><line x1="12" y1="10" x2="12" y2="14"/><line x1="12" y1="17" x2="12.01" y2="17"/>';
      case "assignment":
        return '<path d="M16 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="8.5" cy="7" r="4"/><path d="m17 11 2 2 4-4"/>';
      case "proof":
      case "resolved":
      case "verification":
      case "closed":
        return '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/>';
      case "reopened":
        return '<path d="M3 12a9 9 0 1 0 3-6.7L3 8"/><polyline points="3 3 3 8 8 8"/>';
      case "comment":
        return '<path d="M21 15a2 2 0 0 1-2 2H7l-4 4V5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2z"/>';
      case "broadcast":
        return '<path d="M3 11v2a1 1 0 0 0 1 1h3l5 4V6L7 10H4a1 1 0 0 0-1 1z"/><path d="M16 8.5a5 5 0 0 1 0 7"/>';
      default:
        return '<path d="M18 8a6 6 0 0 0-12 0c0 7-3 9-3 9h18s-3-2-3-9"/><path d="M13.73 21a2 2 0 0 1-3.46 0"/>';
    }
  }

  function updateNotificationBadge(unreadCount) {
    var badge = typeof document !== "undefined" ? document.getElementById("notifBadge") : null;
    var countLabel = typeof document !== "undefined" ? document.getElementById("notifUnreadSummary") : null;
    var markAllBtn = typeof document !== "undefined" ? document.getElementById("markAllNotificationsBtn") : null;
    var safeCount = Math.max(0, Number(unreadCount) || 0);
    collabState.unreadCount = safeCount;

    if (badge) {
      if (safeCount > 0) {
        badge.textContent = safeCount > 99 ? "99+" : String(safeCount);
        if (badge.classList) badge.classList.remove("u-hidden");
        badge.setAttribute("aria-label", safeCount + " unread notifications");
      } else {
        badge.textContent = "0";
        if (badge.classList) badge.classList.add("u-hidden");
        badge.setAttribute("aria-label", "No unread notifications");
      }
    }
    if (countLabel) {
      countLabel.textContent = safeCount > 0 ? safeCount + " unread" : "All caught up";
    }
    if (markAllBtn) {
      markAllBtn.disabled = safeCount === 0;
    }
  }

  function renderNotificationsListHtml(items) {
    if (!Array.isArray(items) || items.length === 0) {
      return '<div class="notif-empty-state">You have no notifications yet. Updates on your tickets and campus notices will appear here.</div>';
    }

    return items.map(function (item) {
      var safeId = safeEscapeHtml(item.id || "");
      var safeTitle = safeEscapeHtml(item.title || "Notification");
      var safeMsg = safeEscapeHtml(item.message || "");
      var safeRel = safeEscapeHtml(formatRelativeTime(item.created_at));
      var safeFull = safeEscapeHtml(formatFullTime(item.created_at));
      var safeSeverity = String(item.severity || "info").replace(/[^a-z]/gi, "").toLowerCase();
      var severityClass = "notif-icon--" + (safeSeverity || "info");
      var unreadClass = item.is_read ? "" : "notif-item--unread";
      var issueIdNum = Number(item.issue_id);
      var hasIssue = Number.isInteger(issueIdNum) && issueIdNum > 0;
      var issueAttr = hasIssue ? ' data-issue-id="' + String(issueIdNum) + '"' : "";
      var clickHint = hasIssue ? '<span class="notif-item-link">View discussion</span>' : "";
      var markReadBtn = item.is_read
        ? ""
        : '<button type="button" class="notif-mark-btn" data-collab-action="mark-notif-read" data-notif-id="' + safeId + '">Mark read</button>';

      return (
        '<div class="notif-item ' + unreadClass + '" data-collab-action="open-notification" data-notif-id="' + safeId + '"' + issueAttr + '>' +
          '<div class="notif-item-row">' +
            '<span class="notif-item-icon ' + severityClass + '" aria-hidden="true">' +
              '<svg class="ui-icon ui-icon-sm" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">' +
                getNotificationCategoryIcon(item.category) +
              '</svg>' +
            '</span>' +
            '<div class="notif-item-body">' +
              '<div class="notif-item-head">' +
                '<strong class="notif-item-title">' + safeTitle + '</strong>' +
                (item.is_read ? "" : '<span class="notif-unread-dot" aria-label="Unread"></span>') +
              '</div>' +
              '<div class="notif-item-msg">' + safeMsg + '</div>' +
              '<div class="notif-item-footer">' +
                '<span class="notif-item-time" title="' + safeFull + '">' + safeRel + '</span>' +
                '<div class="notif-item-actions">' + clickHint + markReadBtn + '</div>' +
              '</div>' +
            '</div>' +
          '</div>' +
        '</div>'
      );
    }).join("");
  }

  function renderNotificationsState() {
    var listEl = typeof document !== "undefined" ? document.getElementById("notifPopoverList") : null;
    if (listEl) {
      listEl.innerHTML = renderNotificationsListHtml(collabState.notifications);
    }
    updateNotificationBadge(collabState.unreadCount);
  }

  async function refreshNotifications(showLoading) {
    if (typeof ApiClient === "undefined" || typeof ApiClient.getNotifications !== "function") return;
    if (collabState.loadingNotifs) return;
    collabState.loadingNotifs = true;

    var listEl = typeof document !== "undefined" ? document.getElementById("notifPopoverList") : null;
    if (showLoading && listEl && collabState.notifications.length === 0) {
      listEl.innerHTML = '<div class="notif-empty-state">Loading notifications…</div>';
    }

    try {
      var data = await ApiClient.getNotifications(25);
      collabState.notifications = Array.isArray(data && data.notifications) ? data.notifications : [];
      collabState.unreadCount = Number(data && data.unread_count) || 0;
      renderNotificationsState();
    } catch (err) {
      if (listEl) {
        listEl.innerHTML = '<div class="notif-error-state">Could not load notifications: ' + safeEscapeHtml(err && err.message ? err.message : "Network error") + '</div>';
      }
    } finally {
      collabState.loadingNotifs = false;
    }
  }

  async function handleMarkNotificationRead(notificationId) {
    if (!notificationId || typeof ApiClient === "undefined" || typeof ApiClient.markNotificationRead !== "function") return;
    try {
      var res = await ApiClient.markNotificationRead(notificationId);
      collabState.notifications = collabState.notifications.map(function (n) {
        return n.id === notificationId ? Object.assign({}, n, { is_read: true }) : n;
      });
      var nextUnread = res && typeof res.unread_count === "number"
        ? res.unread_count
        : collabState.notifications.filter(function (n) { return !n.is_read; }).length;
      collabState.unreadCount = nextUnread;
      renderNotificationsState();
    } catch (err) {
      var listEl = typeof document !== "undefined" ? document.getElementById("notifPopoverList") : null;
      if (listEl) {
        var note = document.createElement("div");
        note.className = "notif-error-state";
        note.textContent = "Failed to mark read: " + (err && err.message ? err.message : "Error");
        listEl.prepend(note);
      }
    }
  }

  async function handleMarkAllRead() {
    if (typeof ApiClient === "undefined" || typeof ApiClient.markAllNotificationsRead !== "function") return;
    var btn = document.getElementById("markAllNotificationsBtn");
    if (btn) btn.disabled = true;
    try {
      await ApiClient.markAllNotificationsRead();
      collabState.notifications = collabState.notifications.map(function (n) {
        return Object.assign({}, n, { is_read: true });
      });
      collabState.unreadCount = 0;
      renderNotificationsState();
    } catch (err) {
      if (btn) btn.disabled = false;
      var listEl = document.getElementById("notifPopoverList");
      if (listEl) {
        var note = document.createElement("div");
        note.className = "notif-error-state";
        note.textContent = "Failed to mark all read: " + (err && err.message ? err.message : "Error");
        listEl.prepend(note);
      }
    }
  }

  function renderCommentsListHtml(comments) {
    if (!Array.isArray(comments) || comments.length === 0) {
      return '<div class="comments-empty-state">No comments yet. Add the first update below.</div>';
    }

    return comments.map(function (c) {
      var safeAuthor = safeEscapeHtml(c.user_name || "User");
      var safeRole = safeEscapeHtml(String(c.user_role || "USER").toUpperCase());
      var roleSlug = String(c.user_role || "user").toLowerCase().replace(/[^a-z0-9_-]/g, "");
      var safeMsg = safeEscapeHtml(c.message || "");
      var safeTime = safeEscapeHtml(formatFullTime(c.created_at));
      var safeRel = safeEscapeHtml(formatRelativeTime(c.created_at));
      var staffBadge = c.is_staff_only_note
        ? '<span class="comment-staff-pill">Internal Staff Note</span>'
        : "";
      var cardMod = c.is_staff_only_note ? "comment-card--staff" : "";

      return (
        '<article class="comment-card ' + cardMod + '">' +
          '<div class="comment-card-head">' +
            '<div class="comment-author-row">' +
              '<span class="comment-author-name">' + safeAuthor + '</span>' +
              '<span class="comment-role-badge comment-role--' + roleSlug + '">' + safeRole + '</span>' +
              staffBadge +
            '</div>' +
            '<span class="comment-timestamp" title="' + safeTime + '">' + safeRel + '</span>' +
          '</div>' +
          '<p class="comment-message-text">' + safeMsg + '</p>' +
        '</article>'
      );
    }).join("");
  }

  function setDiscussionFeedback(message, type) {
    var box = document.getElementById("discussionFeedback");
    if (!box) return;
    if (!message) {
      box.textContent = "";
      box.className = "discussion-feedback u-hidden";
      return;
    }
    var safeType = type === "success" ? "success" : "error";
    box.textContent = message;
    box.className = "discussion-feedback discussion-feedback--" + safeType;
  }

  function updateCardCommentCounts(issueId, count) {
    if (typeof document === "undefined" || typeof document.querySelectorAll !== "function") return;
    var nodes = document.querySelectorAll('[data-comment-count-for="' + String(issueId) + '"]');
    nodes.forEach(function (el) {
      el.textContent = String(count);
    });
  }

  function revokeActiveBlobUrls() {
    while (collabState.activeBlobUrls.length > 0) {
      var u = collabState.activeBlobUrls.pop();
      try {
        if (typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
          URL.revokeObjectURL(u);
        }
      } catch (_) {}
    }
  }

  function renderDetailTimelineHtml(status) {
    var s = String(status || "SUBMITTED").toUpperCase();
    var steps = [
      { key: "SUBMITTED", label: "Submitted" },
      { key: "ASSIGNED", label: "Assigned" },
      { key: "IN_PROGRESS", label: "In Progress" },
      { key: "RESOLVED", label: "Resolved" },
      { key: "CLOSED", label: "Closed" },
    ];
    var order = { SUBMITTED: 0, ASSIGNED: 1, IN_PROGRESS: 2, RESOLVED: 3, CLOSED: 4, REOPENED: 2 };
    var currentIdx = order[s] !== undefined ? order[s] : 0;
    return (
      '<div class="issue-timeline detail-timeline" aria-label="Issue status history">' +
      steps.map(function (st, idx) {
        var cls = "";
        if (s === "REOPENED" && st.key === "IN_PROGRESS") cls = "is-reopened";
        else if (idx < currentIdx) cls = "is-done";
        else if (idx === currentIdx) cls = "is-current";
        var line = idx < steps.length - 1
          ? '<span class="timeline-line ' + (idx < currentIdx ? "is-done" : "") + '"></span>'
          : "";
        return (
          '<span class="timeline-step ' + cls + '">' +
            '<span class="timeline-dot"></span>' +
            '<span>' + (s === "REOPENED" && st.key === "IN_PROGRESS" ? "Reopened" : st.label) + '</span>' +
          '</span>' + line
        );
      }).join("") +
      '</div>'
    );
  }

  function renderIssueSummaryHtml(issue) {
    var safeId = Number.isInteger(Number(issue.id)) ? Number(issue.id) : 0;
    var statusSlug = String(issue.status || "submitted").toLowerCase().replace(/[^a-z0-9_-]/g, "");
    var prioritySlug = String(issue.priority || "medium").toLowerCase().replace(/[^a-z0-9_-]/g, "");
    var updatedIso = issue.closed_at || issue.resolved_at || issue.created_at;
    var unreadForIssue = collabState.notifications.filter(function (n) {
      return Number(n.issue_id) === safeId && !n.is_read;
    }).length;
    var notifBtn = unreadForIssue > 0
      ? '<button type="button" class="btn btn-outline btn-xs detail-mark-alerts-btn" data-collab-action="mark-issue-alerts-read" data-issue-id="' + safeId + '">Mark ' + unreadForIssue + ' alert' + (unreadForIssue === 1 ? "" : "s") + ' read</button>'
      : "";
    var slaBadge = issue.is_sla_breached
      ? '<span class="stitch-badge badge-sla-breached">SLA Breached</span>'
      : "";

    var mediaItems = [];
    if (issue.image_url && /^\/uploads\/[a-zA-Z0-9._-]+$/.test(issue.image_url)) {
      mediaItems.push({ url: issue.image_url, label: "Issue Photo" });
    }
    if (issue.resolution_proof_url && /^\/uploads\/[a-zA-Z0-9._-]+$/.test(issue.resolution_proof_url)) {
      mediaItems.push({ url: issue.resolution_proof_url, label: "Resolution Proof" });
    }
    if (Array.isArray(issue.proof_photos)) {
      issue.proof_photos.forEach(function (p) {
        if (p && p.photo_url && /^\/uploads\/[a-zA-Z0-9._-]+$/.test(p.photo_url)) {
          if (!mediaItems.some(function (m) { return m.url === p.photo_url; })) {
            mediaItems.push({ url: p.photo_url, label: p.photo_type || "Proof" });
          }
        }
      });
    }
    var mediaHtml = mediaItems.length > 0
      ? '<div class="detail-media-grid" id="detailMediaGrid">' +
          mediaItems.map(function (m, idx) {
            return (
              '<div class="detail-media-card">' +
                '<div class="detail-media-label">' + safeEscapeHtml(m.label) + '</div>' +
                '<div class="detail-media-slot" data-protected-media-url="' + safeEscapeHtml(m.url) + '" data-media-idx="' + idx + '">' +
                  '<span class="chart-card-sub">Loading image…</span>' +
                '</div>' +
              '</div>'
            );
          }).join("") +
        '</div>'
      : "";

    var resNoteHtml = issue.resolution_note
      ? '<div class="detail-note-box"><strong>Resolution Note:</strong> ' + safeEscapeHtml(issue.resolution_note) + '</div>'
      : "";

    return (
      '<div class="discussion-summary-top">' +
        '<span class="stitch-ticket-number">#TICKET-' + safeId + '</span>' +
        '<span class="stitch-badge badge-status-' + statusSlug + '">' + safeEscapeHtml(issue.status || "SUBMITTED") + '</span>' +
        '<span class="stitch-badge badge-priority-' + prioritySlug + '">' + safeEscapeHtml(issue.priority || "MEDIUM") + '</span>' +
        '<span class="stitch-badge badge-scope">' + safeEscapeHtml(issue.scope || "DEPARTMENT_ONLY") + '</span>' +
        slaBadge +
        notifBtn +
      '</div>' +
      '<h4 class="discussion-summary-title">' + safeEscapeHtml(issue.title || "Issue") + '</h4>' +
      '<p class="discussion-summary-desc">' + safeEscapeHtml(issue.description || "") + '</p>' +
      renderDetailTimelineHtml(issue.status) +
      '<div class="detail-meta-grid">' +
        '<div><span class="detail-meta-label">Department</span><span class="detail-meta-val">' + safeEscapeHtml(issue.academic_department_name || "Campus") + '</span></div>' +
        '<div><span class="detail-meta-label">Category</span><span class="detail-meta-val">' + safeEscapeHtml(issue.service_trade || "GENERAL") + '</span></div>' +
        '<div><span class="detail-meta-label">Location</span><span class="detail-meta-val">' + safeEscapeHtml(issue.location_room_or_block || "Campus") + '</span></div>' +
        '<div><span class="detail-meta-label">Reporter</span><span class="detail-meta-val">' + safeEscapeHtml(issue.reported_by_name || "User") + ' (' + safeEscapeHtml(issue.reported_by_role || "USER") + ')</span></div>' +
        '<div><span class="detail-meta-label">Assigned Technician</span><span class="detail-meta-val">' + safeEscapeHtml(issue.assigned_technician_name || "Awaiting Dispatch") + '</span></div>' +
        '<div><span class="detail-meta-label">Created / Updated</span><span class="detail-meta-val">' + safeEscapeHtml(formatFullTime(issue.created_at)) + ' / ' + safeEscapeHtml(formatFullTime(updatedIso)) + '</span></div>' +
      '</div>' +
      resNoteHtml +
      mediaHtml
    );
  }

  async function hydrateDetailProtectedMedia(summaryEl) {
    if (!summaryEl || typeof ApiClient === "undefined" || typeof ApiClient.fetchProtectedImageBlobUrl !== "function") return;
    var slots = summaryEl.querySelectorAll("[data-protected-media-url]");
    for (var i = 0; i < slots.length; i++) {
      var slot = slots[i];
      var relUrl = slot.getAttribute("data-protected-media-url");
      try {
        var blobUrl = await ApiClient.fetchProtectedImageBlobUrl(relUrl);
        if (!collabState.activeIssueId) {
          if (typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") URL.revokeObjectURL(blobUrl);
          return;
        }
        collabState.activeBlobUrls.push(blobUrl);
        var img = document.createElement("img");
        img.src = blobUrl;
        img.alt = "Issue attachment";
        img.className = "detail-media-img";
        slot.textContent = "";
        slot.appendChild(img);
      } catch (_) {
        slot.textContent = "Image unavailable or restricted";
      }
    }
  }

  function closeIssueDiscussion() {
    var modal = document.getElementById("issueDiscussionModal");
    if (modal && modal.classList) modal.classList.remove("open");
    collabState.activeIssueId = null;
    revokeActiveBlobUrls();
    setDiscussionFeedback("", "error");
  }

  async function openIssueDiscussion(issueId) {
    var numericId = Number(issueId);
    if (!Number.isInteger(numericId) || numericId <= 0) return;

    var modal = document.getElementById("issueDiscussionModal");
    var summaryEl = document.getElementById("discussionIssueSummary");
    var listEl = document.getElementById("discussionCommentsList");
    var countEl = document.getElementById("discussionCommentsCount");
    var inputEl = document.getElementById("discussionCommentInput");
    var staffRow = document.getElementById("discussionStaffNoteRow");
    var staffCheckbox = document.getElementById("discussionStaffOnlyCheckbox");

    if (!modal || !listEl) return;

    collabState.activeIssueId = numericId;
    setDiscussionFeedback("", "error");
    if (inputEl) inputEl.value = "";
    if (staffCheckbox) staffCheckbox.checked = false;

    var user = typeof ApiClient !== "undefined" && typeof ApiClient.getUser === "function"
      ? ApiClient.getUser()
      : null;
    var userRole = user && user.role ? String(user.role).trim().toUpperCase() : "";
    if (staffRow && staffRow.classList) {
      staffRow.classList.toggle("u-hidden", !STAFF_NOTE_ROLES[userRole]);
    }

    if (summaryEl) {
      summaryEl.innerHTML = '<div class="comments-empty-state">Loading issue details…</div>';
    }
    listEl.innerHTML = '<div class="comments-empty-state">Loading comments…</div>';
    if (countEl) countEl.textContent = "Loading…";

    if (typeof window !== "undefined" && window.CampusFixTheme && typeof window.CampusFixTheme.closeAllPopovers === "function") {
      window.CampusFixTheme.closeAllPopovers(null);
    }

    modal.classList.add("open");

    // Highlight underlying card on the page if present
    var cardEl = document.getElementById("issue-card-" + numericId) || document.getElementById("task-card-" + numericId);
    if (cardEl && typeof cardEl.scrollIntoView === "function") {
      cardEl.scrollIntoView({ behavior: "smooth", block: "center" });
    }

    try {
      var results = await Promise.all([
        ApiClient.getIssueById(numericId),
        ApiClient.getIssueComments(numericId),
      ]);
      var issue = results[0];
      var comments = Array.isArray(results[1]) ? results[1] : [];

      if (collabState.activeIssueId !== numericId) return;

      if (summaryEl && issue) {
        summaryEl.innerHTML = renderIssueSummaryHtml(issue);
        hydrateDetailProtectedMedia(summaryEl);
      }
      listEl.innerHTML = renderCommentsListHtml(comments);
      if (countEl) countEl.textContent = formatMessageCount(comments.length);
      updateCardCommentCounts(numericId, comments.length);
      listEl.scrollTop = listEl.scrollHeight;
    } catch (err) {
      if (summaryEl) {
        summaryEl.innerHTML = '<div class="notif-error-state">Unable to load issue #' + numericId + '.</div>';
      }
      listEl.innerHTML = '<div class="notif-error-state">' + safeEscapeHtml(err && err.message ? err.message : "Failed to load comments.") + '</div>';
      if (countEl) countEl.textContent = formatMessageCount(0);
    }
  }

  async function handleCommentSubmit(event) {
    event.preventDefault();
    var issueId = collabState.activeIssueId;
    if (!issueId) return;

    var inputEl = document.getElementById("discussionCommentInput");
    var staffCheckbox = document.getElementById("discussionStaffOnlyCheckbox");
    var submitBtn = document.getElementById("discussionSubmitBtn");
    var listEl = document.getElementById("discussionCommentsList");
    var countEl = document.getElementById("discussionCommentsCount");

    var message = inputEl ? inputEl.value.trim() : "";
    if (!message) {
      setDiscussionFeedback("Please enter a comment before posting.", "error");
      if (inputEl && typeof inputEl.focus === "function") inputEl.focus();
      return;
    }
    if (message.length > 2000) {
      setDiscussionFeedback("Comment cannot exceed 2000 characters.", "error");
      return;
    }

    var isStaffOnly = Boolean(staffCheckbox && staffCheckbox.checked);
    setDiscussionFeedback("", "error");
    if (submitBtn) {
      submitBtn.disabled = true;
      submitBtn.textContent = "Posting…";
    }

    try {
      await ApiClient.addComment(issueId, message, isStaffOnly);
      if (inputEl) inputEl.value = "";
      if (staffCheckbox) staffCheckbox.checked = false;

      var updatedComments = await ApiClient.getIssueComments(issueId);
      var list = Array.isArray(updatedComments) ? updatedComments : [];
      if (listEl) {
        listEl.innerHTML = renderCommentsListHtml(list);
        listEl.scrollTop = listEl.scrollHeight;
      }
      if (countEl) countEl.textContent = formatMessageCount(list.length);
      updateCardCommentCounts(issueId, list.length);
      setDiscussionFeedback("Comment posted.", "success");
      refreshNotifications(false);
    } catch (err) {
      setDiscussionFeedback(err && err.message ? err.message : "Could not post comment.", "error");
    } finally {
      if (submitBtn) {
        submitBtn.disabled = false;
        submitBtn.textContent = "Post Comment";
      }
    }
  }

  function bindCollaborationEvents() {
    if (typeof document === "undefined" || collabState.bound) return;
    collabState.bound = true;

    document.addEventListener("click", function (event) {
      var target = event && event.target;
      if (!target || typeof target.closest !== "function") return;

      var actionEl = target.closest("[data-collab-action]");
      if (!actionEl) return;

      var action = actionEl.getAttribute("data-collab-action");
      if (action === "open-discussion") {
        var issueId = actionEl.getAttribute("data-issue-id");
        openIssueDiscussion(issueId);
      } else if (action === "close-discussion") {
        closeIssueDiscussion();
      } else if (action === "mark-issue-alerts-read") {
        event.stopPropagation();
        var targetIssueId = Number(actionEl.getAttribute("data-issue-id"));
        var toMark = collabState.notifications.filter(function (n) {
          return Number(n.issue_id) === targetIssueId && !n.is_read;
        });
        Promise.all(toMark.map(function (n) { return handleMarkNotificationRead(n.id); }))
          .then(function () {
            actionEl.remove();
          });
      } else if (action === "mark-all-read") {
        event.stopPropagation();
        handleMarkAllRead();
      } else if (action === "mark-notif-read") {
        event.stopPropagation();
        var notifId = actionEl.getAttribute("data-notif-id");
        handleMarkNotificationRead(notifId);
      } else if (action === "open-notification") {
        var openId = actionEl.getAttribute("data-notif-id");
        var linkedIssue = actionEl.getAttribute("data-issue-id");
        if (openId) handleMarkNotificationRead(openId);
        if (linkedIssue) {
          openIssueDiscussion(linkedIssue);
        }
      }
    });

    document.addEventListener("click", function (event) {
      var target = event && event.target;
      if (!target || typeof target.closest !== "function") return;
      if (target.closest("[data-notif-toggle]")) {
        refreshNotifications(true);
      }
    });

    document.addEventListener("keydown", function (event) {
      if (event && event.key === "Escape") {
        closeIssueDiscussion();
      }
    });

    var form = document.getElementById("discussionCommentForm");
    if (form) {
      form.addEventListener("submit", handleCommentSubmit);
    }

    var modal = document.getElementById("issueDiscussionModal");
    if (modal) {
      modal.addEventListener("click", function (event) {
        if (event.target === modal) {
          closeIssueDiscussion();
        }
      });
    }
  }

  if (typeof document !== "undefined" && typeof document.addEventListener === "function") {
    document.addEventListener("DOMContentLoaded", function () {
      bindCollaborationEvents();
      setTimeout(function () {
        if (typeof ApiClient !== "undefined" && typeof ApiClient.getUser === "function" && ApiClient.getUser()) {
          refreshNotifications(false);
        }
      }, 300);
      if (typeof setInterval === "function" && !collabState.pollTimer) {
        collabState.pollTimer = setInterval(function () {
          if (typeof ApiClient !== "undefined" && typeof ApiClient.getUser === "function" && ApiClient.getUser()) {
            refreshNotifications(false);
          }
        }, 60000);
      }
    });
  }

  var api = {
    refreshNotifications: refreshNotifications,
    openIssueDiscussion: openIssueDiscussion,
    closeIssueDiscussion: closeIssueDiscussion,
    renderNotificationsListHtml: renderNotificationsListHtml,
    renderCommentsListHtml: renderCommentsListHtml,
    renderIssueSummaryHtml: renderIssueSummaryHtml,
    formatRelativeTime: formatRelativeTime,
    formatMessageCount: formatMessageCount,
    safeEscapeHtml: safeEscapeHtml,
  };

  if (typeof window !== "undefined") {
    window.CampusFixCollab = api;
  }
  if (typeof module !== "undefined" && module.exports) {
    module.exports = api;
  }
})();
