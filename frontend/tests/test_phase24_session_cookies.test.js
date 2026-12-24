/**
 * Phase 24 Frontend Regression Tests:
 * HttpOnly Cookie Session Flow, Zero JWTs in localStorage, CSRF Header Attachment,
 * Server Logout, and Redirect-Loop Prevention.
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");

let mockLocalStorage = {};
let mockCookies = "";
let fetchCalls = [];
let mockLocation = { href: "", pathname: "/student-dashboard.html", protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:5500" };

global.localStorage = {
  getItem: (key) => (Object.prototype.hasOwnProperty.call(mockLocalStorage, key) ? mockLocalStorage[key] : null),
  setItem: (key, val) => { mockLocalStorage[key] = String(val); },
  removeItem: (key) => { delete mockLocalStorage[key]; },
  clear: () => { mockLocalStorage = {}; },
};

global.window = {
  location: mockLocation,
};

global.document = {
  addEventListener: () => {},
  getElementById: () => null,
  querySelector: () => null,
  get cookie() { return mockCookies; },
  set cookie(val) { mockCookies = val; },
};

global.fetch = async (url, options = {}) => {
  fetchCalls.push({ url, options });
  if (url.endsWith("/auth/login")) {
    mockCookies = "campus_fix_csrf=csrf-tok-abc";
    return {
      ok: true,
      status: 200,
      json: async () => ({
        authenticated: true,
        user_id: 1,
        full_name: "Aarav Sharma",
        email: "student.engg@college.edu",
        role: "STUDENT",
        academic_department_id: 1,
        academic_department_name: "Engineering",
        trade_specialty: null,
        csrf_token: "csrf-tok-abc",
      }),
    };
  }
  if (url.endsWith("/auth/logout")) {
    mockCookies = "";
    return { ok: true, status: 200, json: async () => ({ message: "Logged out" }) };
  }
  if (url.endsWith("/auth/csrf")) {
    mockCookies = "campus_fix_csrf=csrf-from-endpoint";
    return { ok: true, status: 200, json: async () => ({ csrf_token: "csrf-from-endpoint" }) };
  }
  if (url.endsWith("/issues")) {
    return { ok: true, status: 200, json: async () => [] };
  }
  return { ok: false, status: 401, json: async () => ({ detail: "Expired" }) };
};

const ApiClient = require("../js/api.js");

describe("Phase 24 Cookie Session & CSRF Frontend Integration", () => {
  beforeEach(() => {
    mockLocalStorage = {};
    mockCookies = "";
    fetchCalls = [];
    mockLocation.href = "";
    mockLocation.pathname = "/student-dashboard.html";
    if (typeof ApiClient.clearCsrfToken === "function") {
      ApiClient.clearCsrfToken();
    }
  });

  test("ApiClient.login sends credentials:include and NEVER stores any JWT in localStorage", async () => {
    await ApiClient.login("student.engg@college.edu", "college123");

    assert.strictEqual(fetchCalls.length, 1);
    assert.strictEqual(fetchCalls[0].options.credentials, "include");
    assert.strictEqual(global.localStorage.getItem("campus_fix_token"), null);

    const storedUserRaw = global.localStorage.getItem("campus_fix_user");
    assert.ok(storedUserRaw, "Display user metadata should be saved");
    const storedUser = JSON.parse(storedUserRaw);
    assert.strictEqual(storedUser.access_token, undefined);
    assert.strictEqual(storedUser.csrf_token, undefined);
    assert.strictEqual(storedUser.role, "STUDENT");
  });

  test("State-changing requests attach credentials:include and X-CSRF-Token without Authorization Bearer", async () => {
    await ApiClient.login("student.engg@college.edu", "college123");
    fetchCalls = [];

    await ApiClient.createIssue({ title: "Broken light" });
    assert.strictEqual(fetchCalls.length, 1);
    const req = fetchCalls[0];
    assert.strictEqual(req.options.credentials, "include");
    assert.strictEqual(req.options.headers["X-CSRF-Token"], "csrf-tok-abc");
    assert.strictEqual(req.options.headers.Authorization, undefined);
  });

  test("Cross-origin or reloaded page fetches /auth/csrf when cookie is not readable in document.cookie", async () => {
    mockCookies = ""; // Simulate cross-subdomain HttpOnly/cookie isolation
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 1, role: "STUDENT" }));

    await ApiClient.createIssue({ title: "Needs CSRF refresh" });
    assert.strictEqual(fetchCalls.length, 2);
    assert.ok(fetchCalls[0].url.endsWith("/auth/csrf"));
    assert.strictEqual(fetchCalls[0].options.credentials, "include");
    assert.strictEqual(fetchCalls[1].options.headers["X-CSRF-Token"], "csrf-from-endpoint");
  });

  test("ApiClient.logout calls POST /auth/logout with CSRF and clears local user cache", async () => {
    await ApiClient.login("student.engg@college.edu", "college123");
    fetchCalls = [];

    await ApiClient.logout();
    assert.strictEqual(fetchCalls.length, 1);
    assert.ok(fetchCalls[0].url.endsWith("/auth/logout"));
    assert.strictEqual(fetchCalls[0].options.method, "POST");
    assert.strictEqual(fetchCalls[0].options.credentials, "include");
    assert.strictEqual(fetchCalls[0].options.headers["X-CSRF-Token"], "csrf-tok-abc");
    assert.strictEqual(global.localStorage.getItem("campus_fix_user"), null);
    assert.strictEqual(global.localStorage.getItem("campus_fix_token"), null);
    assert.strictEqual(mockLocation.href, "index.html");
  });

  test("401 on login root '/' clears stale user without infinite reload loop", async () => {
    mockLocation.pathname = "/";
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 1, role: "STUDENT" }));

    await assert.rejects(() => ApiClient.getMe(), /Session expired/);
    assert.strictEqual(global.localStorage.getItem("campus_fix_user"), null);
    assert.strictEqual(mockLocation.href, "");
  });
});
