/**
 * Phase 34 Regression Tests:
 * Verify zero inline <script> blocks and zero inline event attributes (onclick/onsubmit/etc.)
 * across all 5 HTML pages and dynamic JS templates, while preserving interactive controls,
 * form submissions, role selection, delegated dynamic actions, and non-duplicate listeners.
 *
 * Run with: node --test frontend/tests/test_phase34_no_inline_js.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const HTML_FILES = [
  "index.html",
  "admin-dashboard.html",
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
];

const JS_FILES = [
  "api.js",
  "auth.js",
  "early-guard.js",
  "student.js",
  "teacher.js",
  "staff.js",
  "admin.js",
];

describe("Phase 34: Zero Inline Scripts & Inline Event Handlers", () => {
  test("all five static HTML pages contain no inline <script> blocks and no on* event attributes", () => {
    for (const file of HTML_FILES) {
      const content = fs.readFileSync(path.resolve(__dirname, "..", file), "utf8");
      const inlineScripts = content.match(/<script(?![^>]*\bsrc=)[^>]*>/gi) || [];
      assert.strictEqual(inlineScripts.length, 0, `${file} must have 0 inline <script> blocks`);

      const inlineEvents = content.match(/\son[a-z]+\s*=/gi) || [];
      assert.strictEqual(inlineEvents.length, 0, `${file} must have 0 inline on* attributes: ${inlineEvents}`);
    }
  });

  test("all frontend JS controllers contain no eval/Function and emit no inline on* attributes in templates", () => {
    for (const file of JS_FILES) {
      const content = fs.readFileSync(path.resolve(__dirname, "../js", file), "utf8");
      assert.ok(!/\beval\s*\(/.test(content), `${file} must not call eval()`);
      assert.ok(!/\bnew\s+Function\s*\(/.test(content), `${file} must not use new Function()`);

      const inlineEventMatches = content.match(/\son[a-z]+\s*=/gi) || [];
      assert.strictEqual(
        inlineEventMatches.length,
        0,
        `${file} must not emit inline on* event attributes: ${inlineEventMatches}`
      );
    }
  });

  test("dynamic rendered cards from student.js, teacher.js, and staff.js contain zero inline event handlers", () => {
    let mockStorage = {};
    global.localStorage = {
      getItem: (k) => mockStorage[k] || null,
      setItem: (k, v) => { mockStorage[k] = String(v); },
      removeItem: (k) => { delete mockStorage[k]; },
      clear: () => { mockStorage = {}; },
    };
    global.window = { location: { href: "" } };
    global.document = { addEventListener: () => {}, getElementById: () => null, querySelectorAll: () => [] };
    global.ApiClient = {
      getUser: () => JSON.parse(global.localStorage.getItem("campus_fix_user") || "null"),
      resolveAssetUrl: (p) => `http://127.0.0.1:8000${p}`,
    };

    // Student card + suggestions
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 1, role: "STUDENT" }));
    const studentMod = require("../js/student.js");
    const stuCard = studentMod.renderStitchIssueCard({
      id: 7,
      title: "Fan Fault",
      description: "Noisy",
      scope: "DEPARTMENT_ONLY",
      academic_department_name: "CSE",
      service_trade: "ELECTRICAL",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 1,
      reported_by_name: "Aarav",
      location_room_or_block: "R-101",
      resolution_proof_url: "/uploads/proof7.png",
      upvotes_count: 2,
    });
    assert.ok(!/\son[a-z]+\s*=/i.test(stuCard), "Student card must have no inline on* attributes");
    assert.ok(stuCard.includes('data-student-action="open-verify"'));
    assert.ok(stuCard.includes('data-student-action="toggle-upvote"'));
    assert.ok(stuCard.includes('data-protected-upload="/uploads/proof7.png"'));

    // Teacher card
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 2, role: "HOD", academic_department_id: 1 }));
    const teacherMod = require("../js/teacher.js");
    const teachCard = teacherMod.renderFacultyCard({
      id: 8,
      title: "Projector",
      description: "Dim",
      scope: "FACULTY_ROOM",
      academic_department_id: 1,
      academic_department_name: "CSE",
      service_trade: "IT",
      priority: "LECTURE_CRITICAL",
      status: "RESOLVED",
      reported_by_user_id: 2,
      reported_by_name: "Prof",
      reported_by_role: "HOD",
      location_room_or_block: "LH-1",
      resolution_proof_url: "/uploads/proof8.png",
    });
    assert.ok(!/\son[a-z]+\s*=/i.test(teachCard), "Teacher card must have no inline on* attributes");
    assert.ok(teachCard.includes('data-teacher-action="open-signoff"'));
    assert.ok(teachCard.includes('data-teacher-action="open-reopen"'));

    // Staff card (Assigned tech Start Work + Supervisor Dispatch)
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 42, role: "TECHNICIAN" }));
    const staffMod = require("../js/staff.js");
    const staffCard = staffMod.renderTaskCard({
      id: 9,
      title: "Valve",
      description: "Leak",
      priority: "MEDIUM",
      status: "ASSIGNED",
      academic_department_name: "CSE",
      location_room_or_block: "Block A",
      service_trade: "PLUMBING",
      assigned_technician_id: 42,
      assigned_technician_name: "Ramesh",
    });
    assert.ok(!/\son[a-z]+\s*=/i.test(staffCard), "Staff card must have no inline on* attributes");
    assert.ok(staffCard.includes('data-task-action="start-work"'));
  });
});

describe("Phase 34: Event Listeners, Delegated Actions & Idempotency", () => {
  beforeEach(() => {
    delete require.cache[require.resolve("../js/auth.js")];
    delete require.cache[require.resolve("../js/staff.js")];
    delete require.cache[require.resolve("../js/student.js")];
    delete require.cache[require.resolve("../js/teacher.js")];
    delete require.cache[require.resolve("../js/admin.js")];
  });

  test("auth.js selectRole, password toggle, modal actions, and duplicate-listener guard work cleanly", () => {
    const docListeners = [];
    let activeRoleText = "";
    const passwordInput = { type: "password" };
    const toggleIcon = { textContent: "visibility" };
    const registerModalClasses = new Set();
    const roleDisplayEl = { set textContent(v) { activeRoleText = v; }, get textContent() { return activeRoleText; } };
    const loginEmailEl = { placeholder: "", value: "" };

    global.window = { __CAMPUSFIX_DEMO_MODE: false, location: { pathname: "/index.html" } };
    global.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
    global.ApiClient = { getUser: () => null };
    global.document = {
      addEventListener: (ev, fn) => { docListeners.push({ ev, fn }); },
      querySelectorAll: () => [],
      getElementById: (id) => ({
        "active-role-display": roleDisplayEl,
        loginEmail: loginEmailEl,
        loginPassword: passwordInput,
        passwordToggleIcon: toggleIcon,
        registerModal: {
          classList: {
            add: (c) => registerModalClasses.add(c),
            remove: (c) => registerModalClasses.delete(c),
          },
        },
      }[id] || null),
    };

    const authMod = require("../js/auth.js");
    // Calling bindLoginPageHandlers twice must attach only ONE delegated click listener
    const beforeDocCount = docListeners.length;
    authMod.bindLoginPageHandlers();
    authMod.bindLoginPageHandlers();
    assert.strictEqual(docListeners.length - beforeDocCount, 1, "bindLoginPageHandlers must be idempotent");

    const clickHandler = docListeners[docListeners.length - 1].fn;

    // Simulate clicking Teacher role card
    clickHandler({
      target: {
        closest: (sel) => (sel === ".role-card[data-role-key]" ? { getAttribute: () => "teacher" } : null),
      },
    });
    assert.strictEqual(activeRoleText, "Role: Teacher / Faculty (Selected)");

    // Simulate password toggle click
    clickHandler({
      target: {
        closest: (sel) => (sel === "[data-auth-action]" ? { getAttribute: () => "toggle-password" } : null),
      },
    });
    assert.strictEqual(passwordInput.type, "text");
    assert.strictEqual(toggleIcon.textContent, "visibility_off");

    // Simulate register modal open & close
    clickHandler({
      target: {
        closest: (sel) => (sel === "[data-auth-action]" ? { getAttribute: () => "open-register-modal" } : null),
      },
    });
    assert.ok(registerModalClasses.has("open"));
    clickHandler({
      target: {
        closest: (sel) => (sel === "[data-auth-action]" ? { getAttribute: () => "close-register-modal" } : null),
      },
    });
    assert.ok(!registerModalClasses.has("open"));
  });

  test("staff.js and admin.js attach controls idempotently without duplicate listeners", () => {
    const boundElements = {};
    const makeTrackableEl = (id) => {
      boundElements[id] = { listeners: [] };
      return {
        addEventListener: (ev, fn) => boundElements[id].listeners.push({ ev, fn }),
      };
    };
    const docClickListeners = [];

    global.window = { location: { href: "" }, print: () => {} };
    global.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
    global.ApiClient = { getUser: () => ({ user_id: 1, role: "ADMIN" }) };
    global.document = {
      addEventListener: (ev, fn) => {
        if (ev === "click") docClickListeners.push(fn);
      },
      getElementById: (id) => {
        if (!boundElements[id]) makeTrackableEl(id);
        return {
          addEventListener: (ev, fn) => boundElements[id].listeners.push({ ev, fn }),
        };
      },
    };

    const staffMod = require("../js/staff.js");
    staffMod.setupStaffControls();
    staffMod.setupStaffControls();
    assert.strictEqual(boundElements.refreshTasksBtn.listeners.length, 1);
    assert.strictEqual(boundElements.submitProofBtn.listeners.length, 1);
    assert.strictEqual(boundElements.tasksContainer.listeners.length, 1);

    const adminMod = require("../js/admin.js");
    adminMod.setupAdminControls();
    adminMod.setupAdminControls();
    assert.strictEqual(boundElements.exportAuditBtn.listeners.length, 1);
    assert.strictEqual(boundElements.printAuditBtn.listeners.length, 1);
    // One doc click listener from staff + one from admin
    assert.strictEqual(docClickListeners.length, 2);
  });

  test("student.js form binding and delegated dynamic actions work idempotently", () => {
    const listenersById = {};
    const docClicks = [];
    const suggestionModalClasses = new Set();

    global.window = { location: { href: "" } };
    global.localStorage = { getItem: () => null, setItem: () => {}, removeItem: () => {} };
    global.ApiClient = { getUser: () => ({ user_id: 1, role: "STUDENT" }) };
    global.document = {
      body: { style: {} },
      addEventListener: (ev, fn) => {
        if (ev === "click") docClicks.push(fn);
      },
      getElementById: (id) => {
        if (id === "suggestionModal") {
          return { classList: { add: (c) => suggestionModalClasses.add(c), remove: (c) => suggestionModalClasses.delete(c) } };
        }
        return {
          addEventListener: (ev, fn) => {
            listenersById[id] = listenersById[id] || [];
            listenersById[id].push({ ev, fn });
          },
        };
      },
    };

    const studentMod = require("../js/student.js");
    studentMod.setupStudentControls();
    studentMod.setupStudentControls();
    assert.strictEqual(docClicks.length, 1, "setupStudentControls must bind document click once");
    assert.strictEqual(listenersById.reportIssueForm.length, 1, "reportIssueForm submit bound once");
    assert.strictEqual(listenersById.suggestionForm.length, 1, "suggestionForm submit bound once");

    // Simulate clicking open-suggestion-modal via delegated listener
    docClicks[0]({
      target: {
        closest: (sel) => (sel === "[data-student-action]" ? { getAttribute: () => "open-suggestion-modal" } : null),
      },
    });
    assert.ok(suggestionModalClasses.has("open"));
  });
});
