/**
 * Regression Unit Tests for Stored XSS, Proof URL Validation & DOM Escaping
 * in Teacher / HOD Portal Controller (frontend/js/teacher.js)
 *
 * Run using: node --test frontend/tests/test_teacher_xss.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");

let mockLocalStorage = {};
const mockElements = {};

global.localStorage = {
  getItem: (key) => mockLocalStorage[key] || null,
  setItem: (key, val) => { mockLocalStorage[key] = String(val); },
  removeItem: (key) => { delete mockLocalStorage[key]; },
  clear: () => { mockLocalStorage = {}; },
};

global.window = { location: { href: "" } };

global.ApiClient = {
  getUser: () => {
    const s = global.localStorage.getItem("campus_fix_user");
    return s ? JSON.parse(s) : null;
  },
  getToken: () => global.localStorage.getItem("campus_fix_token"),
  getIssues: async () => [],
  getDepartments: async () => [
    { id: 1, name: "Engineering & Tech", code: "ENG" },
    { id: '2" onclick="alert(1)', name: '<script>alert("dept")</script>', code: '<img src=x onerror=alert(2)>' },
  ],
  getBroadcasts: async () => [],
};

global.document = {
  addEventListener: () => {},
  getElementById: (id) => mockElements[id] || null,
};

const teacherModule = require("../js/teacher.js");
const {
  renderFacultyCard,
  renderSignOffSection,
  renderPrivateQuartersPanel,
  renderLectureDisruptionBanner,
  loadDepartmentsDropdown,
  setLoadedIssuesForTest,
} = teacherModule;

describe("Teacher / HOD Portal Stored XSS & Proof URL Regression Tests", () => {
  beforeEach(() => {
    global.localStorage.clear();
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
    mockElements.signOffContainer = { innerHTML: "" };
    mockElements.facultyRoomListContainer = { innerHTML: "" };
    mockElements.lectureDisruptionContainer = { innerHTML: "" };
    mockElements.lcDept = { innerHTML: "" };
    mockElements.frDept = { innerHTML: "" };
  });

  test("renderFacultyCard escapes malicious text in status, priority, reported_by_role, id, and note", () => {
    assert.strictEqual(typeof renderFacultyCard, "function", "renderFacultyCard must be exported");

    const html = renderFacultyCard({
      id: '99" onclick="alert(9)',
      title: '<script>alert("title")</script>',
      description: '<img src=x onerror="alert(1)">',
      scope: "DEPARTMENT_ONLY",
      academic_department_id: 1,
      academic_department_name: '<svg onload=alert(2)>',
      service_trade: '<img src=x onerror=alert(3)>',
      priority: '<script>alert("prio")</script>',
      status: '<img src=x onerror=alert(4)>',
      reported_by_user_id: 2,
      reported_by_name: "Prof. Meera",
      reported_by_role: '<script>alert("role")</script>',
      assigned_technician_name: '<img src=x onerror=alert(5)>',
      location_room_or_block: "Lab 1",
      resolution_note: '<img src=x onerror="alert(6)">',
      resolution_proof_url: "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png",
      created_at: "2026-12-16T10:00:00",
    });

    assert.ok(!html.includes('<script>alert'), "Must escape script tags in all fields");
    assert.ok(!html.includes('<img src=x'), "Must escape img payloads in all fields");
    assert.ok(!html.includes('<svg onload='), "Must escape svg payloads");
    assert.ok(!html.includes('onclick="alert(9)'), "Must sanitize issue id attribute");
    assert.ok(html.includes("&lt;script&gt;alert(&quot;role&quot;)&lt;/script&gt;"));
    assert.ok(html.includes("&lt;img src=x onerror=alert(4)&gt;"));
    assert.ok(html.includes("&lt;script&gt;alert(&quot;prio&quot;)&lt;/script&gt;"));
  });

  test("renderFacultyCard rejects unsafe proof URLs and enforces rel='noopener noreferrer' on valid links", () => {
    const badUrls = [
      "javascript:alert(1)",
      "DATA:text/html,<script>alert(1)</script>",
      "https://evil.example.com/phish.png",
      "//evil.example.com/phish.png",
      '/uploads/ok.png" onclick="alert(1)',
      "/uploads/../etc/passwd",
      "/uploads/bad.svg",
    ];

    for (const badUrl of badUrls) {
      const html = renderFacultyCard({
        id: 15,
        title: "AC Leak",
        description: "Water dripping",
        scope: "DEPARTMENT_ONLY",
        academic_department_id: 1,
        academic_department_name: "Engineering",
        service_trade: "ELECTRICAL",
        priority: "HIGH",
        status: "RESOLVED",
        reported_by_user_id: 2,
        reported_by_name: "Prof. Meera",
        reported_by_role: "HOD",
        location_room_or_block: "Room 201",
        resolution_note: "Cleaned drain pipe",
        resolution_proof_url: badUrl,
        created_at: "2026-12-16T10:00:00",
      });

      assert.ok(!html.includes("javascript:"), `Must reject javascript URL: ${badUrl}`);
      assert.ok(!html.includes("DATA:text/html"), `Must reject data URL: ${badUrl}`);
      assert.ok(!html.includes("evil.example.com"), `Must reject external URL: ${badUrl}`);
      assert.ok(!html.includes('onclick="alert(1)'), `Must prevent attribute break: ${badUrl}`);
      assert.ok(!html.includes("<a href="), `Invalid proof URL must not render an anchor: ${badUrl}`);
    }

    const validHtml = renderFacultyCard({
      id: 16,
      title: "Projector Fixed",
      description: "Bulb replaced",
      scope: "DEPARTMENT_ONLY",
      academic_department_id: 1,
      academic_department_name: "Engineering",
      service_trade: "IT",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 2,
      reported_by_name: "Prof. Meera",
      reported_by_role: "HOD",
      location_room_or_block: "LH-2",
      resolution_note: "Replaced lamp & calibrated",
      resolution_proof_url: "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png",
      created_at: "2026-12-16T10:00:00",
    });

    assert.ok(
      validHtml.includes('href="http://127.0.0.1:8000/uploads/303ecc9ed44f42c4980e90d33b613bd9.png"'),
      "Valid proof URL should still render anchor"
    );
    assert.ok(validHtml.includes('rel="noopener noreferrer"'), "Proof link must include rel='noopener noreferrer'");
    assert.ok(validHtml.includes("Replaced lamp &amp; calibrated"));
  });

  test("renderSignOffSection, renderPrivateQuartersPanel, and renderLectureDisruptionBanner escape fields and proof links", () => {
    assert.strictEqual(typeof setLoadedIssuesForTest, "function", "setLoadedIssuesForTest must be exported");

    setLoadedIssuesForTest([
      {
        id: '20" onmouseover="alert(1)',
        title: '<script>alert("signoff")</script>',
        description: '<img src=x onerror=alert("desc")>',
        scope: "FACULTY_ROOM",
        academic_department_id: 1,
        academic_department_name: "Engineering",
        priority: "LECTURE_CRITICAL",
        status: "RESOLVED",
        reported_by_user_id: 2,
        reported_by_name: '<img src=x onerror=alert("rep")>',
        location_room_or_block: "Faculty Lounge",
        resolution_note: "Done",
        resolution_proof_url: 'javascript:alert(1)',
        created_at: "2026-12-16T10:00:00",
      },
      {
        id: 21,
        title: "Room Door Lock",
        description: "Fixed",
        scope: "FACULTY_ROOM",
        academic_department_id: 1,
        academic_department_name: "Engineering",
        priority: "HIGH",
        status: 'RESOLVED" onmouseover="alert(8)',
        reported_by_user_id: 2,
        reported_by_name: "Prof. Meera",
        location_room_or_block: "Room 302",
        resolution_note: "Changed lock",
        resolution_proof_url: "/uploads/valid_proof_01.jpg",
        created_at: "2026-12-16T10:00:00",
      },
      {
        id: 22,
        title: "Valid Signoff",
        description: "Clean",
        scope: "DEPARTMENT_ONLY",
        academic_department_id: 1,
        academic_department_name: "Engineering",
        priority: "MEDIUM",
        status: "RESOLVED",
        reported_by_user_id: 2,
        reported_by_name: "Prof. Meera",
        location_room_or_block: "Lab 3",
        resolution_note: "Completed",
        resolution_proof_url: "/uploads/valid_proof_02.webp",
        created_at: "2026-12-16T10:00:00",
      },
    ]);

    renderSignOffSection();
    const signOffHtml = mockElements.signOffContainer.innerHTML;
    assert.ok(!signOffHtml.includes("<script>alert"));
    assert.ok(!signOffHtml.includes("<img src=x"));
    assert.ok(!signOffHtml.includes("javascript:alert(1)"));
    assert.ok(!signOffHtml.includes('onmouseover="alert(1)'));
    assert.ok(
      signOffHtml.includes('href="http://127.0.0.1:8000/uploads/valid_proof_02.webp" target="_blank" rel="noopener noreferrer"'),
      "Valid signoff proof link must include rel='noopener noreferrer'"
    );

    renderPrivateQuartersPanel();
    const quartersHtml = mockElements.facultyRoomListContainer.innerHTML;
    assert.ok(!quartersHtml.includes("<script>alert"));
    assert.ok(!quartersHtml.includes('onmouseover="alert(8)'));
    assert.ok(quartersHtml.includes("RESOLVED&quot; onmouseover=&quot;alert(8)"));

    renderLectureDisruptionBanner();
    const bannerHtml = mockElements.lectureDisruptionContainer.innerHTML;
    assert.ok(!bannerHtml.includes("<script>alert"));
    assert.ok(!bannerHtml.includes("<img src=x"));
    assert.ok(!bannerHtml.includes('onmouseover="alert(1)'));
  });

  test("loadDepartmentsDropdown escapes department names/codes and validates IDs", async () => {
    await loadDepartmentsDropdown();
    const optionsHtml = mockElements.lcDept.innerHTML;

    assert.ok(!optionsHtml.includes("<script>alert"));
    assert.ok(!optionsHtml.includes("<img src=x"));
    assert.ok(!optionsHtml.includes('onclick="alert(1)'));
    assert.ok(optionsHtml.includes('<option value="1" selected>Engineering &amp; Tech (ENG)</option>'));
  });
});
