/**
 * Phase 17 Frontend Regression Tests:
 * Protected Image Fetching (Authorization Bearer header via fetch + Blob URLs)
 * without exposing tokens in image URLs or query parameters.
 *
 * Run with: node --test frontend/tests/test_phase17_protected_images.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");

let mockLocalStorage = {};
let fetchCalls = [];
let openedWindows = [];
let createdBlobs = [];
let revokedBlobs = [];

global.localStorage = {
  getItem: (key) => mockLocalStorage[key] || null,
  setItem: (key, val) => { mockLocalStorage[key] = String(val); },
  removeItem: (key) => { delete mockLocalStorage[key]; },
  clear: () => { mockLocalStorage = {}; },
};

global.window = {
  location: { href: "", protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:5500", pathname: "/student-dashboard.html" },
  open: (url, target, features) => {
    openedWindows.push({ url, target, features });
    return {};
  },
};

global.URL = {
  createObjectURL: (blob) => {
    const id = `blob:http://127.0.0.1:5500/${createdBlobs.length + 1}`;
    createdBlobs.push({ id, blob });
    return id;
  },
  revokeObjectURL: (id) => {
    revokedBlobs.push(id);
  },
};

global.document = {
  addEventListener: () => {},
  getElementById: () => null,
  querySelector: () => null,
};

global.fetch = async (url, options = {}) => {
  fetchCalls.push({ url, options });
  return {
    ok: true,
    status: 200,
    blob: async () => ({ type: "image/png", size: 64 }),
  };
};

const ApiClient = require("../js/api.js");
global.ApiClient = ApiClient;

describe("Phase 17 Protected Image Fetching & Blob Cleanup", () => {
  beforeEach(() => {
    fetchCalls = [];
    openedWindows = [];
    createdBlobs = [];
    revokedBlobs = [];
    global.localStorage.clear();
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 1, role: "STUDENT" }));
  });

  test("ApiClient.fetchProtectedImageBlobUrl sends credentials:include via HttpOnly cookie and never puts tokens in URL or headers", async () => {
    assert.strictEqual(
      typeof ApiClient.fetchProtectedImageBlobUrl,
      "function",
      "ApiClient.fetchProtectedImageBlobUrl must be exported"
    );

    const blobUrl = await ApiClient.fetchProtectedImageBlobUrl("/uploads/fixed_001.png");
    assert.ok(blobUrl.startsWith("blob:"), "Must return an object Blob URL");
    assert.strictEqual(fetchCalls.length, 1);
    assert.strictEqual(fetchCalls[0].url, "http://127.0.0.1:8000/uploads/fixed_001.png");
    assert.strictEqual(fetchCalls[0].options.credentials, "include");
    assert.strictEqual(fetchCalls[0].options.headers, undefined);

    // Cleanup helper must revoke tracked Blob URLs
    assert.strictEqual(typeof ApiClient.revokeProtectedBlobUrls, "function");
    ApiClient.revokeProtectedBlobUrls();
    assert.deepStrictEqual(revokedBlobs, [blobUrl]);
  });

  test("student.js and teacher.js render protected upload links without query tokens and trigger fetch helper", async () => {
    const studentMod = require("../js/student.js");
    const teacherMod = require("../js/teacher.js");

    const stuHtml = studentMod.renderStitchIssueCard({
      id: 5,
      title: "Tap",
      description: "Leak",
      scope: "DEPARTMENT_ONLY",
      academic_department_name: "CSE",
      service_trade: "PLUMBING",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 1,
      reported_by_name: "Aarav",
      location_room_or_block: "A-101",
      resolution_proof_url: "/uploads/proof_stu_5.png",
      upvotes_count: 1,
    });
    assert.ok(stuHtml.includes('data-protected-upload="/uploads/proof_stu_5.png"'));
    assert.ok(!stuHtml.includes("secret-bearer-jwt"));

    const teachHtml = teacherMod.renderFacultyCard({
      id: 6,
      title: "AC",
      description: "Warm",
      scope: "FACULTY_ROOM",
      academic_department_id: 1,
      academic_department_name: "CSE",
      service_trade: "ELECTRICAL",
      priority: "HIGH",
      status: "RESOLVED",
      reported_by_user_id: 2,
      reported_by_name: "Teacher",
      reported_by_role: "TEACHER",
      location_room_or_block: "Cabin 2",
      resolution_proof_url: "/uploads/proof_teach_6.png",
    });
    assert.ok(teachHtml.includes('data-protected-upload="/uploads/proof_teach_6.png"'));
    assert.ok(!teachHtml.includes("secret-bearer-jwt"));

    assert.strictEqual(typeof ApiClient.openProtectedImage, "function");
    let prevented = false;
    await ApiClient.openProtectedImage(
      { preventDefault: () => { prevented = true; } },
      "/uploads/proof_stu_5.png"
    );
    assert.strictEqual(prevented, true);
    assert.strictEqual(openedWindows.length, 1);
    assert.ok(openedWindows[0].url.startsWith("blob:"));
    assert.ok(openedWindows[0].features.includes("noopener"));
  });
});
