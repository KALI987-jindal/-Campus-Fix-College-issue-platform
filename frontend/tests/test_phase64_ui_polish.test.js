const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND_DIR = path.resolve(__dirname, "..");
const collab = require("../js/collaboration.js");

const ALL_PAGES = [
  "index.html",
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
  "admin-dashboard.html",
];

const DASHBOARD_PAGES = [
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
  "admin-dashboard.html",
];

describe("Phase 64 UI Polish (Grammar, Timeline, CSP Favicon)", () => {
  it("formats comment message counts with proper singular and plural grammar", () => {
    assert.equal(collab.formatMessageCount(0), "0 messages");
    assert.equal(collab.formatMessageCount(1), "1 message");
    assert.equal(collab.formatMessageCount(2), "2 messages");
    assert.equal(collab.formatMessageCount(15), "15 messages");
    assert.equal(collab.formatMessageCount(-3), "0 messages");
  });

  it("uses dynamic singular/plural #discussionCommentsCount container on all dashboards", () => {
    for (const file of DASHBOARD_PAGES) {
      const html = fs.readFileSync(path.join(FRONTEND_DIR, file), "utf8");
      assert.ok(
        html.includes('id="discussionCommentsCount">0 messages</span>'),
        `${file} must render singular/plural-ready #discussionCommentsCount`
      );
      assert.ok(
        !html.includes('<span id="discussionCommentsCount">0</span> messages'),
        `${file} must not hardcode static plural suffix`
      );
    }
  });

  it("ships a same-origin CSP-safe SVG favicon linked from all 5 HTML pages", () => {
    const faviconPath = path.join(FRONTEND_DIR, "favicon.svg");
    assert.ok(fs.existsSync(faviconPath), "frontend/favicon.svg must exist");
    const svg = fs.readFileSync(faviconPath, "utf8");
    assert.ok(svg.includes("<svg"), "favicon.svg must be valid SVG");
    assert.ok(!svg.toLowerCase().includes("<script"), "favicon.svg must not contain script tags");
    assert.ok(!svg.toLowerCase().includes("javascript:"), "favicon.svg must not contain javascript URLs");

    for (const file of ALL_PAGES) {
      const html = fs.readFileSync(path.join(FRONTEND_DIR, file), "utf8");
      assert.ok(
        html.includes('<link rel="icon" type="image/svg+xml" href="favicon.svg">'),
        `${file} must link CSP-safe favicon.svg`
      );
    }
  });

  it("reflows .issue-timeline into a non-clipping 2-column grid on mobile viewports", () => {
    const css = fs.readFileSync(path.join(FRONTEND_DIR, "css", "dashboard.css"), "utf8");
    assert.ok(css.includes("@media (max-width: 560px)"), "dashboard.css must include mobile timeline media query");
    assert.ok(css.includes("grid-template-columns: repeat(2, minmax(0, 1fr))"), "timeline must wrap cleanly in 2 columns on mobile");
    assert.ok(css.includes("overflow-x: visible"), "mobile timeline must not clip with horizontal scroll");
  });
});
