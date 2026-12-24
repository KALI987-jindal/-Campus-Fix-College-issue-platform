/**
 * Phase 69C Frontend Regression Tests:
 * Safe Protected Proof Image UX & Error Handling (Option B from Phase 69B).
 *
 * Covers student.js and teacher.js ("View Photo", "View Full Image", "Inspect Photo"):
 * - Successful image loading + Blob URL tracking/revocation (logout, popup blocked, throw)
 * - HTTP 404 missing image user-facing message
 * - HTTP 401 unauthorized / missing session message
 * - HTTP 403 forbidden / restricted message
 * - HTTP 500 internal error safety (never leaks internal details)
 * - Network failure retry-friendly message
 * - Duplicate error toast prevention (in-flight double-click + repeated identical errors)
 * - Dismiss button removes toast cleanly
 *
 * Run with: node --test frontend/tests/test_phase69c_protected_image_ux.test.js
 */

const { test, describe, beforeEach, afterEach } = require("node:test");
const assert = require("node:assert");

class MockElement {
  constructor(tagName) {
    this.tagName = String(tagName || "div").toUpperCase();
    this.id = "";
    this.className = "";
    this.textContent = "";
    this.attributes = {};
    this.children = [];
    this.parentNode = null;
    this.listeners = {};
    this.style = {};
    this.type = "";
  }

  setAttribute(name, value) {
    this.attributes[name] = String(value);
  }

  getAttribute(name) {
    return Object.prototype.hasOwnProperty.call(this.attributes, name)
      ? this.attributes[name]
      : null;
  }

  appendChild(child) {
    if (child.parentNode && typeof child.parentNode.removeChild === "function") {
      child.parentNode.removeChild(child);
    }
    child.parentNode = this;
    this.children.push(child);
    return child;
  }

  removeChild(child) {
    const idx = this.children.indexOf(child);
    if (idx !== -1) {
      this.children.splice(idx, 1);
      child.parentNode = null;
    }
    return child;
  }

  addEventListener(eventName, handler) {
    this.listeners[eventName] = this.listeners[eventName] || [];
    this.listeners[eventName].push(handler);
  }

  click() {
    const handlers = this.listeners.click || [];
    for (const h of handlers) h({ target: this });
  }

  querySelector(selector) {
    if (selector.startsWith(".")) {
      const cls = selector.slice(1);
      return this.children.find((c) =>
        String(c.className || "").split(/\s+/).includes(cls)
      ) || null;
    }
    const attrMatch = selector.match(/^\[data-toast-key="([^"]+)"\]$/);
    if (attrMatch) {
      return this.children.find((c) => c.getAttribute("data-toast-key") === attrMatch[1]) || null;
    }
    return null;
  }

  querySelectorAll(selector) {
    if (selector === ".stitch-toast") {
      return this.children.filter((c) =>
        String(c.className || "").split(/\s+/).includes("stitch-toast")
      );
    }
    return [];
  }
}

let mockLocalStorage = {};
let fetchImpl = null;
let fetchCalls = [];
let openedWindows = [];
let windowOpenImpl = null;
let createdBlobs = [];
let revokedBlobs = [];
let toastContainer = null;
let bodyEl = null;
let consoleErrors = [];
const originalConsoleError = console.error;

function resetEnvironment() {
  mockLocalStorage = {};
  fetchCalls = [];
  openedWindows = [];
  createdBlobs = [];
  revokedBlobs = [];
  consoleErrors = [];
  windowOpenImpl = (url, target, features) => {
    openedWindows.push({ url, target, features });
    return {};
  };

  bodyEl = new MockElement("body");
  toastContainer = new MockElement("div");
  toastContainer.id = "toastContainer";
  toastContainer.className = "stitch-toast-container";
  toastContainer.setAttribute("aria-live", "polite");
  toastContainer.setAttribute("aria-atomic", "true");
  bodyEl.appendChild(toastContainer);

  global.localStorage = {
    getItem: (key) => (Object.prototype.hasOwnProperty.call(mockLocalStorage, key) ? mockLocalStorage[key] : null),
    setItem: (key, val) => { mockLocalStorage[key] = String(val); },
    removeItem: (key) => { delete mockLocalStorage[key]; },
    clear: () => { mockLocalStorage = {}; },
  };
  global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 1, role: "STUDENT", academic_department_id: 1 }));

  global.window = {
    location: { href: "", protocol: "http:", hostname: "127.0.0.1", origin: "http://127.0.0.1:5500", pathname: "/student-dashboard.html" },
    open: (url, target, features) => windowOpenImpl(url, target, features),
    addEventListener: () => {},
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
    body: bodyEl,
    cookie: "",
    addEventListener: () => {},
    createElement: (tag) => new MockElement(tag),
    getElementById: (id) => (id === "toastContainer" ? toastContainer : null),
    querySelector: () => null,
  };

  fetchImpl = async () => ({
    ok: true,
    status: 200,
    blob: async () => ({ type: "image/png", size: 67 }),
  });

  global.fetch = async (url, options = {}) => {
    fetchCalls.push({ url, options });
    return fetchImpl(url, options);
  };

  console.error = (...args) => { consoleErrors.push(args); };
}

function makeAnchor(uploadPath) {
  return {
    getAttribute: (name) => (name === "data-protected-upload" ? uploadPath : null),
  };
}

function makeEvent() {
  const ev = { prevented: false, preventDefault() { this.prevented = true; } };
  return ev;
}

resetEnvironment();
const ApiClient = require("../js/api.js");
global.ApiClient = ApiClient;
const studentMod = require("../js/student.js");
const teacherMod = require("../js/teacher.js");

describe("Phase 69C: Protected Proof Image Error Handling & UX", () => {
  beforeEach(() => {
    resetEnvironment();
    global.ApiClient = ApiClient;
    ApiClient.revokeProtectedBlobUrls();
    revokedBlobs = [];
  });

  afterEach(() => {
    console.error = originalConsoleError;
  });

  test("student.js and teacher.js open valid proof images with zero error toasts and revoke on logout", async () => {
    const ev1 = makeEvent();
    await studentMod.openProtectedUploadImage(ev1, makeAnchor("/uploads/303ecc9ed44f42c4980e90d33b613bd9.png"));
    assert.strictEqual(ev1.prevented, true);
    assert.strictEqual(openedWindows.length, 1);
    assert.ok(openedWindows[0].url.startsWith("blob:"));
    assert.strictEqual(toastContainer.children.length, 0);

    const ev2 = makeEvent();
    await teacherMod.openProtectedUploadImage(ev2, makeAnchor("/uploads/f3af4bd06d19444bb60fb9ddf4b155ec.png"));
    assert.strictEqual(ev2.prevented, true);
    assert.strictEqual(openedWindows.length, 2);
    assert.strictEqual(toastContainer.children.length, 0);

    await ApiClient.logout();
    assert.strictEqual(revokedBlobs.length, 2);
  });

  test("popup blocked or window.open failure revokes temporary Blob URL immediately and shows user feedback", async () => {
    windowOpenImpl = () => null;
    await studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/popup_test.png"));
    assert.strictEqual(createdBlobs.length, 1);
    assert.deepStrictEqual(revokedBlobs, [createdBlobs[0].id]);
    assert.strictEqual(toastContainer.children.length, 1);
    const content = toastContainer.children[0].querySelector(".stitch-toast-content");
    assert.match(content.textContent, /pop-up blocked/i);

    toastContainer.children = [];
    revokedBlobs = [];
    windowOpenImpl = () => { throw new Error("window.open failed"); };
    await teacherMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/throw_test.png"));
    assert.strictEqual(createdBlobs.length, 2);
    assert.deepStrictEqual(revokedBlobs, [createdBlobs[1].id]);
    assert.strictEqual(toastContainer.children.length, 1);
  });

  test("HTTP 404 shows clear unavailable message without broken state or internal error leak", async () => {
    fetchImpl = async () => ({
      ok: false,
      status: 404,
      text: async () => "Internal traceback /uploads/demo_proof_it_1.jpg",
    });

    await studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_it_1.jpg"));
    assert.strictEqual(toastContainer.children.length, 1);
    const toast = toastContainer.children[0];
    assert.ok(toast.className.includes("toast-error"));
    assert.strictEqual(toast.getAttribute("role"), "status");
    const msg = toast.querySelector(".stitch-toast-content").textContent;
    assert.match(msg, /unavailable/i);
    assert.ok(!msg.includes("traceback"));
    assert.strictEqual(openedWindows.length, 0);
  });

  test("HTTP 401 and missing local user show clear session message", async () => {
    fetchImpl = async () => ({ ok: false, status: 401 });
    await studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/proof_401.png"));
    assert.strictEqual(toastContainer.children.length, 1);
    assert.match(toastContainer.children[0].querySelector(".stitch-toast-content").textContent, /sign in/i);

    toastContainer.children = [];
    global.localStorage.removeItem("campus_fix_user");
    await teacherMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/proof_no_user.png"));
    assert.strictEqual(toastContainer.children.length, 1);
    assert.match(toastContainer.children[0].querySelector(".stitch-toast-content").textContent, /sign in/i);
  });

  test("HTTP 403 shows permission/restriction message for teacher sign-off Inspect Photo and View Full Image", async () => {
    global.localStorage.setItem("campus_fix_user", JSON.stringify({ user_id: 2, role: "TEACHER", academic_department_id: 1 }));
    fetchImpl = async () => ({ ok: false, status: 403 });

    const signoffTarget = { innerHTML: "" };
    const origGetById = global.document.getElementById;
    global.document.getElementById = (id) => (id === "signOffContainer" ? signoffTarget : origGetById(id));
    teacherMod.setLoadedIssuesForTest([{
      id: 81,
      title: "Demo Resolved",
      status: "RESOLVED",
      scope: "DEPARTMENT_ONLY",
      academic_department_id: 1,
      reported_by_user_id: 1,
      reported_by_name: "Student",
      location_room_or_block: "Room 101",
      resolution_note: "Simulated repair completed.",
      resolution_proof_url: "/uploads/demo_proof_it_1.jpg",
    }]);
    teacherMod.renderSignOffSection();
    assert.ok(signoffTarget.innerHTML.includes('data-protected-upload="/uploads/demo_proof_it_1.jpg"'));
    assert.ok(signoffTarget.innerHTML.includes("Inspect Photo"));

    const cardHtml = teacherMod.renderFacultyCard({
      id: 81,
      title: "Demo Resolved",
      description: "Desc",
      status: "RESOLVED",
      scope: "DEPARTMENT_ONLY",
      academic_department_id: 1,
      academic_department_name: "ENG",
      service_trade: "IT",
      priority: "HIGH",
      reported_by_user_id: 1,
      reported_by_name: "Student",
      reported_by_role: "STUDENT",
      location_room_or_block: "Room 101",
      resolution_note: "Simulated repair completed.",
      resolution_proof_url: "/uploads/demo_proof_it_1.jpg",
    });
    assert.ok(cardHtml.includes("View Full Image"));
    assert.ok(cardHtml.includes('data-protected-upload="/uploads/demo_proof_it_1.jpg"'));

    await teacherMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_it_1.jpg"));
    assert.strictEqual(toastContainer.children.length, 1);
    assert.match(toastContainer.children[0].querySelector(".stitch-toast-content").textContent, /permission/i);
    global.document.getElementById = origGetById;
  });

  test("network failure shows retry-friendly message and hides raw exception text", async () => {
    fetchImpl = async () => {
      throw new TypeError("Failed to fetch ECONNREFUSED 127.0.0.1:8000");
    };

    await studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_plumbing_1.jpg"));
    assert.strictEqual(toastContainer.children.length, 1);
    const msg = toastContainer.children[0].querySelector(".stitch-toast-content").textContent;
    assert.match(msg, /network/i);
    assert.match(msg, /try again/i);
    assert.ok(!msg.includes("ECONNREFUSED"));
  });

  test("HTTP 500 does not expose internal server errors", async () => {
    fetchImpl = async () => ({ ok: false, status: 500 });
    await teacherMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_electrical_1.jpg"));
    assert.strictEqual(toastContainer.children.length, 1);
    const msg = toastContainer.children[0].querySelector(".stitch-toast-content").textContent;
    assert.match(msg, /try again later/i);
    assert.ok(!msg.includes("500"));
  });

  test("prevents duplicate error notifications on double-click and repeated missing images, and dismiss button removes toast", async () => {
    let releaseFetch;
    fetchImpl = () => new Promise((resolve) => {
      releaseFetch = () => resolve({ ok: false, status: 404 });
    });

    const p1 = studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_it_1.jpg"));
    const p2 = studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_it_1.jpg"));
    assert.strictEqual(fetchCalls.length, 1, "Concurrent duplicate click must not issue a second fetch");
    releaseFetch();
    await Promise.all([p1, p2]);
    assert.strictEqual(toastContainer.children.length, 1);

    // Clicking a different missing image reuses the single visible identical error toast
    fetchImpl = async () => ({ ok: false, status: 404 });
    await studentMod.openProtectedUploadImage(makeEvent(), makeAnchor("/uploads/demo_proof_it_2.jpg"));
    assert.strictEqual(toastContainer.children.length, 1);

    // Dismiss button removes toast
    const closeBtn = toastContainer.children[0].querySelector(".stitch-toast-close");
    assert.ok(closeBtn, "Toast must include dismiss button");
    closeBtn.click();
    await new Promise((r) => setTimeout(r, 250));
    assert.strictEqual(toastContainer.children.length, 0);
  });
});
