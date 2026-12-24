/**
 * Phase 56 Frontend Regression Tests:
 * 1. Invalid login error propagation vs protected-endpoint 401 session expiration (api.js)
 * 2. Lecture Disruption banner sign-off visibility strictly on RESOLVED + authorized user (teacher.js)
 *
 * Run using: node --test frontend/tests/test_phase56_login_and_banner.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");

let mockLocalStorage = {};
let mockCookies = "";
let mockLocation = {
  href: "",
  pathname: "/index.html",
  protocol: "http:",
  hostname: "127.0.0.1",
  origin: "http://127.0.0.1:3000",
};
const mockElements = {};
let nextFetchResponse = null;

global.localStorage = {
  getItem: (key) =>
    Object.prototype.hasOwnProperty.call(mockLocalStorage, key) ? mockLocalStorage[key] : null,
  setItem: (key, val) => {
    mockLocalStorage[key] = String(val);
  },
  removeItem: (key) => {
    delete mockLocalStorage[key];
  },
  clear: () => {
    mockLocalStorage = {};
  },
};

global.window = { location: mockLocation };

global.document = {
  addEventListener: () => {},
  getElementById: (id) => mockElements[id] || null,
  querySelector: () => null,
  get cookie() {
    return mockCookies;
  },
  set cookie(val) {
    mockCookies = val;
  },
};

global.fetch = async (url, options = {}) => {
  if (typeof nextFetchResponse === "function") {
    return nextFetchResponse(url, options);
  }
  return {
    ok: false,
    status: 401,
    json: async () => ({ detail: "Not authenticated" }),
  };
};

const ApiClient = require("../js/api.js");
global.ApiClient = ApiClient;

const teacherModule = require("../js/teacher.js");
const { renderLectureDisruptionBanner, setLoadedIssuesForTest } = teacherModule;

describe("Phase 56 Bug 1 — Invalid Login Error vs Session Expiration", () => {
  beforeEach(() => {
    mockLocalStorage = {};
    mockCookies = "";
    mockLocation.href = "";
    mockLocation.pathname = "/index.html";
    nextFetchResponse = null;
    if (typeof ApiClient.clearCsrfToken === "function") {
      ApiClient.clearCsrfToken();
    }
  });

  test("Invalid login (401 on /auth/login) surfaces safe backend detail instead of 'Session expired'", async () => {
    nextFetchResponse = async (url) => {
      assert.ok(url.endsWith("/auth/login"));
      return {
        ok: false,
        status: 401,
        json: async () => ({ detail: "Incorrect email or password" }),
      };
    };

    await assert.rejects(
      () => ApiClient.login("student.cse@college.edu", "wrong-password"),
      (err) => {
        assert.strictEqual(err.message, "Incorrect email or password");
        assert.ok(!err.message.includes("Session expired"));
        return true;
      }
    );
    assert.strictEqual(mockLocation.href, "", "Failed login must not trigger expired-session redirect");
  });

  test("Invalid login masks unsafe or missing error detail with a safe generic login message", async () => {
    nextFetchResponse = async () => ({
      ok: false,
      status: 401,
      json: async () => ({
        detail: 'Traceback (most recent call last):\n  File "/app/auth.py", line 42',
      }),
    });

    await assert.rejects(
      () => ApiClient.login("student.cse@college.edu", "wrong-password"),
      (err) => {
        assert.strictEqual(err.message, "Invalid email or password.");
        assert.ok(!err.message.includes("Traceback"));
        return true;
      }
    );
  });

  test("Protected endpoint 401 still clears local user metadata, redirects, and throws 'Session expired'", async () => {
    mockLocation.pathname = "/student-dashboard.html";
    mockLocalStorage.campus_fix_user = JSON.stringify({ user_id: 1, role: "STUDENT" });
    mockLocalStorage.campus_fix_token = "legacy";

    nextFetchResponse = async () => ({
      ok: false,
      status: 401,
      json: async () => ({ detail: "Not authenticated" }),
    });

    await assert.rejects(
      () => ApiClient.getMe(),
      (err) => {
        assert.strictEqual(err.message, "Session expired. Please log in again.");
        return true;
      }
    );
    assert.strictEqual(mockLocalStorage.campus_fix_user, undefined);
    assert.strictEqual(mockLocalStorage.campus_fix_token, undefined);
    assert.strictEqual(mockLocation.href, "index.html");
  });
});

describe("Phase 56 Bug 2 — Lecture Disruption Banner Sign-off Visibility", () => {
  beforeEach(() => {
    mockLocalStorage = {};
    mockLocalStorage.campus_fix_user = JSON.stringify({
      user_id: 10,
      full_name: "Prof. CSE HOD",
      role: "HOD",
      academic_department_id: 1,
      academic_department_name: "Computer Science",
    });
    mockElements.lectureDisruptionContainer = { innerHTML: "" };
  });

  const makeLcIssue = (overrides = {}) => ({
    id: 42,
    title: "Hall 101 AV Failure",
    description: "Projector power tripped mid-lecture",
    scope: "DEPARTMENT_ONLY",
    academic_department_id: 1,
    academic_department_name: "Computer Science",
    priority: "LECTURE_CRITICAL",
    status: "SUBMITTED",
    reported_by_user_id: 10,
    location_room_or_block: "Hall 101",
    created_at: "2026-12-17T10:00:00",
    ...overrides,
  });

  test("SUBMITTED, ASSIGNED, IN_PROGRESS, and REOPENED do NOT render open-signoff button", () => {
    const nonResolvedCases = [
      { status: "SUBMITTED", expectedText: "Awaiting Technician Dispatch" },
      { status: "ASSIGNED", expectedText: "Technician Assigned" },
      { status: "IN_PROGRESS", expectedText: "Repair In Progress" },
      { status: "REOPENED", expectedText: "Rework Requested" },
    ];

    for (const tc of nonResolvedCases) {
      setLoadedIssuesForTest([makeLcIssue({ status: tc.status })]);
      renderLectureDisruptionBanner();
      const html = mockElements.lectureDisruptionContainer.innerHTML;

      assert.ok(
        !html.includes('data-teacher-action="open-signoff"'),
        `${tc.status} lecture disruption must not render actionable open-signoff button`
      );
      assert.ok(
        html.includes(tc.expectedText),
        `${tc.status} banner should show accurate status label '${tc.expectedText}'`
      );
      assert.ok(!/\bstyle\s*=/i.test(html), `${tc.status} banner must avoid inline CSS`);
    }
  });

  test("RESOLVED Lecture Disruption renders open-signoff action for authorized same-dept faculty, reporter, or ADMIN", () => {
    // 1. Same-department HOD (non-reporter)
    setLoadedIssuesForTest([makeLcIssue({ status: "RESOLVED", reported_by_user_id: 99 })]);
    renderLectureDisruptionBanner();
    let html = mockElements.lectureDisruptionContainer.innerHTML;
    assert.ok(html.includes('data-teacher-action="open-signoff"'));
    assert.ok(html.includes('data-issue-id="42"'));

    // 2. Original reporter (TEACHER)
    mockLocalStorage.campus_fix_user = JSON.stringify({
      user_id: 99,
      role: "TEACHER",
      academic_department_id: 2,
    });
    setLoadedIssuesForTest([
      makeLcIssue({ status: "RESOLVED", scope: "CAMPUS_WIDE", academic_department_id: 1, reported_by_user_id: 99 }),
    ]);
    renderLectureDisruptionBanner();
    html = mockElements.lectureDisruptionContainer.innerHTML;
    assert.ok(html.includes('data-teacher-action="open-signoff"'));

    // 3. ADMIN
    mockLocalStorage.campus_fix_user = JSON.stringify({
      user_id: 1,
      role: "ADMIN",
      academic_department_id: null,
    });
    renderLectureDisruptionBanner();
    html = mockElements.lectureDisruptionContainer.innerHTML;
    assert.ok(html.includes('data-teacher-action="open-signoff"'));
  });

  test("RESOLVED cross-department CAMPUS_WIDE Lecture Disruption hides open-signoff from unauthorized TEACHER/HOD", () => {
    mockLocalStorage.campus_fix_user = JSON.stringify({
      user_id: 55,
      role: "TEACHER",
      academic_department_id: 2,
    });
    setLoadedIssuesForTest([
      makeLcIssue({
        status: "RESOLVED",
        scope: "CAMPUS_WIDE",
        academic_department_id: 1,
        reported_by_user_id: 99,
      }),
    ]);

    renderLectureDisruptionBanner();
    const html = mockElements.lectureDisruptionContainer.innerHTML;
    assert.ok(
      !html.includes('data-teacher-action="open-signoff"'),
      "Cross-dept faculty who did not report CAMPUS_WIDE issue must not see sign-off button"
    );
    assert.ok(html.includes("Awaiting"));
  });
});
