const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND_DIR = path.resolve(__dirname, "..");
const workspace = require("../js/workspace.js");
const collab = require("../js/collaboration.js");

const DASHBOARD_PAGES = [
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
  "admin-dashboard.html",
];

describe("Phase 65: Unified Workspace, Rich Details, Search, Announcements & Export", () => {
  it("workspace.js strictly obeys CSP rules (zero inline style, on*, eval, new Function)", () => {
    const src = fs.readFileSync(path.join(FRONTEND_DIR, "js", "workspace.js"), "utf8");
    assert.ok(!/\bstyle\s*=\s*["']/i.test(src), "workspace.js must not inject inline style attributes");
    assert.ok(!/\bon[a-z]+\s*=\s*["']/i.test(src), "workspace.js must not inject inline event handlers");
    assert.ok(!/\beval\s*\(/.test(src), "workspace.js must not call eval()");
    assert.ok(!/\bnew\s+Function\b/.test(src), "workspace.js must not use new Function");
  });

  it("all four dashboards load js/workspace.js right after collaboration.js", () => {
    for (const file of DASHBOARD_PAGES) {
      const html = fs.readFileSync(path.join(FRONTEND_DIR, file), "utf8");
      assert.ok(html.includes('src="js/workspace.js"'), `${file} must load js/workspace.js`);
      assert.ok(
        html.indexOf('src="js/collaboration.js"') < html.indexOf('src="js/workspace.js"'),
        `${file} must load collaboration.js before workspace.js`
      );
    }
  });

  it("escapes XSS payloads in search results and announcement cards", () => {
    const searchHtml = workspace.renderSearchResultsHtml([
      {
        id: 42,
        title: '<img src=x onerror="alert(1)"> Broken Door',
        service_trade: "CIVIL_CARPENTRY",
        academic_department_name: '<script>x</script>',
        location_room_or_block: "Room 10",
        status: "SUBMITTED",
        priority: "HIGH",
        created_at: new Date().toISOString(),
      },
    ]);
    assert.ok(!searchHtml.includes("<img"));
    assert.ok(!searchHtml.includes("<script>"));
    assert.ok(searchHtml.includes("&lt;img"));

    const emptySearch = workspace.renderSearchResultsHtml([]);
    assert.ok(emptySearch.includes("No accessible issues match"));

    const studentNotices = workspace.renderAnnouncementsHtml(
      [{ id: 7, title: "<b>Hack</b>", message: "<script>bad()</script>", scope: "ENG", created_at: new Date().toISOString() }],
      "STUDENT"
    );
    assert.ok(!studentNotices.includes("<script>"));
    assert.ok(!studentNotices.includes("data-ws-action=\"edit-notice\""));
    assert.ok(!studentNotices.includes("data-ws-action=\"delete-notice\""));

    const adminNotices = workspace.renderAnnouncementsHtml(
      [{ id: 7, title: "Test", message: "Details", scope: "CAMPUS_WIDE", created_at: new Date().toISOString() }],
      "ADMIN"
    );
    assert.ok(adminNotices.includes('data-ws-action="edit-notice"'));
    assert.ok(adminNotices.includes('data-ws-action="delete-notice"'));
  });

  it("renders rich issue detail summary with timeline, metadata, resolution note, and safe media slots", () => {
    const html = collab.renderIssueSummaryHtml({
      id: 99,
      title: "AC Leak <script>bad()</script>",
      description: "Water dripping on desk",
      scope: "DEPARTMENT_ONLY",
      status: "RESOLVED",
      priority: "HIGH",
      service_trade: "ELECTRICAL",
      academic_department_name: "Engineering",
      location_room_or_block: "Lab 205",
      reported_by_name: "Anonymous Student",
      reported_by_role: "STUDENT",
      assigned_technician_name: "Mahesh Electrician",
      resolution_note: "Cleaned drain pipe",
      image_url: "/uploads/safe_pic.png",
      resolution_proof_url: "javascript:alert(1)",
      is_sla_breached: true,
      created_at: new Date().toISOString(),
    });
    assert.ok(html.includes("#TICKET-99"));
    assert.ok(html.includes("issue-timeline"));
    assert.ok(html.includes("SLA Breached"));
    assert.ok(html.includes("Cleaned drain pipe"));
    assert.ok(html.includes('data-protected-media-url="/uploads/safe_pic.png"'));
    assert.ok(!html.includes("javascript:alert"));
    assert.ok(!html.includes("<script>"));
  });

  it("components.css defines light, dark, and responsive rules for Phase 65 workspace", () => {
    const css = fs.readFileSync(path.join(FRONTEND_DIR, "css", "components.css"), "utf8");
    assert.ok(css.includes(".ws-topbar-btn"));
    assert.ok(css.includes(".ws-modal-wide"));
    assert.ok(css.includes(".detail-meta-grid"));
    assert.ok(css.includes('[data-theme="dark"] .ws-topbar-btn'));
    assert.ok(css.includes("@media (max-width: 900px)"));
    assert.ok(css.includes("@media (max-width: 768px)"));
    assert.ok(css.includes("@media (max-width: 560px)"));
  });

  it("api.js uses getApiBaseUrl() for CSV/PDF exports (no broken getApiUrl reference)", () => {
    const apiSrc = fs.readFileSync(path.join(FRONTEND_DIR, "js", "api.js"), "utf8");
    assert.ok(apiSrc.includes("${this.getApiBaseUrl()}/issues/export/"));
    assert.ok(!apiSrc.includes("this.getApiUrl("));
  });
});
