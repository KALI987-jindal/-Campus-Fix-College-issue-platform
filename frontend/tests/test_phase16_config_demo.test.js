/**
 * Phase 16 Frontend Regression Tests:
 * Configurable API Base URL, Mixed-Content Prevention, and Demo Quick-Login Controls.
 *
 * Run with: node --test frontend/tests/test_phase16_config_demo.test.js
 */

const { test, describe, beforeEach } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

let mockLocalStorage = {};
const mockElements = {};

global.localStorage = {
  getItem: (key) => mockLocalStorage[key] || null,
  setItem: (key, val) => { mockLocalStorage[key] = String(val); },
  removeItem: (key) => { delete mockLocalStorage[key]; },
  clear: () => { mockLocalStorage = {}; },
};

global.window = {
  location: { href: "", protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:5500", pathname: "/index.html" },
};

global.document = {
  addEventListener: () => {},
  getElementById: (id) => mockElements[id] || null,
  querySelector: () => null,
  querySelectorAll: () => [],
};

const ApiClient = require("../js/api.js");

describe("Phase 16 API Base URL & Mixed-Content Protection", () => {
  beforeEach(() => {
    delete global.window.CAMPUSFIX_API_BASE_URL;
    global.window.location = {
      href: "",
      protocol: "http:",
      hostname: "127.0.0.1",
      origin: "http://127.0.0.1:5500",
      pathname: "/index.html",
    };
  });

  test("preserves 127.0.0.1:8000 default for local development", () => {
    assert.strictEqual(typeof ApiClient.getApiOrigin, "function", "ApiClient.getApiOrigin must be exported");
    assert.strictEqual(ApiClient.getApiOrigin(), "http://127.0.0.1:8000");
    assert.strictEqual(ApiClient.getApiBaseUrl(), "http://127.0.0.1:8000/api/v1");
    assert.strictEqual(ApiClient.resolveAssetUrl("/uploads/test.png"), "http://127.0.0.1:8000/uploads/test.png");
  });

  test("uses explicit window.CAMPUSFIX_API_BASE_URL configuration across API and proof asset URLs", () => {
    global.window.CAMPUSFIX_API_BASE_URL = "https://api.campusfix.college.edu/";
    assert.strictEqual(ApiClient.getApiOrigin(), "https://api.campusfix.college.edu");
    assert.strictEqual(ApiClient.getApiBaseUrl(), "https://api.campusfix.college.edu/api/v1");
    assert.strictEqual(
      ApiClient.resolveAssetUrl("/uploads/proof1.png"),
      "https://api.campusfix.college.edu/uploads/proof1.png"
    );

    global.ApiClient = ApiClient;
    const { renderStitchIssueCard } = require("../js/student.js");
    const studentHtml = renderStitchIssueCard({
      id: 1,
      title: "Lamp",
      description: "Desc",
      scope: "DEPARTMENT_ONLY",
      academic_department_name: "CSE",
      service_trade: "ELECTRICAL",
      priority: "MEDIUM",
      status: "RESOLVED",
      reported_by_user_id: 2,
      reported_by_name: "Stu",
      location_room_or_block: "R1",
      resolution_proof_url: "/uploads/proof1.png",
      upvotes_count: 1,
    });
    assert.ok(studentHtml.includes('href="https://api.campusfix.college.edu/uploads/proof1.png"'));
  });

  test("prevents mixed-content HTTP URLs when deployed over HTTPS", () => {
    global.window.location = {
      href: "https://portal.college.edu/student-dashboard.html",
      protocol: "https:",
      hostname: "portal.college.edu",
      origin: "https://portal.college.edu",
      pathname: "/student-dashboard.html",
    };

    assert.strictEqual(ApiClient.getApiOrigin(), "https://portal.college.edu");
    assert.strictEqual(ApiClient.getApiBaseUrl(), "https://portal.college.edu/api/v1");

    // Insecure http:// override must be rejected on HTTPS page to prevent mixed content
    global.window.CAMPUSFIX_API_BASE_URL = "http://insecure.example.com";
    assert.strictEqual(ApiClient.getApiOrigin(), "https://portal.college.edu");
  });
});

describe("Phase 16 Demo Quick-Login Production Safety", () => {
  let demoLoginCalls = [];

  beforeEach(() => {
    demoLoginCalls = [];
    global.window.__CAMPUSFIX_DEMO_MODE = false;
    global.ApiClient = {
      ...ApiClient,
      login: async () => {
        throw new Error("quickDemoLogin must use demoLogin endpoint without hardcoded passwords");
      },
      demoLogin: async (roleKey) => {
        demoLoginCalls.push(roleKey);
        return { role: "STUDENT" };
      },
      getUser: () => null,
    };
    mockElements.instantDemoBtn = { style: { display: "none" }, disabled: true };
    mockElements.demoPassChip = { style: { display: "none" } };
    mockElements.demoPassHint = { style: { display: "none" } };
  });

  test("frontend HTML and JS contain no hardcoded demo passwords", () => {
    const html = fs.readFileSync(path.resolve(__dirname, "../index.html"), "utf8");
    const forbiddenDemoPw = ["col", "lege", "123"].join("");
    assert.ok(!html.includes(forbiddenDemoPw), "index.html must not contain hardcoded demo password");
    assert.ok(!html.includes('id="loginEmail" class="saas-form-input" placeholder="e.g., student.engg@college.edu" value="student.engg@college.edu"'));

    const jsDir = path.resolve(__dirname, "../js");
    for (const fileName of fs.readdirSync(jsDir).filter((n) => n.endsWith(".js"))) {
      const content = fs.readFileSync(path.join(jsDir, fileName), "utf8");
      assert.ok(!content.includes(forbiddenDemoPw), `${fileName} must not contain hardcoded demo password`);
    }
  });

  test("applyDemoModeUI hides demo controls and blocks quickDemoLogin in production mode", async () => {
    const authModule = require("../js/auth.js");
    assert.strictEqual(typeof authModule.applyDemoModeUI, "function", "applyDemoModeUI must be exported");
    assert.strictEqual(typeof authModule.quickDemoLogin, "function", "quickDemoLogin must be exported");

    authModule.applyDemoModeUI(false);
    assert.strictEqual(global.window.__CAMPUSFIX_DEMO_MODE, false);
    assert.strictEqual(mockElements.instantDemoBtn.style.display, "none");
    assert.strictEqual(mockElements.demoPassChip.style.display, "none");
    assert.strictEqual(mockElements.demoPassHint.style.display, "none");

    await authModule.quickDemoLogin("student");
    assert.strictEqual(demoLoginCalls.length, 0, "quickDemoLogin must NOT execute in production mode");

    authModule.applyDemoModeUI(true);
    assert.strictEqual(global.window.__CAMPUSFIX_DEMO_MODE, true);
    assert.strictEqual(mockElements.instantDemoBtn.style.display, "flex");
    assert.strictEqual(mockElements.demoPassChip.style.display, "inline-flex");
    assert.strictEqual(mockElements.demoPassHint.style.display, "inline");

    await authModule.quickDemoLogin("student");
    assert.deepStrictEqual(demoLoginCalls, ["student"], "quickDemoLogin calls demoLogin with roleKey in demo mode");

    await authModule.quickDemoLogin("superadmin");
    assert.strictEqual(demoLoginCalls.length, 1, "quickDemoLogin rejects invalid role keys client-side too");
  });
});
