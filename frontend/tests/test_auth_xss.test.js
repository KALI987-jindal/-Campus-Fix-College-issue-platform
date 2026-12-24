/**
 * Regression Unit Tests for Stored XSS & Department Option Validation
 * in Authentication Controller (frontend/js/auth.js)
 *
 * Run using: node --test frontend/tests/test_auth_xss.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");

let mockLocalStorage = {};

global.localStorage = {
  getItem: (key) => mockLocalStorage[key] || null,
  setItem: (key, val) => { mockLocalStorage[key] = String(val); },
  removeItem: (key) => { delete mockLocalStorage[key]; },
  clear: () => { mockLocalStorage = {}; },
};

global.window = { location: { href: "", pathname: "/index.html" } };

global.ApiClient = {
  getUser: () => null,
  getDepartments: async () => [],
};

global.document = {
  addEventListener: () => {},
  getElementById: () => null,
};

const authModule = require("../js/auth.js");
const {
  renderDepartmentOptions,
  populateDepartmentDropdown,
  renderRegistrationRoleOptions,
  populateRegistrationRoleDropdown,
  redirectToDashboard,
} = authModule;

describe("Auth Controller Department Dropdown XSS & ID Validation Regression Tests", () => {
  beforeEach(() => {
    global.localStorage.clear();
    global.window.location.href = "";
  });

  test("escapes malicious department names and codes in option labels", () => {
    assert.strictEqual(typeof renderDepartmentOptions, "function", "renderDepartmentOptions must be exported");

    const html = renderDepartmentOptions([
      {
        id: 1,
        name: '<script>alert("xss")</script>',
        code: '<img src=x onerror="alert(1)">',
      },
      {
        id: 2,
        name: "Engineering & Sciences",
        code: 'ENG" & B',
      },
    ]);

    assert.ok(!html.includes("<script>alert"), "Script tag in dept name must be escaped");
    assert.ok(!html.includes('<img src=x'), "Img payload in dept code must be escaped");
    assert.ok(html.includes("&lt;script&gt;alert(&quot;xss&quot;)&lt;/script&gt;"));
    assert.ok(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"));
    assert.ok(html.includes('<option value="2">Engineering &amp; Sciences (ENG&quot; &amp; B)</option>'));
  });

  test("validates department IDs and rejects attribute-breaking or non-numeric IDs", () => {
    const html = renderDepartmentOptions([
      { id: '1" onclick="alert(1)', name: "Injected", code: "INJ" },
      { id: "javascript:alert(1)", name: "JS Scheme", code: "JS" },
      { id: "<script>", name: "Tag ID", code: "TAG" },
      { id: -3, name: "Negative ID", code: "NEG" },
      { id: null, name: "Null ID", code: "NUL" },
      { id: 5, name: "Dental", code: "DEN" },
    ]);

    assert.ok(!html.includes('onclick="alert(1)'), "Malicious ID attribute break must be rejected");
    assert.ok(!html.includes("javascript:alert(1)"), "javascript: ID must be rejected");
    assert.ok(!html.includes('value="-3"'), "Negative ID must be rejected");
    assert.ok(!html.includes('value="null"'), "Null ID must be rejected");
    assert.strictEqual(html.trim(), '<option value="5">Dental (DEN)</option>');
  });

  test("populateDepartmentDropdown sets sanitized innerHTML and preserves redirectToDashboard behavior", () => {
    const selectMock = { innerHTML: "" };
    populateDepartmentDropdown(selectMock, [
      { id: 10, name: "Law Faculty", code: "LAW" },
    ]);

    assert.strictEqual(selectMock.innerHTML, '<option value="10">Law Faculty (LAW)</option>');

    redirectToDashboard("HOD");
    assert.strictEqual(global.window.location.href, "teacher-dashboard.html");
    redirectToDashboard("STUDENT");
    assert.strictEqual(global.window.location.href, "student-dashboard.html");
  });

  test("renderRegistrationRoleOptions shows only STUDENT by default and reveals TEACHER/TECHNICIAN only when allowed", () => {
    assert.strictEqual(typeof renderRegistrationRoleOptions, "function", "renderRegistrationRoleOptions must be exported");

    const prodHtml = renderRegistrationRoleOptions(["STUDENT"]);
    assert.ok(prodHtml.includes('<option value="STUDENT">Student</option>'));
    assert.ok(!prodHtml.includes("TEACHER"));
    assert.ok(!prodHtml.includes("TECHNICIAN"));

    const invalidFallbackHtml = renderRegistrationRoleOptions(["ADMIN", "SUPERVISOR", "HOD", "<script>"]);
    assert.strictEqual(invalidFallbackHtml.trim(), '<option value="STUDENT">Student</option>');

    const demoHtml = renderRegistrationRoleOptions(["STUDENT", "TEACHER", "TECHNICIAN", "ADMIN"]);
    assert.ok(demoHtml.includes('<option value="STUDENT">Student</option>'));
    assert.ok(demoHtml.includes('<option value="TEACHER">Teacher / Faculty</option>'));
    assert.ok(demoHtml.includes('<option value="TECHNICIAN">'));
    assert.ok(!demoHtml.includes("ADMIN"), "ADMIN must never be shown in role dropdown");

    const roleSelectMock = { innerHTML: "" };
    populateRegistrationRoleDropdown(roleSelectMock, ["STUDENT"]);
    assert.strictEqual(roleSelectMock.innerHTML.trim(), '<option value="STUDENT">Student</option>');
  });
});
