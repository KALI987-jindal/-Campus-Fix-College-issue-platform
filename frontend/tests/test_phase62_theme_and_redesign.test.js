/**
 * Phase 62 Tests: Premium SaaS Redesign, Theme Engine & Dark Mode Integrity
 * Run with: node --test frontend/tests/test_phase62_theme_and_redesign.test.js
 */

const { test, describe } = require("node:test");
const assert = require("node:assert");
const fs = require("node:fs");
const path = require("node:path");

const FRONTEND_DIR = path.resolve(__dirname, "..");

const HTML_FILES = [
  "index.html",
  "student-dashboard.html",
  "teacher-dashboard.html",
  "technician-workboard.html",
  "admin-dashboard.html",
];

function readFrontend(relPath) {
  return fs.readFileSync(path.join(FRONTEND_DIR, relPath), "utf8");
}

function loadThemeModule() {
  const store = {};
  const attrs = {};
  const mockBtnAttrs = {};
  const mockIcon = { textContent: "dark_mode" };
  const mockLabel = { textContent: "Dark" };
  const mockButton = {
    setAttribute: (k, v) => { mockBtnAttrs[k] = String(v); },
    getAttribute: (k) => mockBtnAttrs[k] || null,
    querySelector: (sel) => {
      if (sel === ".theme-toggle-icon") return mockIcon;
      if (sel === "[data-theme-label]") return mockLabel;
      return null;
    },
  };
  const listeners = {};
  const metaAttrs = {};

  global.localStorage = {
    getItem: (k) => (Object.prototype.hasOwnProperty.call(store, k) ? store[k] : null),
    setItem: (k, v) => { store[k] = String(v); },
    removeItem: (k) => { delete store[k]; },
  };
  global.window = {
    innerWidth: 1440,
    addEventListener: () => {},
  };
  global.document = {
    documentElement: {
      setAttribute: (k, v) => { attrs[k] = String(v); },
      getAttribute: (k) => attrs[k] || null,
    },
    body: {
      classList: {
        _set: new Set(),
        add(c) { this._set.add(c); },
        remove(c) { this._set.delete(c); },
        contains(c) { return this._set.has(c); },
        toggle(c, force) {
          const next = force === undefined ? !this._set.has(c) : Boolean(force);
          if (next) this._set.add(c);
          else this._set.delete(c);
          return next;
        },
      },
    },
    querySelector: (sel) => {
      if (sel === 'meta[name="theme-color"]') {
        return { setAttribute: (k, v) => { metaAttrs[k] = String(v); } };
      }
      return null;
    },
    querySelectorAll: (sel) => (sel === "[data-theme-toggle]" ? [mockButton] : []),
    getElementById: () => null,
    addEventListener: (ev, fn) => { listeners[ev] = fn; },
  };

  delete require.cache[require.resolve("../js/theme.js")];
  const mod = require("../js/theme.js");
  return { mod, store, attrs, mockBtnAttrs, mockIcon, mockLabel, metaAttrs, listeners };
}

describe("Phase 62: Theme Engine & Dark Mode Persistence", () => {
  test("defaults to light mode, persists toggle to dark, and restores on reload", () => {
    const env = loadThemeModule();
    assert.strictEqual(env.attrs["data-theme"], "light");
    assert.strictEqual(env.mockIcon.textContent, "dark_mode");
    assert.strictEqual(env.mockBtnAttrs["aria-pressed"], "false");

    const next = env.mod.toggleTheme();
    assert.strictEqual(next, "dark");
    assert.strictEqual(env.attrs["data-theme"], "dark");
    assert.strictEqual(env.store[env.mod.THEME_STORAGE_KEY], "dark");
    assert.strictEqual(env.mockIcon.textContent, "light_mode");
    assert.strictEqual(env.mockBtnAttrs["aria-pressed"], "true");
    assert.strictEqual(env.metaAttrs.content, "#090f1d");

    // Simulate reload with persisted dark mode
    env.attrs["data-theme"] = "";
    const restored = env.mod.applyTheme(env.mod.getStoredTheme(), false);
    assert.strictEqual(restored, "dark");
    assert.strictEqual(env.attrs["data-theme"], "dark");
  });

  test("rejects invalid theme values and falls back safely to light", () => {
    const env = loadThemeModule();
    assert.strictEqual(env.mod.normalizeTheme("solarized"), "light");
    assert.strictEqual(env.mod.normalizeTheme("<script>"), "light");
    assert.strictEqual(env.mod.normalizeTheme("DARK"), "dark");
  });

  test("theme.js contains zero inline style attributes, eval, or inline event handlers", () => {
    const src = readFrontend("js/theme.js");
    assert.ok(!/\beval\s*\(/.test(src), "theme.js must not call eval()");
    assert.ok(!/\bnew\s+Function\s*\(/.test(src), "theme.js must not use new Function()");
    assert.ok(!/\sstyle\s*=\s*["']/i.test(src), "theme.js must not emit style=");
    assert.ok(!/setAttribute\s*\(\s*["']style["']/i.test(src), "theme.js must not call setAttribute('style')");
    assert.ok(!/\son[a-z]+\s*=/i.test(src), "theme.js must not emit inline on* handlers");
  });

  test("style.css defines both :root light tokens and [data-theme=\"dark\"] tokens", () => {
    const css = readFrontend("css/style.css");
    assert.ok(css.includes(":root"), "style.css must define :root tokens");
    assert.ok(css.includes('[data-theme="dark"]'), 'style.css must define [data-theme="dark"] tokens');
    assert.ok(css.includes("--sidebar-bg"), "style.css must define --sidebar-bg token");
    assert.ok(css.includes("--accent-teal"), "style.css must define --accent-teal token");
  });

  test("all five HTML pages load js/theme.js in <head> before stylesheets and include a theme toggle", () => {
    for (const file of HTML_FILES) {
      const html = readFrontend(file);
      const themeScriptPos = html.indexOf('<script src="js/theme.js"></script>');
      const styleLinkPos = html.indexOf('<link rel="stylesheet" href="css/style.css">');
      const headEndPos = html.indexOf("</head>");
      assert.ok(themeScriptPos !== -1, `${file} must load js/theme.js`);
      assert.ok(themeScriptPos < styleLinkPos, `${file} must load js/theme.js before style.css to avoid FOUC`);
      assert.ok(themeScriptPos < headEndPos, `${file} must load js/theme.js inside <head>`);
      assert.ok(html.includes("data-theme-toggle"), `${file} must include a theme toggle button`);
    }
  });
});
