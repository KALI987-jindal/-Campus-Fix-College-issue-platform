/**
 * Public Demo Frontend Config & Landing UI Tests.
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

describe("config.js hostname-scoped production API URL", () => {
  const cases = [
    ["campusfix-kali.netlify.app", undefined, "https://campusfix-backend-11kn.onrender.com"],
    ["CAMpusfix-kali.netlify.app", undefined, "https://campusfix-backend-11kn.onrender.com"],
    ["campusfix-demo.onrender.com", undefined, undefined],
    ["campusfix-backend-11kn.onrender.com", undefined, undefined],
    ["localhost", undefined, undefined],
    ["127.0.0.1", undefined, undefined],
    ["::1", undefined, undefined],
    ["[::1]", undefined, undefined],
    ["other-preview.netlify.app", undefined, undefined],
    ["campusfix-kali.netlify.app", "https://custom.example.com", "https://custom.example.com"],
  ];

  for (const [host, existing, expected] of cases) {
    test(`host=${host} existing=${existing} -> ${expected}`, () => {
      const ctx = { window: { location: { hostname: host } } };
      if (existing) ctx.window.CAMPUSFIX_API_BASE_URL = existing;
      vm.runInNewContext(configSrc, ctx);
      assert.strictEqual(ctx.window.CAMPUSFIX_API_BASE_URL, expected);
    });
  }
});

describe("Public demo landing page elements and UI toggling", () => {
  test("index.html includes Explore Live Demo link and hidden public demo notice without secrets", () => {
    assert.ok(indexHtml.includes('id="exploreLiveDemoLink"'));
    assert.ok(indexHtml.includes('href="https://campusfix-demo.onrender.com"'));
    assert.ok(indexHtml.includes('rel="noopener noreferrer"'));
    assert.ok(indexHtml.includes("Explore Live Demo"));
    assert.ok(indexHtml.includes('id="publicDemoNotice"'));
    assert.ok(indexHtml.includes("Public Demo Sandbox — Fictional Data. Changes may reset."));
    assert.ok(indexHtml.includes('class="public-demo-banner u-hidden"'));
    const forbiddenDemoPw = ["col", "lege", "123"].join("");
    assert.ok(!indexHtml.includes(forbiddenDemoPw));
  });

  test("applyDemoModeUI toggles publicDemoNotice and exploreLiveDemoLink correctly", () => {
    const makeClassList = (initial = []) => {
      const set = new Set(initial);
      return {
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
    };

    const mockElements = {
      instantDemoBtn: { style: { display: "none" }, disabled: true },
      demoPassChip: { style: { display: "none" } },
      demoPassHint: { style: { display: "none" } },
      publicDemoNotice: { classList: makeClassList(["u-hidden"]) },
      exploreLiveDemoLink: { classList: makeClassList([]) },
    };

    global.window = { location: { href: "", pathname: "/index.html" }, __CAMPUSFIX_DEMO_MODE: false };
    global.document = {
      addEventListener: () => {},
      getElementById: (id) => mockElements[id] || null,
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    delete require.cache[require.resolve("../js/auth.js")];
    const authModule = require("../js/auth.js");

    // Production mode: public demo banner hidden, Explore Live Demo visible
    authModule.applyDemoModeUI(false);
    assert.strictEqual(mockElements.publicDemoNotice.classList.contains("u-hidden"), true);
    assert.strictEqual(mockElements.exploreLiveDemoLink.classList.contains("u-hidden"), false);

    // Local demo mode: demo login visible, public banner hidden, Explore Live Demo hidden
    authModule.applyDemoModeUI(true);
    assert.strictEqual(mockElements.instantDemoBtn.style.display, "flex");
    assert.strictEqual(mockElements.publicDemoNotice.classList.contains("u-hidden"), true);
    assert.strictEqual(mockElements.exploreLiveDemoLink.classList.contains("u-hidden"), true);

    // Public demo mode: demo login AND public banner visible, Explore Live Demo hidden
    authModule.applyDemoModeUI(true, { publicDemo: true });
    assert.strictEqual(mockElements.instantDemoBtn.style.display, "flex");
    assert.strictEqual(mockElements.publicDemoNotice.classList.contains("u-hidden"), false);
    assert.strictEqual(mockElements.exploreLiveDemoLink.classList.contains("u-hidden"), true);
  });

  test("all four authenticated dashboard HTML pages include hidden sandbox banner and shared CSS", () => {
    const dashboardCss = fs.readFileSync(path.resolve(__dirname, "../css/dashboard.css"), "utf8");
    assert.ok(dashboardCss.includes(".public-demo-banner"));
    assert.ok(dashboardCss.includes(".public-demo-banner--dashboard"));

    const pages = [
      "student-dashboard.html",
      "teacher-dashboard.html",
      "admin-dashboard.html",
      "technician-workboard.html",
    ];
    for (const page of pages) {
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

  test("syncPublicDemoBanner displays notice only when backend reports public_demo_mode=true", async () => {
    const set = new Set(["u-hidden"]);
    const bannerEl = {
      classList: {
        toggle: (cls, force) => {
          if (force) set.add(cls);
          else set.delete(cls);
        },
        contains: (cls) => set.has(cls),
      },
    };
    global.document = {
      addEventListener: () => {},
      getElementById: (id) => (id === "publicDemoNotice" ? bannerEl : null),
      querySelector: () => null,
      querySelectorAll: () => [],
    };
    delete require.cache[require.resolve("../js/auth.js")];
    const authModule = require("../js/auth.js");

    global.ApiClient = { getRegistrationPolicy: async () => ({ public_demo_mode: true }) };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), true);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), false);

    global.ApiClient = { getRegistrationPolicy: async () => ({ public_demo_mode: false }) };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), false);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), true);

    global.ApiClient = {
      getRegistrationPolicy: async () => {
        throw new Error("Network down");
      },
    };
    assert.strictEqual(await authModule.syncPublicDemoBanner(), false);
    assert.strictEqual(bannerEl.classList.contains("u-hidden"), true);
  });
});
