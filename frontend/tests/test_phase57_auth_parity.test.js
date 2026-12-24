/**
 * Phase 57 Frontend/Backend Authorization Parity Regression Tests
 *
 * Run using: node --test frontend/tests/test_phase57_auth_parity.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");

let mockLocalStorage = {};
const mockElements = {};

function makeMockElement(initial = {}) {
  const classes = new Set(initial.classes || []);
  return {
    innerHTML: "",
    textContent: "",
    disabled: false,
    title: "",
    style: {},
    classList: {
      add: (c) => classes.add(c),
      remove: (c) => classes.delete(c),
      toggle: (c, force) => (force ? classes.add(c) : classes.delete(c)),
      contains: (c) => classes.has(c),
    },
    querySelector: () => null,
    addEventListener: () => {},
    ...initial,
  };
}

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

global.window = { location: { href: "", pathname: "/" } };

global.ApiClient = {
  getUser: () => {
    const s = global.localStorage.getItem("campus_fix_user");
    return s ? JSON.parse(s) : null;
  },
  getToken: () => null,
  getIssues: async () => [],
  getDepartments: async () => [],
  getBroadcasts: async () => [],
  getAdminDashboard: async () => ({ kpis: {}, department_league: [] }),
};

global.document = {
  addEventListener: () => {},
  getElementById: (id) => mockElements[id] || null,
  querySelector: () => null,
};

const teacherModule = require("../js/teacher.js");
const adminModule = require("../js/admin.js");
const studentModule = require("../js/student.js");
const staffModule = require("../js/staff.js");

describe("Phase 57 — Teacher/HOD Verification Authorization Parity", () => {
  const baseIssue = {
    id: 101,
    title: "Projector Fault",
    description: "Flickering lamp",
    scope: "DEPARTMENT_ONLY",
    academic_department_id: 1,
    academic_department_name: "CSE",
    service_trade: "ELECTRICAL",
    priority: "LECTURE_CRITICAL",
    status: "RESOLVED",
    reported_by_user_id: 50,
    reported_by_name: "Student CSE",
    location_room_or_block: "Hall 101",
    created_at: "2026-12-18T10:00:00",
  };

  beforeEach(() => {
    mockLocalStorage = {};
    mockElements.lectureDisruptionContainer = makeMockElement();
    mockElements.signOffContainer = makeMockElement();
    mockElements.facultyRoomListContainer = makeMockElement();
    mockElements.pendingSignOffBadge = makeMockElement();
    mockElements.kpiInProgressCount = makeMockElement();
    mockElements.kpiResolvedCount = makeMockElement();
    mockElements.kpiMyRequestsCount = makeMockElement();
    mockElements.kpiLectureCriticalCount = makeMockElement();
  });

  test("canFacultyVerifyIssue aligns strictly with backend verify_resolution policy", () => {
    assert.strictEqual(typeof teacherModule.canFacultyVerifyIssue, "function");
    const canVerify = teacherModule.canFacultyVerifyIssue;

    // Same-dept TEACHER & HOD -> allowed
    assert.strictEqual(canVerify(baseIssue, { user_id: 11, role: "TEACHER", academic_department_id: 1 }), true);
    assert.strictEqual(canVerify(baseIssue, { user_id: 12, role: "HOD", academic_department_id: 1 }), true);

    // Cross-dept TEACHER & HOD (even on CAMPUS_WIDE issue) -> denied unless reporter
    const campusIssue = { ...baseIssue, scope: "CAMPUS_WIDE", academic_department_id: 1, reported_by_user_id: 50 };
    assert.strictEqual(canVerify(campusIssue, { user_id: 21, role: "TEACHER", academic_department_id: 2 }), false);
    assert.strictEqual(canVerify(campusIssue, { user_id: 22, role: "HOD", academic_department_id: 2 }), false);

    // Original reporter (including `id` alias fallback) -> allowed
    assert.strictEqual(canVerify(baseIssue, { user_id: 50, role: "STUDENT", academic_department_id: 9 }), true);
    assert.strictEqual(canVerify(campusIssue, { id: 50, role: "TEACHER", academic_department_id: 2 }), true);

    // ADMIN and SUPERVISOR override -> allowed
    assert.strictEqual(canVerify(baseIssue, { user_id: 1, role: "ADMIN", academic_department_id: null }), true);
    assert.strictEqual(canVerify(baseIssue, { user_id: 2, role: "SUPERVISOR", academic_department_id: null }), true);

    // Unauthorized roles & null/missing fields -> fail closed (false)
    assert.strictEqual(canVerify(baseIssue, { user_id: 99, role: "STUDENT", academic_department_id: 1 }), false);
    assert.strictEqual(canVerify(baseIssue, { user_id: 77, role: "TECHNICIAN", academic_department_id: null }), false);
    assert.strictEqual(canVerify(baseIssue, { user_id: 88, role: "UNKNOWN", academic_department_id: 1 }), false);
    assert.strictEqual(canVerify({ ...baseIssue, academic_department_id: null }, { user_id: 11, role: "TEACHER", academic_department_id: null }), false);
    assert.strictEqual(canVerify(baseIssue, null), false);
    assert.strictEqual(canVerify(null, { user_id: 1, role: "ADMIN" }), false);
  });

  test("renderPrivateQuartersPanel fails safely when user has no academic_department_id", () => {
    mockLocalStorage.campus_fix_user = JSON.stringify({
      user_id: 30,
      role: "TEACHER",
      academic_department_id: null,
    });
    teacherModule.setLoadedIssuesForTest([
      {
        ...baseIssue,
        id: 202,
        scope: "FACULTY_ROOM",
        status: "SUBMITTED",
        academic_department_id: 1,
      },
    ]);
    teacherModule.renderPrivateQuartersPanel();
    const html = mockElements.facultyRoomListContainer.innerHTML;
    assert.ok(!html.includes("Projector Fault"), "Teacher without department ID must not see dept 1 FACULTY_ROOM issues");
  });

  test("renderFacultyCard, renderSignOffSection, and renderLectureDisruptionBanner stay consistent across roles", () => {
    mockLocalStorage.campus_fix_user = JSON.stringify({
      user_id: 22,
      role: "HOD",
      academic_department_id: 2,
    });
    const crossDeptCampusResolved = {
      ...baseIssue,
      id: 303,
      scope: "CAMPUS_WIDE",
      academic_department_id: 1,
      reported_by_user_id: 50,
      status: "RESOLVED",
    };

    const cardHtml = teacherModule.renderFacultyCard(crossDeptCampusResolved);
    assert.ok(!cardHtml.includes('data-teacher-action="open-signoff"'));

    teacherModule.setLoadedIssuesForTest([crossDeptCampusResolved]);
    teacherModule.renderSignOffSection();
    teacherModule.renderLectureDisruptionBanner();
    assert.ok(!mockElements.signOffContainer.innerHTML.includes('data-teacher-action="open-signoff"'));
    assert.ok(!mockElements.lectureDisruptionContainer.innerHTML.includes('data-teacher-action="open-signoff"'));
  });
});

describe("Phase 57 — Admin Console Role Visibility Parity", () => {
  beforeEach(() => {
    mockElements.exportAuditBtn = makeMockElement();
    mockElements.createBroadcastForm = makeMockElement();
  });

  test("applyAdminRoleVisibility hides ADMIN-only Audit Export from HOD/SUPERVISOR and Broadcast Form from HOD", () => {
    assert.strictEqual(typeof adminModule.applyAdminRoleVisibility, "function");

    // ADMIN sees both
    adminModule.applyAdminRoleVisibility({ role: "ADMIN" });
    assert.strictEqual(mockElements.exportAuditBtn.classList.contains("u-hidden"), false);
    assert.strictEqual(mockElements.exportAuditBtn.disabled, false);
    assert.strictEqual(mockElements.createBroadcastForm.classList.contains("u-hidden"), false);

    // SUPERVISOR sees Broadcast Form, NOT ADMIN-only Audit Export
    adminModule.applyAdminRoleVisibility({ role: "SUPERVISOR" });
    assert.strictEqual(mockElements.exportAuditBtn.classList.contains("u-hidden"), true);
    assert.strictEqual(mockElements.exportAuditBtn.disabled, true);
    assert.strictEqual(mockElements.createBroadcastForm.classList.contains("u-hidden"), false);

    // HOD sees neither ADMIN-only Audit Export nor ADMIN/SUPERVISOR-only Broadcast Form
    adminModule.applyAdminRoleVisibility({ role: "HOD" });
    assert.strictEqual(mockElements.exportAuditBtn.classList.contains("u-hidden"), true);
    assert.strictEqual(mockElements.exportAuditBtn.disabled, true);
    assert.strictEqual(mockElements.createBroadcastForm.classList.contains("u-hidden"), true);

    // Missing/unknown user fails closed
    adminModule.applyAdminRoleVisibility(null);
    assert.strictEqual(mockElements.exportAuditBtn.classList.contains("u-hidden"), true);
    assert.strictEqual(mockElements.createBroadcastForm.classList.contains("u-hidden"), true);
  });
});

describe("Phase 57 — Student & Staff Action Visibility Parity", () => {
  beforeEach(() => {
    mockLocalStorage = {};
  });

  test("Student renderStitchIssueCard exposes verify actions only for RESOLVED issues owned by reporter", () => {
    const resolvedOwn = {
      id: 1,
      title: "Light Flicker",
      description: "Desc",
      scope: "DEPARTMENT_ONLY",
      academic_department_name: "CSE",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 7,
      upvotes_count: 1,
    };

    mockLocalStorage.campus_fix_user = JSON.stringify({ id: 7, role: "STUDENT" });
    assert.ok(studentModule.renderStitchIssueCard(resolvedOwn).includes('data-student-action="open-verify"'));

    mockLocalStorage.campus_fix_user = JSON.stringify({ user_id: 8, role: "STUDENT" });
    assert.ok(!studentModule.renderStitchIssueCard(resolvedOwn).includes('data-student-action="open-verify"'));
  });

  test("Staff renderTaskCard gates assign, start-work, and open-proof strictly by role and assignment", () => {
    const unassignedTask = {
      id: 11,
      title: "Fan Fault",
      description: "Desc",
      location_room_or_block: "Room 1",
      service_trade: "ELECTRICAL",
      priority: "MEDIUM",
      status: "SUBMITTED",
      assigned_technician_id: null,
    };
    const assignedTask = { ...unassignedTask, status: "ASSIGNED", assigned_technician_id: 99 };
    const inProgressTask = { ...unassignedTask, status: "IN_PROGRESS", assigned_technician_id: 99 };

    mockLocalStorage.campus_fix_user = JSON.stringify({ user_id: 5, role: "SUPERVISOR" });
    assert.ok(staffModule.renderTaskCard(unassignedTask).includes('data-task-action="assign"'));
    assert.ok(!staffModule.renderTaskCard(assignedTask).includes('data-task-action="start-work"'));
    assert.ok(staffModule.renderTaskCard(inProgressTask).includes('data-task-action="open-proof"'));

    mockLocalStorage.campus_fix_user = JSON.stringify({ user_id: 99, role: "TECHNICIAN" });
    assert.ok(!staffModule.renderTaskCard(unassignedTask).includes('data-task-action="assign"'));
    assert.ok(staffModule.renderTaskCard(assignedTask).includes('data-task-action="start-work"'));
    assert.ok(staffModule.renderTaskCard(inProgressTask).includes('data-task-action="open-proof"'));
  });
});
