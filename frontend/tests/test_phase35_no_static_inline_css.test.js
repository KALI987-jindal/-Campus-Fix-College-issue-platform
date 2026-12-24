/**
 * Phase 35 Regression Tests:
 * Verify zero inline <style> blocks and zero static style="..." attributes across
 * all 5 static HTML pages while ensuring extracted external CSS files, responsive
 * rules, initial hidden states (without !important), and class coverage are intact.
 *
 * Run with: node --test frontend/tests/test_phase35_no_static_inline_css.test.js
 */

const { test, describe } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND_DIR = path.resolve(__dirname, "..");

const HTML_FILES = [
  "index.html",
  "admin-dashboard.html",
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
];

const CSS_FILES = [
  "css/style.css",
  "css/components.css",
  "css/dashboard.css",
  "css/login.css",
  "css/utilities.css",
];

function readFrontend(relPath) {
  return fs.readFileSync(path.join(FRONTEND_DIR, relPath), "utf8");
}

describe("Phase 35: Zero Static HTML Inline CSS", () => {
  test("all five HTML pages contain 0 inline <style> blocks and 0 style= attributes", () => {
    for (const file of HTML_FILES) {
      const html = readFrontend(file);
      const styleTags = html.match(/<style\b[^>]*>/gi) || [];
      assert.strictEqual(styleTags.length, 0, `${file} must have 0 <style> blocks`);

      const styleAttrs = html.match(/\sstyle\s*=\s*["'][^"']*["']/gi) || [];
      assert.strictEqual(
        styleAttrs.length,
        0,
        `${file} must have 0 static style attributes, found: ${styleAttrs.join(", ")}`
      );
    }
  });

  test("all HTML pages link external stylesheets including utilities.css and login.css where needed", () => {
    for (const file of HTML_FILES) {
      const html = readFrontend(file);
      assert.ok(html.includes('href="css/style.css"'), `${file} must link css/style.css`);
      assert.ok(html.includes('href="css/components.css"'), `${file} must link css/components.css`);
      assert.ok(html.includes('href="css/dashboard.css"'), `${file} must link css/dashboard.css`);
      assert.ok(html.includes('href="css/utilities.css"'), `${file} must link css/utilities.css`);

      const utilitiesIdx = html.indexOf('href="css/utilities.css"');
      const dashboardIdx = html.indexOf('href="css/dashboard.css"');
      assert.ok(
        utilitiesIdx > dashboardIdx,
        `${file} must load css/utilities.css after css/dashboard.css`
      );
    }

    const indexHtml = readFrontend("index.html");
    assert.ok(indexHtml.includes('href="css/login.css"'), "index.html must link css/login.css");
    assert.ok(
      indexHtml.indexOf('href="css/utilities.css"') > indexHtml.indexOf('href="css/login.css"'),
      "index.html must load css/utilities.css after css/login.css"
    );

    for (const cssFile of CSS_FILES) {
      assert.ok(
        fs.existsSync(path.join(FRONTEND_DIR, cssFile)),
        `Stylesheet ${cssFile} must exist on disk`
      );
    }
  });

  test("extracted CSS files preserve key login, admin, technician, and responsive rules", () => {
    const loginCss = readFrontend("css/login.css");
    assert.ok(loginCss.includes(".saas-navbar"));
    assert.ok(loginCss.includes(".saas-auth-card"));
    assert.ok(loginCss.includes(".role-cards-stack"));
    assert.ok(loginCss.includes(".role-card"));
    assert.ok(loginCss.includes(".saas-modal-box"));
    assert.ok(loginCss.includes(".hidden-sm"));
    assert.ok(loginCss.includes("@media (max-width: 768px)"));

    const dashboardCss = readFrontend("css/dashboard.css");
    assert.ok(dashboardCss.includes(".league-table"));
    assert.ok(dashboardCss.includes(".admin-kpi-grid"));
    assert.ok(dashboardCss.includes(".admin-layout-grid"));
    assert.ok(dashboardCss.includes(".tech-kpi-grid"));
    assert.ok(dashboardCss.includes(".tech-card-modern"));
    assert.ok(dashboardCss.includes(".tech-meta-grid"));
    assert.ok(dashboardCss.includes(".kpi-card-number.orange"));
    assert.ok(dashboardCss.includes(".kpi-card-number.danger"));
    assert.ok(dashboardCss.includes(".kpi-card-number.purple"));
    assert.ok(dashboardCss.includes("@media (max-width: 1200px)"));
    assert.ok(dashboardCss.includes("@media (max-width: 960px)"));
    assert.ok(dashboardCss.includes("@media (max-width: 900px)"));
    assert.ok(dashboardCss.includes("@media (max-width: 720px)"));
  });

  test("utilities.css avoids !important and preserves initial hidden states cleanly", () => {
    const utilitiesCss = readFrontend("css/utilities.css");
    const utilitiesNoComments = utilitiesCss.replace(/\/\*[\s\S]*?\*\//g, "");
    assert.ok(!utilitiesNoComments.includes("!important"), "utilities.css rules must not use !important");
    assert.match(utilitiesCss, /\.u-hidden\s*\{\s*display:\s*none;\s*\}/);
    assert.ok(utilitiesCss.includes(".u-help-desk-link"));
    assert.ok(utilitiesCss.includes("@media (min-width: 768px)"));
    assert.match(utilitiesCss, /\.tech-role-notice\s*\{[^}]*display:\s*none;/s);

    // Ensure JS-toggled elements keep their initial hidden class
    const hiddenByPage = {
      "index.html": ["demoPassChip", "demoPassHint", "instantDemoBtn", "loginError", "regError"],
      "admin-dashboard.html": ["navUserRole"],
      "student-dashboard.html": [
        "navUserRole",
        "broadcastBanner",
        "issuesFeedContainer",
        "myReportsSection",
        "duplicateWarningBox",
      ],
      "teacher-dashboard.html": [
        "navUserRole",
        "broadcastBanner",
        "hodDepartmentConsoleContainer",
        "lcModalFeedback",
        "frModalFeedback",
        "verifyModalFeedback",
        "reopenModalFeedback",
      ],
      "technician-workboard.html": ["navUserRole", "proofPreviewContainer", "proofStatusMessage"],
    };

    for (const [file, ids] of Object.entries(hiddenByPage)) {
      const html = readFrontend(file);
      for (const id of ids) {
        const tagMatch = html.match(new RegExp(`<[^>]*\\bid=["']${id}["'][^>]*>`, "i"));
        assert.ok(tagMatch, `${file} should contain element #${id}`);
        assert.ok(
          /\bu-hidden\b/.test(tagMatch[0]),
          `${file} #${id} must carry u-hidden class so initial state matches pre-migration`
        );
      }
    }
  });

  test("newly introduced HTML classes are defined in external CSS", () => {
    const definedClasses = new Set();
    for (const cssFile of CSS_FILES) {
      const css = readFrontend(cssFile);
      const matches = css.match(/\.([a-zA-Z_-][a-zA-Z0-9_-]*)/g) || [];
      for (const m of matches) {
        definedClasses.add(m.slice(1));
      }
    }

    const preExistingUnstyledMarkers = new Set([
      "material-symbols-outlined",
      "auth-card-col",
      "login-page-wrapper",
      "role-selection-col",
      "stitch-issues-section",
      "bg-surface-container-lowest",
      "flex",
      "flex-col",
      "gap-space-md",
      "gap-space-sm",
      "justify-between",
      "p-space-lg",
      "pb-space-xs",
      "rounded-xl",
      "shadow-sm",
      "sm:flex-row",
      "sm:items-center",
    ]);

    for (const file of HTML_FILES) {
      const html = readFrontend(file);
      const classAttrs = html.match(/\bclass="([^"]*)"/g) || [];
      for (const attr of classAttrs) {
        const classes = attr.slice(7, -1).split(/\s+/).filter(Boolean);
        for (const cls of classes) {
          assert.ok(
            definedClasses.has(cls) || preExistingUnstyledMarkers.has(cls),
            `${file} uses undefined class "${cls}"`
          );
        }
      }
    }
  });
});
