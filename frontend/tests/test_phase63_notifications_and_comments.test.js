/**
 * Phase 63 Tests: Notifications & Issue Discussion System (XSS, Security, Theme Compatibility)
 * Run with: node --test frontend/tests/test_phase63_notifications_and_comments.test.js
 */

const { test, describe } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND_DIR = path.resolve(__dirname, "..");
const DASHBOARD_PAGES = [
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
  "admin-dashboard.html",
];

function readFrontend(relPath) {
  return fs.readFileSync(path.join(FRONTEND_DIR, relPath), "utf8");
}

function loadCollabModule() {
  global.document = {
    addEventListener: () => {},
    getElementById: () => null,
    querySelectorAll: () => [],
  };
  global.window = {};
  delete require.cache[require.resolve("../js/collaboration.js")];
  return require("../js/collaboration.js");
}

describe("Phase 63: Notifications & Comments Frontend", () => {
  test("collaboration.js strictly obeys CSP rules (zero inline style, on*, eval, new Function)", () => {
    const src = readFrontend("js/collaboration.js");
    assert.ok(!/\beval\s*\(/.test(src), "must not call eval()");
    assert.ok(!/\bnew\s+Function\s*\(/.test(src), "must not use new Function()");
    assert.ok(!/\sstyle\s*=\s*["']/i.test(src), "must not emit inline style=");
    assert.ok(!/setAttribute\s*\(\s*["']style["']/i.test(src), "must not call setAttribute('style')");
    assert.ok(!/\son[a-z]+\s*=/i.test(src), "must not emit inline on* event handlers");
  });

  test("all four dashboard HTML pages wire notifications popover, mark-all-read, discussion modal, and preserve theme.js", () => {
    for (const file of DASHBOARD_PAGES) {
      const html = readFrontend(file);
      assert.ok(html.includes('src="js/theme.js"'), `${file} must keep theme.js`);
      assert.ok(html.includes('data-theme-toggle'), `${file} must keep Phase 62 theme toggle`);
      assert.ok(html.includes('src="js/collaboration.js"'), `${file} must load collaboration.js`);
      assert.ok(html.includes('id="notifBadge"'), `${file} must include #notifBadge`);
      assert.ok(html.includes('id="notifPopover"'), `${file} must include #notifPopover`);
      assert.ok(html.includes('id="markAllNotificationsBtn"'), `${file} must include #markAllNotificationsBtn`);
      assert.ok(html.includes('id="issueDiscussionModal"'), `${file} must include #issueDiscussionModal`);
      assert.ok(html.includes('id="discussionCommentForm"'), `${file} must include #discussionCommentForm`);
    }
  });

  test("renderNotificationsListHtml escapes XSS payloads, handles empty state, and marks unread items", () => {
    const collab = loadCollabModule();
    const empty = collab.renderNotificationsListHtml([]);
    assert.ok(empty.includes("no notifications"), "empty state message expected");

    const html = collab.renderNotificationsListHtml([
      {
        id: "comment:42",
        category: "comment",
        title: '<script>alert("t")</script>',
        message: '<img src=x onerror="alert(1)">',
        severity: "critical",
        issue_id: 7,
        created_at: new Date().toISOString(),
        is_read: false,
      },
      {
        id: "broadcast:3",
        category: "broadcast",
        title: "Read Notice",
        message: "Already viewed",
        severity: "info",
        issue_id: null,
        created_at: new Date().toISOString(),
        is_read: true,
      },
    ]);

    assert.ok(!html.includes("<script>"), "script tag must be escaped");
    assert.ok(!html.includes("<img"), "img tag must be escaped");
    assert.ok(html.includes("&lt;script&gt;"));
    assert.ok(html.includes('data-issue-id="7"'));
    assert.ok(html.includes('notif-item--unread'));
    assert.strictEqual((html.match(/Mark read/g) || []).length, 1, "only unread notification shows Mark read");
  });

  test("renderCommentsListHtml escapes author/role/message XSS payloads and displays staff badge", () => {
    const collab = loadCollabModule();
    const empty = collab.renderCommentsListHtml([]);
    assert.ok(empty.includes("No comments yet"), "empty comments state expected");

    const html = collab.renderCommentsListHtml([
      {
        id: 1,
        user_name: 'Alice <b>"X"</b>',
        user_role: "TEACHER",
        message: '<svg onload="alert(2)">Check lab</svg>',
        is_staff_only_note: true,
        created_at: "2026-10-01T10:00:00Z",
      },
    ]);

    assert.ok(!html.includes("<svg"), "svg payload must be escaped");
    assert.ok(!html.includes("<b>"), "html in author name must be escaped");
    assert.ok(html.includes("TEACHER"));
    assert.ok(html.includes("Internal Staff Note"));
    assert.ok(html.includes("comment-card--staff"));
  });

  test("components.css defines light and dark theme styles for notifications and comments", () => {
    const css = readFrontend("css/components.css");
    for (const sel of [
      ".notif-popover-wide",
      ".notif-item--unread",
      ".comments-trigger-btn",
      ".discussion-modal-box",
      ".comment-card--staff",
      '[data-theme="dark"] .notif-item--unread',
      '[data-theme="dark"] .comment-card',
      '[data-theme="dark"] .comment-card--staff',
      '[data-theme="dark"] .comments-trigger-btn',
    ]) {
      assert.ok(css.includes(sel), `components.css must define ${sel}`);
    }
  });

  test("student, teacher, and staff controllers include delegated discussion buttons on cards", () => {
    for (const file of ["js/student.js", "js/teacher.js", "js/staff.js"]) {
      const src = readFrontend(file);
      assert.ok(
        src.includes('data-collab-action="open-discussion"'),
        `${file} must render delegated discussion trigger buttons`
      );
      assert.ok(
        src.includes("data-comment-count-for="),
        `${file} must render live comment count placeholder`
      );
    }
  });
});
