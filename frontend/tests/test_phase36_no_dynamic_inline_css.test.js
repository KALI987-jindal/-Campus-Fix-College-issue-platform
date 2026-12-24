/**
 * Phase 36 Regression Tests:
 * Verify zero dynamic HTML template style="..." attributes, zero setAttribute("style", ...)
 * or cssText usage, full CSS class coverage, zero duplicate selectors in utilities/dashboard CSS,
 * and intact dynamic rendering, progress bars, visibility toggles, and delegated actions.
 *
 * Run with: node --test frontend/tests/test_phase36_no_dynamic_inline_css.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND_DIR = path.resolve(__dirname, "..");

const JS_FILES = [
  "api.js",
  "auth.js",
  "early-guard.js",
  "student.js",
  "teacher.js",
  "staff.js",
  "admin.js",
];

const CSS_FILES = [
  "css/style.css",
  "css/components.css",
  "css/dashboard.css",
  "css/utilities.css",
];

function readFrontend(relPath) {
  return fs.readFileSync(path.join(FRONTEND_DIR, relPath), "utf8");
}

describe("Phase 36: Zero Dynamic Template Inline CSS", () => {
  test("no frontend JS file contains template style= attributes, setAttribute('style'), cssText, eval, or new Function", () => {
    for (const file of JS_FILES) {
      const src = readFrontend(path.join("js", file));

      // Check HTML tag attributes in templates (avoid matching prose text by inspecting tag syntax)
      const htmlTagStyleMatches = src.match(/<[a-zA-Z0-9-]+[^>]*\sstyle\s*=\s*["'][^"']*["'][^>]*>/g) || [];
      assert.strictEqual(
        htmlTagStyleMatches.length,
        0,
        `${file} must contain 0 HTML template tags with style="..." attributes, found: ${htmlTagStyleMatches.join(" | ")}`
      );

      // Direct style= attribute token check inside template strings
      const rawStyleAttrMatches = src.match(/\sstyle\s*=\s*["']/g) || [];
      assert.strictEqual(
        rawStyleAttrMatches.length,
        0,
        `${file} must contain 0 style= attribute tokens`
      );

      assert.ok(
        !/setAttribute\s*\(\s*["']style["']/i.test(src),
        `${file} must not call setAttribute("style", ...)`
      );
      assert.ok(!/\.style\.cssText\b/.test(src), `${file} must not assign .style.cssText`);
      assert.ok(!/\beval\s*\(/.test(src), `${file} must not call eval()`);
      assert.ok(!/\bnew\s+Function\s*\(/.test(src), `${file} must not use new Function()`);
    }
  });

  test("all static CSS class tokens emitted in JS templates exist in external CSS without duplicate selectors", () => {
    const definedClasses = new Set();
    for (const cssFile of CSS_FILES) {
      const css = readFrontend(cssFile);
      const matches = css.match(/\.([a-zA-Z_-][a-zA-Z0-9_-]*)/g) || [];
      for (const m of matches) {
        definedClasses.add(m.slice(1));
      }
    }

    // Confirm no duplicate top-level selectors in utilities.css and dashboard.css
    for (const cssFile of ["css/utilities.css", "css/dashboard.css"]) {
      const css = readFrontend(cssFile);
      const seen = new Map();
      const ruleHeads = css.match(/^[.#][^{\n]+\{/gm) || [];
      for (const head of ruleHeads) {
        const norm = head.slice(0, -1).replace(/\s+/g, " ").trim();
        seen.set(norm, (seen.get(norm) || 0) + 1);
      }
      const dups = [...seen.entries()].filter(([, count]) => count > 1);
      assert.deepStrictEqual(dups, [], `${cssFile} must not have duplicate top-level selectors`);
    }

    const preExistingAllowlist = new Set([
      "material-symbols-outlined",
      "font-bold",
      "vote-num",
      "badge-status-",
    ]);

    for (const file of ["admin.js", "staff.js", "student.js", "teacher.js"]) {
      const src = readFrontend(path.join("js", file)).replace(/\$\{[^}]*\}/g, " ");
      const classAttrs = src.match(/<[a-zA-Z0-9-]+[^>]*\bclass="([^"]*)"/g) || [];
      for (const tag of classAttrs) {
        const cm = tag.match(/\bclass="([^"]*)"/);
        if (!cm) continue;
        for (const cls of cm[1].split(/\s+/).filter(Boolean)) {
          if (cls.startsWith("--")) continue;
          assert.ok(
            definedClasses.has(cls) || preExistingAllowlist.has(cls),
            `${file} emits undefined template class "${cls}"`
          );
        }
      }
    }
  });
});

describe("Phase 36: Dynamic Rendering & Behavior Verification", () => {
  const mockElements = {};
  let mockStorage = {};

  beforeEach(() => {
    mockStorage = {};
    for (const k of Object.keys(mockElements)) delete mockElements[k];

    delete require.cache[require.resolve("../js/admin.js")];
    delete require.cache[require.resolve("../js/staff.js")];
    delete require.cache[require.resolve("../js/student.js")];
    delete require.cache[require.resolve("../js/teacher.js")];

    global.localStorage = {
      getItem: (k) => mockStorage[k] || null,
      setItem: (k, v) => { mockStorage[k] = String(v); },
      removeItem: (k) => { delete mockStorage[k]; },
      clear: () => { mockStorage = {}; },
    };
    global.window = { location: { href: "" }, print: () => {} };
    global.document = {
      body: { style: {} },
      addEventListener: () => {},
      getElementById: (id) => mockElements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    global.ApiClient = {
      getUser: () => JSON.parse(global.localStorage.getItem("campus_fix_user") || "null"),
      resolveAssetUrl: (p) => `http://127.0.0.1:8000${p}`,
    };
  });

  test("admin.js renders league table progress bars and broadcasts with 0 inline styles", async () => {
    mockElements.deptLeagueTbody = { innerHTML: "" };
    mockElements.broadcastListContainer = { innerHTML: "" };
    global.ApiClient.getBroadcasts = async () => [
      { title: "Power Check", scope: "CAMPUS", message: "Maintenance at 5 PM", created_at: "2026-12-16T10:00:00Z" },
    ];
    const adminMod = require("../js/admin.js");

    adminMod.renderDeptLeagueTable([
      { name: "Computer Science", code: "CSE", total: 10, resolved: 9, open: 1, rate_percent: 90 },
      { name: "Mechanical", code: "MECH", total: 0, resolved: 0, open: 0, rate_percent: null },
      { name: "Civil", code: "CIV", total: 5, resolved: 1, open: 4, rate_percent: 20 },
    ]);

    const leagueHtml = mockElements.deptLeagueTbody.innerHTML;
    assert.ok(!/\bstyle\s*=/i.test(leagueHtml), "League table HTML must contain zero style= attributes");
    assert.ok(leagueHtml.includes('<progress class="league-progress league-progress--success" value="90" max="100"'));
    assert.ok(leagueHtml.includes('<progress class="league-progress league-progress--muted" value="0" max="100"'));
    assert.ok(leagueHtml.includes('<progress class="league-progress league-progress--danger" value="20" max="100"'));

    await adminMod.loadBroadcasts();
    const bcHtml = mockElements.broadcastListContainer.innerHTML;
    assert.ok(!/\bstyle\s*=/i.test(bcHtml), "Broadcast list HTML must contain zero style= attributes");
    assert.ok(bcHtml.includes("broadcast-item-card"));
  });

  test("teacher.js renders HOD console, emergency banner, sign-off, private quarters, and faculty cards with 0 inline styles", () => {
    global.localStorage.setItem(
      "campus_fix_user",
      JSON.stringify({
        user_id: 2,
        full_name: "Prof. Meera",
        role: "HOD",
        academic_department_id: 1,
        academic_department_name: "Engineering",
      })
    );

    mockElements.hodDepartmentConsoleContainer = { style: {}, innerHTML: "" };
    mockElements.lectureDisruptionContainer = { innerHTML: "" };
    mockElements.signOffContainer = { innerHTML: "" };
    mockElements.facultyRoomListContainer = { innerHTML: "" };

    const teacherMod = require("../js/teacher.js");
    teacherMod.setLoadedIssuesForTest([
      {
        id: 1,
        title: "AC Failure",
        description: "No cooling",
        scope: "FACULTY_ROOM",
        academic_department_id: 1,
        academic_department_name: "Engineering",
        service_trade: "HVAC",
        priority: "HIGH",
        status: "RESOLVED",
        reported_by_user_id: 2,
        reported_by_name: "Prof. Meera",
        reported_by_role: "HOD",
        location_room_or_block: "Suite 201",
        resolution_proof_url: "/uploads/proof1.png",
        resolution_note: "Fixed compressor",
        created_at: "2026-12-16T10:00:00Z",
      },
    ]);

    teacherMod.renderHODConsoleIfApplicable();
    assert.strictEqual(mockElements.hodDepartmentConsoleContainer.style.display, "block");
    const hodHtml = mockElements.hodDepartmentConsoleContainer.innerHTML;
    assert.ok(!/\bstyle\s*=/i.test(hodHtml), "HOD console must emit 0 inline style attributes");
    assert.ok(hodHtml.includes('<progress class="hod-progress" value="100" max="100"'));
    assert.ok(hodHtml.includes('data-teacher-action="open-lc-modal"'));

    teacherMod.renderLectureDisruptionBanner();
    assert.ok(!/\bstyle\s*=/i.test(mockElements.lectureDisruptionContainer.innerHTML));
    assert.ok(mockElements.lectureDisruptionContainer.innerHTML.includes("emergency-ok-banner"));

    teacherMod.renderSignOffSection();
    assert.ok(!/\bstyle\s*=/i.test(mockElements.signOffContainer.innerHTML));
    assert.ok(mockElements.signOffContainer.innerHTML.includes('data-teacher-action="open-signoff"'));

    teacherMod.renderPrivateQuartersPanel();
    assert.ok(!/\bstyle\s*=/i.test(mockElements.facultyRoomListContainer.innerHTML));
    assert.ok(mockElements.facultyRoomListContainer.innerHTML.includes("quarters-item-card"));
  });

  test("student.js and staff.js dynamic cards and suggestions emit 0 inline styles while keeping actions", async () => {
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 1, role: "STUDENT", academic_department_id: 1 }));
    global.ApiClient.getIssues = async () => [];
    global.ApiClient.getSuggestions = async () => [
      { id: 3, title: "EV Charging", description: "Install chargers", category: "GREEN", status: "APPROVED", upvotes_count: 8 },
    ];
    mockElements.deptIssuesContainer = { innerHTML: "" };
    mockElements.campusIssuesContainer = { innerHTML: "" };
    mockElements.suggestionsContainer = { innerHTML: "" };

    const studentMod = require("../js/student.js");
    const cardHtml = studentMod.renderStitchIssueCard({
      id: 21,
      title: "Water Cooler",
      description: "Leaking",
      scope: "CAMPUS_WIDE",
      service_trade: "PLUMBING",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 1,
      reported_by_name: "Aarav",
      location_room_or_block: "Block C",
      resolution_proof_url: "/uploads/proof21.png",
      star_rating: 5,
      upvotes_count: 14,
    });
    assert.ok(!/\bstyle\s*=/i.test(cardHtml), "Student card must emit 0 style= attributes");
    assert.ok(cardHtml.includes('data-student-action="toggle-upvote"'));
    assert.ok(cardHtml.includes('data-student-action="open-verify"'));
    assert.ok(cardHtml.includes("rating-gold-label"));

    await studentMod.loadAllDashboardData();
    assert.ok(!/\bstyle\s*=/i.test(mockElements.suggestionsContainer.innerHTML));
    assert.ok(mockElements.suggestionsContainer.innerHTML.includes("stitch-badge-emerald"));

    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 42, role: "TECHNICIAN" }));
    const staffMod = require("../js/staff.js");
    const taskHtml = staffMod.renderTaskCard({
      id: 55,
      title: "Projector Mount",
      description: "Loose bracket",
      priority: "LECTURE_CRITICAL",
      status: "ASSIGNED",
      academic_department_name: "CSE",
      location_room_or_block: "LH-2",
      service_trade: "IT",
      assigned_technician_id: 42,
      assigned_technician_name: "Vikram",
    });
    assert.ok(!/\bstyle\s*=/i.test(taskHtml), "Staff card must emit 0 style= attributes");
    assert.ok(taskHtml.includes('data-task-action="start-work"'));
  });
});
