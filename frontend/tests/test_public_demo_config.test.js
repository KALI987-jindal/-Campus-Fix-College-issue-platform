/**
 * Netlify Same-Page Public Demo Experience, Proxy Routing & UX Regression Tests.
 *
 * Run with: node --test frontend/tests/test_public_demo_config.test.js
 */

const { test, describe } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");
const vm = require("node:vm");

const configSrc = fs.readFileSync(path.resolve(__dirname, "../js/config.js"), "utf8");
const indexHtml = fs.readFileSync(path.resolve(__dirname, "../index.html"), "utf8");
const redirectsText = fs.readFileSync(path.resolve(__dirname, "../_redirects"), "utf8");

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (cls) => set.add(cls),
    remove: (cls) => set.delete(cls),
    toggle: (cls, force) => {
      if (force === undefined) {
        if (set.has(cls)) set.delete(cls);
        else set.add(cls);
      } else if (force) {
        set.add(cls);
      } else {
        set.delete(cls);
      }
    },
    contains: (cls) => set.has(cls),
  };
}

function makeMemoryStorage() {
  const map = new Map();
  return {
    getItem: (k) => (map.has(k) ? map.get(k) : null),
    setItem: (k, v) => map.set(k, String(v)),
    removeItem: (k) => map.delete(k),
    clear: () => map.clear(),
  };
}

describe("config.js hostname-scoped production & demo proxy URLs", () => {
  const cases = [
    [
      "campusfix-kali.netlify.app",
      undefined,
      undefined,
      "https://campusfix-backend-11kn.onrender.com",
      "https://campusfix-kali.netlify.app/demo-api",
    ],
    [
      "CAMpusfix-kali.netlify.app",
      undefined,
      undefined,
      "https://campusfix-backend-11kn.onrender.com",
      "https://campusfix-kali.netlify.app/demo-api",
    ],
    ["campusfix-demo.onrender.com", undefined, undefined, undefined, undefined],
    ["campusfix-backend-11kn.onrender.com", undefined, undefined, undefined, undefined],
    ["localhost", undefined, undefined, undefined, undefined],
    ["127.0.0.1", undefined, undefined, undefined, undefined],
    ["::1", undefined, undefined, undefined, undefined],
    ["[::1]", undefined, undefined, undefined, undefined],
    ["other-preview.netlify.app", undefined, undefined, undefined, undefined],
    [
      "campusfix-kali.netlify.app",
      "https://custom.example.com",
      "https://custom-demo.example.com",
      "https://custom.example.com",
      "https://custom-demo.example.com",
    ],
  ];

  for (const [host, existingProd, existingDemo, expectedProd, expectedDemo] of cases) {
    test(`host=${host} prod=${existingProd} demo=${existingDemo}`, () => {
      const ctx = { window: { location: { hostname: host } } };
      if (existingProd) ctx.window.CAMPUSFIX_API_BASE_URL = existingProd;
      if (existingDemo) ctx.window.CAMPUSFIX_DEMO_API_BASE_URL = existingDemo;
      vm.runInNewContext(configSrc, ctx);
      assert.strictEqual(ctx.window.CAMPUSFIX_API_BASE_URL, expectedProd);
      assert.strictEqual(ctx.window.CAMPUSFIX_DEMO_API_BASE_URL, expectedDemo);
    });
  }

  test("frontend/_redirects configures same-origin /demo-api proxy rewrite to demo Render backend", () => {
    assert.strictEqual(
      redirectsText.trim(),
      "/demo-api/*  https://campusfix-demo.onrender.com/:splat  200"
    );
  });
});

describe("ApiClient explicit session-scoped demo vs production API routing", () => {
  function setupApiClient(fetchImpl, pathname = "/index.html") {
    global.localStorage = makeMemoryStorage();
    global.sessionStorage = makeMemoryStorage();
    global.window = {
      location: {
        href: `https://campusfix-kali.netlify.app${pathname}`,
        protocol: "https:",
        hostname: "campusfix-kali.netlify.app",
        origin: "https://campusfix-kali.netlify.app",
        pathname,
      },
      CAMPUSFIX_API_BASE_URL: "https://campusfix-backend-11kn.onrender.com",
      CAMPUSFIX_DEMO_API_BASE_URL: "https://campusfix-kali.netlify.app/demo-api",
    };
    global.document = {
      cookie: "",
      addEventListener: () => {},
      querySelector: () => null,
      querySelectorAll: () => [],
      getElementById: () => null,
    };
    global.fetch = fetchImpl;
    delete require.cache[require.resolve("../js/api.js")];
    return require("../js/api.js");
  }

  test("demoLogin routes to demo proxy without changing production URL; normal login/register always use production", async () => {
    const calls = [];
    const ApiClient = setupApiClient(async (url, opts) => {
      calls.push({ url, method: opts && opts.method });
      if (url.endsWith("/auth/demo-login")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ role: "STUDENT", email: "student.engg@college.edu", csrf_token: "demo-csrf" }),
        };
      }
      if (url.endsWith("/auth/login")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ role: "STUDENT", email: "real@college.edu", csrf_token: "prod-csrf" }),
        };
      }
      if (url.endsWith("/auth/register")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ role: "STUDENT", email: "new@college.edu", csrf_token: "prod-csrf-2" }),
        };
      }
      return { ok: true, status: 200, json: async () => [] };
    });

    // Before demo login, API routes strictly to production backend
    assert.strictEqual(ApiClient.getApiOrigin(), "https://campusfix-backend-11kn.onrender.com");
    assert.strictEqual(ApiClient.isDemoSessionActive(), false);

    // Demo login hits /demo-api and activates tab-scoped demo routing
    await ApiClient.demoLogin("student");
    assert.strictEqual(calls[0].url, "https://campusfix-kali.netlify.app/demo-api/api/v1/auth/demo-login");
    assert.strictEqual(global.window.CAMPUSFIX_API_BASE_URL, "https://campusfix-backend-11kn.onrender.com");
    assert.strictEqual(ApiClient.isDemoSessionActive(), true);
    assert.strictEqual(ApiClient.getApiOrigin(), "https://campusfix-kali.netlify.app/demo-api");
    assert.strictEqual(
      ApiClient.resolveAssetUrl("/uploads/sample.png"),
      "https://campusfix-kali.netlify.app/demo-api/uploads/sample.png"
    );

    await ApiClient.getIssues();
    assert.strictEqual(calls[1].url, "https://campusfix-kali.netlify.app/demo-api/api/v1/issues");

    // Normal login clears demo mode and strictly hits production backend
    await ApiClient.login("real@college.edu", "RealPass#2026!");
    assert.strictEqual(calls[2].url, "https://campusfix-backend-11kn.onrender.com/api/v1/auth/login");
    assert.strictEqual(ApiClient.isDemoSessionActive(), false);
    assert.strictEqual(ApiClient.getApiOrigin(), "https://campusfix-backend-11kn.onrender.com");

    // Re-enter demo then test register clears demo mode and hits production
    await ApiClient.demoLogin("admin");
    assert.strictEqual(ApiClient.isDemoSessionActive(), true);
    await ApiClient.register({ full_name: "New", email: "new@college.edu", password: "StrongPassword#2026!", role: "STUDENT" });
    assert.strictEqual(calls[4].url, "https://campusfix-backend-11kn.onrender.com/api/v1/auth/register");
    assert.strictEqual(ApiClient.isDemoSessionActive(), false);
  });

  test("demoLogin handles cold-start timeout, network error, and failed session cleanly without enabling demo mode", async () => {
    const ApiClientNet = setupApiClient(async () => {
      throw new TypeError("Failed to fetch");
    });
    await assert.rejects(
      () => ApiClientNet.demoLogin("teacher"),
      /Unable to reach the demo backend right now/i
    );
    assert.strictEqual(ApiClientNet.isDemoSessionActive(), false);

    const ApiClientTimeout = setupApiClient(async () => {
      const err = new Error("aborted");
      err.name = "AbortError";
      throw err;
    });
    await assert.rejects(
      () => ApiClientTimeout.demoLogin("hod"),
      /taking longer than expected to wake up/i
    );
    assert.strictEqual(ApiClientTimeout.isDemoSessionActive(), false);
  });

  test("expired demo session (401) redirects to index.html?demo=expired and logout clears demo session", async () => {
    const calls = [];
    const ApiClient = setupApiClient(async (url) => {
      calls.push(url);
      if (url.endsWith("/auth/me")) {
        return { ok: false, status: 401, json: async () => ({ detail: "Expired" }) };
      }
      return { ok: true, status: 200, json: async () => ({ message: "ok" }) };
    }, "/student-dashboard.html");

    ApiClient.setDemoSessionActive(true);
    await assert.rejects(() => ApiClient.getMe(), /Demo session expired or the sandbox reset/i);
    assert.strictEqual(ApiClient.isDemoSessionActive(), false);
    assert.strictEqual(global.window.location.href, "index.html?demo=expired");

    ApiClient.setDemoSessionActive(true);
    await ApiClient.logout();
    assert.strictEqual(calls[1], "https://campusfix-kali.netlify.app/demo-api/api/v1/auth/logout");
    assert.strictEqual(ApiClient.isDemoSessionActive(), false);
    assert.strictEqual(global.window.location.href, "index.html");
  });

  test("rejects insecure http:// demo API URL on HTTPS page", () => {
    const ApiClient = setupApiClient(async () => ({ ok: true, status: 200, json: async () => ({}) }));
    global.window.CAMPUSFIX_DEMO_API_BASE_URL = "http://campusfix-demo.onrender.com";
    assert.strictEqual(ApiClient.hasSeparateDemoBackend(), false);
    assert.strictEqual(ApiClient.getDemoApiOrigin(), "https://campusfix-backend-11kn.onrender.com");
  });

  test("simultaneous demo tab and production tab keep user metadata isolated across ApiClient and early-guard", async () => {
    const sharedLocal = makeMemoryStorage();
    const tabASession = makeMemoryStorage();
    const tabBSession = makeMemoryStorage();
    global.window.location.replace = () => {};
    delete require.cache[require.resolve("../js/early-guard.js")];
    const { runEarlyRoleGuard } = require("../js/early-guard.js");

    function loadApiForTab(sess, fetchImpl, pathname = "/index.html") {
      global.localStorage = sharedLocal;
      global.sessionStorage = sess;
      global.window = {
        location: {
          href: `https://campusfix-kali.netlify.app${pathname}`,
          protocol: "https:",
          hostname: "campusfix-kali.netlify.app",
          origin: "https://campusfix-kali.netlify.app",
          pathname,
          replace: (u) => { global.window.location.href = u; },
        },
        CAMPUSFIX_API_BASE_URL: "https://campusfix-backend-11kn.onrender.com",
        CAMPUSFIX_DEMO_API_BASE_URL: "https://campusfix-kali.netlify.app/demo-api",
      };
      global.document = {
        cookie: "",
        addEventListener: () => {},
        querySelector: () => null,
        querySelectorAll: () => [],
        getElementById: () => null,
      };
      global.fetch = fetchImpl;
      delete require.cache[require.resolve("../js/api.js")];
      return require("../js/api.js");
    }

    // Tab B logs in as a real production STUDENT
    const prodApi = loadApiForTab(tabBSession, async () => ({
      ok: true,
      status: 200,
      json: async () => ({ user_id: 42, role: "STUDENT", email: "real.student@college.edu", csrf_token: "prod-csrf" }),
    }));
    await prodApi.login("real.student@college.edu", "RealPass#2026!");
    assert.strictEqual(JSON.parse(sharedLocal.getItem("campus_fix_user")).email, "real.student@college.edu");

    // Tab A logs into Demo ADMIN in parallel — must NOT overwrite shared localStorage
    const demoApi = loadApiForTab(tabASession, async (url) => {
      if (url.endsWith("/auth/demo-login")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ user_id: 6, role: "ADMIN", email: "dean.admin@college.edu", csrf_token: "demo-csrf" }),
        };
      }
      return { ok: true, status: 200, json: async () => ({ message: "ok" }) };
    });
    await demoApi.demoLogin("admin");
    assert.strictEqual(demoApi.getUser().role, "ADMIN");
    assert.strictEqual(demoApi.getUser().email, "dean.admin@college.edu");
    assert.strictEqual(JSON.parse(sharedLocal.getItem("campus_fix_user")).role, "STUDENT");
    assert.strictEqual(JSON.parse(sharedLocal.getItem("campus_fix_user")).email, "real.student@college.edu");

    // Tab A early-guard reads demo sessionStorage (allows admin dashboard, blocks student dashboard)
    let tabAReplaced = null;
    const adminDoc = { querySelector: () => ({ getAttribute: () => "ADMIN,HOD,SUPERVISOR" }) };
    const tabAWin = { location: { replace: (u) => { tabAReplaced = u; } }, sessionStorage: tabASession };
    assert.strictEqual(runEarlyRoleGuard(adminDoc, tabAWin, sharedLocal, tabASession), true);
    assert.strictEqual(tabAReplaced, null);

    // Tab B early-guard reads shared localStorage (allows student dashboard, blocks admin dashboard)
    let tabBReplaced = null;
    const studentDoc = { querySelector: () => ({ getAttribute: () => "STUDENT" }) };
    const tabBWin = { location: { replace: (u) => { tabBReplaced = u; } }, sessionStorage: tabBSession };
    assert.strictEqual(runEarlyRoleGuard(studentDoc, tabBWin, sharedLocal, tabBSession), true);
    assert.strictEqual(runEarlyRoleGuard(adminDoc, tabBWin, sharedLocal, tabBSession), false);
    assert.strictEqual(tabBReplaced, "student-dashboard.html");

    // Demo tab logout clears ONLY Tab A sessionStorage and preserves Tab B production localStorage
    await demoApi.logout();
    assert.strictEqual(tabASession.getItem("campus_fix_demo_session"), null);
    assert.strictEqual(tabASession.getItem("campus_fix_demo_user"), null);
    assert.strictEqual(JSON.parse(sharedLocal.getItem("campus_fix_user")).email, "real.student@college.edu");

    // Demo tab 401 expiry also leaves Tab B production localStorage untouched
    const demoApiExpired = loadApiForTab(tabASession, async (url) => {
      if (url.endsWith("/auth/demo-login")) {
        return {
          ok: true,
          status: 200,
          json: async () => ({ user_id: 6, role: "ADMIN", email: "dean.admin@college.edu", csrf_token: "demo-csrf" }),
        };
      }
      return { ok: false, status: 401, json: async () => ({ detail: "Expired" }) };
    }, "/admin-dashboard.html");
    await demoApiExpired.demoLogin("admin");
    await assert.rejects(() => demoApiExpired.getMe(), /Demo session expired/i);
    assert.strictEqual(tabASession.getItem("campus_fix_demo_user"), null);
    assert.strictEqual(JSON.parse(sharedLocal.getItem("campus_fix_user")).email, "real.student@college.edu");
  });
});

describe("Same-page Start Demo modal, role buttons, and dashboard banners", () => {
  test("index.html includes Start Demo button, same-page 6-role modal, notices, and zero secrets or external Render links", () => {
    assert.ok(indexHtml.includes('id="startDemoBtn"'));
    assert.ok(indexHtml.includes('class="saas-btn-demo-link u-hidden"'));
    assert.ok(indexHtml.includes("Start Demo"));
    assert.ok(indexHtml.includes('id="demoRoleModal"'));
    assert.ok(indexHtml.includes('role="dialog"'));
    assert.ok(indexHtml.includes('aria-modal="true"'));
    assert.ok(indexHtml.includes('id="demoModalStatus"'));
    assert.ok(indexHtml.includes('id="demoModalError"'));
    assert.ok(indexHtml.includes('id="publicDemoNotice"'));
    assert.ok(indexHtml.includes("Public Demo Sandbox — Fictional Data. Changes may reset."));
    assert.ok(!indexHtml.includes('href="https://campusfix-demo.onrender.com"'));
    for (const roleKey of ["student", "teacher", "hod", "supervisor", "technician", "admin"]) {
      assert.ok(indexHtml.includes(`data-demo-role="${roleKey}"`), `Missing demo role card ${roleKey}`);
    }
    const forbiddenDemoPw = ["col", "lege", "123"].join("");
    assert.ok(!indexHtml.includes(forbiddenDemoPw));
  });

  test("startPublicDemoRole shows loading state, disables buttons, redirects on success, and recovers on failure", async () => {
    const roleBtns = ["student", "teacher", "hod", "supervisor", "technician", "admin"].map((r) => ({
      disabled: false,
      classList: makeClassList(),
      getAttribute: (name) => (name === "data-demo-role" ? r : null),
    }));
    const mockElements = {
      demoRoleModal: { classList: makeClassList() },
      demoModalError: { classList: makeClassList(["u-hidden"]), textContent: "" },
      demoModalStatus: { classList: makeClassList(["u-hidden"]) },
      demoModalStatusText: { textContent: "" },
      instantDemoBtn: { style: { display: "none" }, disabled: true },
      demoPassChip: { style: { display: "none" } },
      demoPassHint: { style: { display: "none" } },
      publicDemoNotice: { classList: makeClassList(["u-hidden"]) },
      startDemoBtn: { classList: makeClassList([]) },
    };

    global.window = { location: { href: "", pathname: "/index.html" }, __CAMPUSFIX_DEMO_MODE: false };
    global.document = {
      addEventListener: () => {},
      getElementById: (id) => mockElements[id] || null,
      querySelector: () => null,
      querySelectorAll: (sel) => (sel === "[data-demo-role]" ? roleBtns : []),
    };

    let shouldFail = false;
    let hasSeparateDemo = true;
    global.ApiClient = {
      hasSeparateDemoBackend: () => hasSeparateDemo,
      demoLogin: async (roleKey) => {
        // Buttons must be disabled and status visible while request is in flight
        assert.ok(roleBtns.every((b) => b.disabled === true));
        assert.strictEqual(mockElements.demoModalStatus.classList.contains("u-hidden"), false);
        if (shouldFail) throw new Error("Demo server waking up");
        return { role: roleKey.toUpperCase() };
      },
    };

    delete require.cache[require.resolve("../js/auth.js")];
    const authModule = require("../js/auth.js");

    // On Netlify (separate demo backend configured) in production mode: Start Demo visible & enabled
    authModule.applyDemoModeUI(false);
    assert.strictEqual(mockElements.startDemoBtn.classList.contains("u-hidden"), false);
    assert.strictEqual(mockElements.startDemoBtn.disabled, false);

    // On unsupported hosts (no separate demo backend configured): Start Demo hidden & disabled
    hasSeparateDemo = false;
    authModule.applyDemoModeUI(false);
    assert.strictEqual(mockElements.startDemoBtn.classList.contains("u-hidden"), true);
    assert.strictEqual(mockElements.startDemoBtn.disabled, true);
    hasSeparateDemo = true;

    authModule.openDemoModal();
    assert.strictEqual(mockElements.demoRoleModal.classList.contains("open"), true);

    await authModule.startPublicDemoRole("hod");
    assert.strictEqual(global.window.location.href, "teacher-dashboard.html");

    shouldFail = true;
    await authModule.startPublicDemoRole("admin");
    assert.strictEqual(mockElements.demoModalError.classList.contains("u-hidden"), false);
    assert.strictEqual(mockElements.demoModalError.textContent, "Demo server waking up");
    assert.strictEqual(mockElements.demoModalStatus.classList.contains("u-hidden"), true);
    assert.ok(roleBtns.every((b) => b.disabled === false));

    authModule.closeDemoModal();
    assert.strictEqual(mockElements.demoRoleModal.classList.contains("open"), false);

    // applyDemoModeUI hides #startDemoBtn when standalone demo mode is active
    authModule.applyDemoModeUI(true, { publicDemo: true });
    assert.strictEqual(mockElements.publicDemoNotice.classList.contains("u-hidden"), false);
    assert.strictEqual(mockElements.startDemoBtn.classList.contains("u-hidden"), true);
  });

  test("all four authenticated dashboard HTML pages include hidden sandbox banner and shared CSS", () => {
    const dashboardCss = fs.readFileSync(path.resolve(__dirname, "../css/dashboard.css"), "utf8");
    assert.ok(dashboardCss.includes(".public-demo-banner"));
    assert.ok(dashboardCss.includes(".public-demo-banner--dashboard"));

    for (const page of [
      "student-dashboard.html",
      "teacher-dashboard.html",
      "admin-dashboard.html",
      "technician-workboard.html",
    ]) {
      const html = fs.readFileSync(path.resolve(__dirname, `../${page}`), "utf8");
      assert.ok(html.includes('href="css/dashboard.css"'), `${page} must load css/dashboard.css`);
      assert.ok(html.includes('id="publicDemoNotice"'), `${page} must contain #publicDemoNotice`);
      assert.ok(
        html.includes("Public Demo Sandbox — Fictional Data. Changes may reset."),
        `${page} must contain exact sandbox notice text`
      );
      assert.ok(
        html.includes('class="public-demo-banner public-demo-banner--dashboard u-hidden"'),
        `${page} must hide sandbox notice by default`
      );
    }
  });

  test("syncPublicDemoBanner shows notice for active proxied demo session or public_demo_mode=true", async () => {
    const bannerEl = { classList: makeClassList(["u-hidden"]) };
    global.document = {
      addEventListener: () => {},
      getElementById: (id) => (id === "publicDemoNotice" ? bannerEl : null),
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    delete require.cache[require.resolve("../js/auth.js")];
    const authModule = require("../js/auth.js");

    // Active tab-scoped Netlify demo session displays banner immediately without waiting for network
    global.ApiClient = { isDemoSessionActive: () => true };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), true);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), false);

    // Standalone demo service reporting public_demo_mode=true
    global.ApiClient = {
      isDemoSessionActive: () => false,
      getRegistrationPolicy: async () => ({ public_demo_mode: true }),
    };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), true);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), false);

    // Production mode hides banner
    global.ApiClient = {
      isDemoSessionActive: () => false,
      getRegistrationPolicy: async () => ({ public_demo_mode: false }),
    };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), false);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), true);

    // Network failure fails closed (hidden)
    global.ApiClient = {
      isDemoSessionActive: () => false,
      getRegistrationPolicy: async () => {
        throw new Error("Network down");
      },
    };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), false);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), true);
  });

  test("ApiClient surfaces friendly errors for unavailable demo 404 and Retry-After 429", async () => {
    global.localStorage = makeMemoryStorage();
    global.sessionStorage = makeMemoryStorage();
    global.window = {
      location: {
        protocol: "https:",
        hostname: "campusfix-kali.netlify.app",
        origin: "https://campusfix-kali.netlify.app",
        pathname: "/index.html",
        href: "https://campusfix-kali.netlify.app/index.html",
      },
      CAMPUSFIX_API_BASE_URL: "https://campusfix-backend-11kn.onrender.com",
      CAMPUSFIX_DEMO_API_BASE_URL: "https://campusfix-kali.netlify.app/demo-api",
    };
    global.document = {
      cookie: "",
      addEventListener: () => {},
      querySelector: () => null,
      querySelectorAll: () => [],
      getElementById: () => null,
    };
    delete require.cache[require.resolve("../js/api.js")];
    const ApiClient = require("../js/api.js");

    // Missing/unprovisioned demo backend returns plain-text HTTP 404 Not Found
    global.fetch = async () => ({
      ok: false,
      status: 404,
      headers: { get: () => null },
      json: async () => {
        throw new SyntaxError("Unexpected token N in JSON");
      },
    });
    await assert.rejects(
      () => ApiClient.demoLogin("student"),
      /demo sandbox service is currently unavailable/i
    );

    // Rate-limited registration with Retry-After header shows exact wait seconds
    global.fetch = async () => ({
      ok: false,
      status: 429,
      headers: { get: (k) => (k === "Retry-After" ? "42" : null) },
      json: async () => ({ detail: "Too many requests. Please try again later." }),
    });
    await assert.rejects(
      () =>
        ApiClient.register({
          full_name: "Test Student",
          email: "student@campus.edu",
          password: "StrongPassword123!",
          role: "STUDENT",
          academic_department_id: 1,
        }),
      /try again in 42 seconds/i
    );

    // Without Retry-After header, preserves safe backend detail
    global.fetch = async () => ({
      ok: false,
      status: 429,
      headers: { get: () => null },
      json: async () => ({ detail: "Too many requests. Please try again later." }),
    });
    await assert.rejects(
      () =>
        ApiClient.register({
          full_name: "Test Student",
          email: "student@campus.edu",
          password: "StrongPassword123!",
          role: "STUDENT",
          academic_department_id: 1,
        }),
      /Too many requests\. Please try again later\./
    );
  });

  test("registerForm prevents duplicate in-flight submissions and restores submit button on error", async () => {
    const docListeners = {};
    const formListeners = {};
    const submitBtn = { disabled: false, textContent: "Create Account" };
    const regError = { textContent: "", style: { display: "none" } };
    const elements = {
      registerForm: {
        addEventListener: (ev, fn) => {
          formListeners[ev] = fn;
        },
        querySelector: (sel) => (sel === 'button[type="submit"]' ? submitBtn : null),
      },
      regFullName: { value: "Riya Verma" },
      regEmail: { value: "riya@college.edu" },
      regPassword: { value: "StrongPassword123!" },
      regRole: { value: "STUDENT" },
      regDepartment: { value: "1" },
      regDesignation: { value: "B.Tech 2nd Year" },
      regError,
    };

    let resolveRegister;
    let registerCalls = 0;
    global.window = { location: { pathname: "/index.html", search: "", href: "" } };
    global.document = {
      addEventListener: (ev, fn) => {
        docListeners[ev] = fn;
      },
      getElementById: (id) => elements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    global.ApiClient = {
      getUser: () => null,
      hasSeparateDemoBackend: () => false,
      register: () => {
        registerCalls += 1;
        return new Promise((_, reject) => {
          resolveRegister = () => reject(new Error("Too many requests. Please try again in 30 seconds."));
        });
      },
    };

    delete require.cache[require.resolve("../js/auth.js")];
    require("../js/auth.js");
    await docListeners.DOMContentLoaded();
    assert.strictEqual(typeof formListeners.submit, "function");

    const first = formListeners.submit({ preventDefault: () => {} });
    const second = formListeners.submit({ preventDefault: () => {} });
    assert.strictEqual(registerCalls, 1);
    assert.strictEqual(submitBtn.disabled, true);
    assert.strictEqual(submitBtn.textContent, "Creating Account…");

    resolveRegister();
    await Promise.all([first, second]);

    assert.strictEqual(submitBtn.disabled, false);
    assert.strictEqual(submitBtn.textContent, "Create Account");
    assert.strictEqual(regError.style.display, "block");
    assert.strictEqual(regError.textContent, "Too many requests. Please try again in 30 seconds.");
  });
});
