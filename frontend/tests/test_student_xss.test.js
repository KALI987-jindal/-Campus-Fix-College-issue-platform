/**
 * Regression Unit Tests for Stored XSS & URL Validation in Student Dashboard (frontend/js/student.js)
 * Run using: node --test frontend/tests/test_student_xss.test.js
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
  getIssues: async () => {
    throw new Error('<img src=x onerror="alert(1)">');
  },
  getSuggestions: async () => [],
};

// Mock minimal DOM so loadAllDashboardData error path can also be tested
global.document = {
  addEventListener: () => {},
  getElementById: (id) => mockElements[id] || null,
};

const studentModule = require("../js/student.js");
const { renderStitchIssueCard, renderSuggestionsPanel, loadAllDashboardData } = studentModule;

describe("Student Dashboard Stored XSS & Proof URL Regression Tests", () => {
  beforeEach(() => {
    global.localStorage.clear();
    global.localStorage.setItem(
      "campus_fix_user",
      JSON.stringify({ user_id: 1, full_name: "Aarav", role: "STUDENT", academic_department_id: 1 })
    );
    mockElements.deptIssuesContainer = { innerHTML: "" };
  });

  test("escapes HTML/script payloads in resolution_note, academic_department_name, service_trade, and technician name", () => {
    assert.strictEqual(typeof renderStitchIssueCard, "function", "renderStitchIssueCard must be exported");

    const maliciousIssue = {
      id: 10,
      title: "Projector Issue",
      description: "Normal description",
      scope: "DEPARTMENT_ONLY",
      academic_department_name: '<script>alert("dept")</script>',
      service_trade: '<img src=x onerror=alert(2)>',
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 1,
      reported_by_name: "Aarav",
      assigned_technician_name: '<svg onload=alert(3)>',
      location_room_or_block: "Lab 1",
      resolution_note: '<img src=x onerror="alert(1)">',
      resolution_proof_url: "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png",
      upvotes_count: 3,
      user_has_upvoted: false,
      created_at: "2026-12-16T10:00:00",
    };

    const html = renderStitchIssueCard(maliciousIssue);

    assert.ok(!html.includes('<img src=x'), "resolution_note img tag must be escaped");
    assert.ok(!html.includes('<script>alert'), "department script tag must be escaped");
    assert.ok(!html.includes('<svg onload='), "technician name svg tag must be escaped");
    assert.ok(html.includes("&lt;img src=x onerror=&quot;alert(1)&quot;&gt;"), "escaped resolution_note expected");
    assert.ok(html.includes("&lt;script&gt;alert(&quot;dept&quot;)&lt;/script&gt;"), "escaped dept name expected");
  });

  test("rejects javascript:, data:, external, and attribute-breaking proof URLs", () => {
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
      const html = renderStitchIssueCard({
        id: 11,
        title: "Tap Leak",
        description: "Desc",
        scope: "DEPARTMENT_ONLY",
        academic_department_name: "Engineering",
        service_trade: "PLUMBING",
        priority: "MEDIUM",
        status: "RESOLVED",
        reported_by_user_id: 2,
        reported_by_name: "Student",
        location_room_or_block: "Room 101",
        resolution_note: "Fixed",
        resolution_proof_url: badUrl,
        upvotes_count: 0,
      });

      assert.ok(!html.includes("javascript:"), `Must reject javascript URL: ${badUrl}`);
      assert.ok(!html.includes("DATA:text/html"), `Must reject data URL: ${badUrl}`);
      assert.ok(!html.includes("evil.example.com"), `Must reject external URL: ${badUrl}`);
      assert.ok(!html.includes('onclick="alert(1)'), `Must prevent attribute injection: ${badUrl}`);
      assert.ok(!html.includes("<a href="), `Malicious proof URL must not render an anchor: ${badUrl}`);
    }
  });

  test("renders normal text and valid /uploads/ image URLs cleanly", () => {
    const validHtml = renderStitchIssueCard({
      id: 12,
      title: "Water Cooler Filter",
      description: "Cleaned filter cartridge.",
      scope: "CAMPUS_WIDE",
      academic_department_name: "Central Campus",
      service_trade: "PLUMBING",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 1,
      reported_by_name: "Aarav",
      assigned_technician_name: "Suresh Kumar",
      location_room_or_block: "Block A Foyer",
      resolution_note: "Replaced filter & tested flow.",
      resolution_proof_url: "/uploads/303ecc9ed44f42c4980e90d33b613bd9.png",
      upvotes_count: 5,
      user_has_upvoted: true,
    });

    assert.ok(
      validHtml.includes('href="http://127.0.0.1:8000/uploads/303ecc9ed44f42c4980e90d33b613bd9.png"'),
      "Valid /uploads/ proof URL must render clickable link"
    );
    assert.ok(validHtml.includes("View Photo"));
    assert.ok(validHtml.includes("Replaced filter &amp; tested flow."));
    assert.ok(validHtml.includes("Technician: Suresh Kumar"));
  });

  test("escapes error banner message in loadAllDashboardData", async () => {
    assert.strictEqual(typeof loadAllDashboardData, "function", "loadAllDashboardData must be exported");
    await loadAllDashboardData();
    const bannerHtml = mockElements.deptIssuesContainer.innerHTML;
    assert.ok(!bannerHtml.includes("<img src=x"), "Error banner must escape raw HTML");
    assert.ok(bannerHtml.includes("&lt;img src=x"), "Error banner must contain escaped text");
  });

  test("renderSuggestionsPanel sanitizes suggestion IDs and upvote counts", () => {
    assert.strictEqual(typeof renderSuggestionsPanel, "function");
    assert.strictEqual(typeof studentModule.setLoadedSuggestionsForTest, "function");
    mockElements.suggestionsContainer = { innerHTML: "" };
    studentModule.setLoadedSuggestionsForTest([
      {
        id: '1); alert(1); //',
        title: '<script>alert("sugg")</script>',
        description: '<img src=x onerror=alert(2)>',
        status: "UNDER_REVIEW",
        upvotes_count: '5" onclick="alert(3)',
        user_has_upvoted: false,
      },
    ]);
    renderSuggestionsPanel();
    const html = mockElements.suggestionsContainer.innerHTML;
    assert.ok(!html.includes("alert(1)"), "Malicious suggestion id must not inject JS into onclick");
    assert.ok(!html.includes('onclick="alert(3)'), "Malicious upvotes_count must not inject attributes");
    assert.ok(!html.includes("<script>alert"), "Suggestion title must be escaped");
  });
});
