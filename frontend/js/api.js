/**
 * CampusFix Central API Client (HttpOnly Cookie Session + Double-Submit CSRF)
 */
const DEFAULT_LOCAL_API_ORIGIN = "http://127.0.0.1:8000";
const DEMO_SESSION_STORAGE_KEY = "campus_fix_demo_session";
const DEMO_USER_STORAGE_KEY = "campus_fix_demo_user";
const DEMO_LOGIN_TIMEOUT_MS = 45000;
const SAFE_USER_DISPLAY_FIELDS = [
  "user_id",
  "id",
  "full_name",
  "email",
  "role",
  "academic_department_id",
  "academic_department_name",
  "trade_specialty",
];
const CSRF_PROTECTED_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);
const PREAUTH_ENDPOINTS = new Set(["/auth/login", "/auth/register", "/auth/demo-login"]);

function extractSafeErrorDetail(data, fallback) {
  const raw = data && typeof data.detail === "string" ? data.detail.trim() : "";
  if (!raw || raw.length > 200 || /[\r\n]/.test(raw) || /traceback|file\s+"/i.test(raw)) {
    return fallback;
  }
  return raw;
}

function normalizeConfiguredApiOrigin(rawOrigin, isHttpsPage) {
  if (typeof rawOrigin !== "string") return null;
  let trimmed = rawOrigin.trim().replace(/\/+$/, "");
  if (trimmed.toLowerCase().endsWith("/api/v1")) {
    trimmed = trimmed.slice(0, -"/api/v1".length);
  }
  if (!trimmed) return null;
  if (isHttpsPage && /^http:\/\//i.test(trimmed)) {
    // Reject insecure HTTP overrides on HTTPS deployments to avoid mixed content
    return null;
  }
  if (/^https?:\/\/[^/\s?#]+$/i.test(trimmed)) {
    return trimmed;
  }
  return null;
}

function normalizeConfiguredDemoApiOrigin(rawOrigin, isHttpsPage) {
  if (typeof rawOrigin !== "string") return null;
  let trimmed = rawOrigin.trim().replace(/\/+$/, "");
  if (trimmed.toLowerCase().endsWith("/api/v1")) {
    trimmed = trimmed.slice(0, -"/api/v1".length);
  }
  if (!trimmed) return null;
  if (isHttpsPage && /^http:\/\//i.test(trimmed)) {
    return null;
  }
  // Allow either an explicit origin or a single-segment same-origin proxy path such as /demo-api
  if (/^https?:\/\/[^/\s?#]+(?:\/demo-api)?$/i.test(trimmed)) {
    return trimmed;
  }
  return null;
}

class ApiClient {
  static _getSessionStorage() {
    try {
      return typeof sessionStorage !== "undefined" ? sessionStorage : null;
    } catch (_) {
      return null;
    }
  }

  static hasSeparateDemoBackend() {
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const isHttpsPage = Boolean(loc && loc.protocol === "https:");
    const raw = typeof window !== "undefined" ? window.CAMPUSFIX_DEMO_API_BASE_URL : null;
    return Boolean(normalizeConfiguredDemoApiOrigin(raw, isHttpsPage));
  }

  static isDemoSessionActive() {
    const store = this._getSessionStorage();
    if (!store || typeof store.getItem !== "function") return false;
    try {
      return store.getItem(DEMO_SESSION_STORAGE_KEY) === "1" && this.hasSeparateDemoBackend();
    } catch (_) {
      return false;
    }
  }

  static setDemoSessionActive(active) {
    const store = this._getSessionStorage();
    if (!store) return;
    try {
      if (active) {
        if (typeof store.setItem === "function") store.setItem(DEMO_SESSION_STORAGE_KEY, "1");
      } else if (typeof store.removeItem === "function") {
        store.removeItem(DEMO_SESSION_STORAGE_KEY);
        store.removeItem(DEMO_USER_STORAGE_KEY);
      }
    } catch (_) {}
  }

  static getProductionApiOrigin() {
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const isHttpsPage = Boolean(loc && loc.protocol === "https:");

    let configured = null;
    if (typeof window !== "undefined") {
      configured = window.CAMPUSFIX_API_BASE_URL || (window.CAMPUSFIX_CONFIG && window.CAMPUSFIX_CONFIG.API_BASE_URL);
    }
    if (!configured && typeof document !== "undefined" && typeof document.querySelector === "function") {
      const meta = document.querySelector('meta[name="campusfix-api-base"]');
      if (meta && typeof meta.getAttribute === "function") {
        configured = meta.getAttribute("content");
      }
    }

    const validOverride = normalizeConfiguredApiOrigin(configured, isHttpsPage);
    if (validOverride) {
      return validOverride;
    }

    if (isHttpsPage && loc.origin && loc.origin !== "null") {
      return loc.origin.replace(/\/+$/, "");
    }

    if (
      loc &&
      loc.protocol === "http:" &&
      loc.hostname &&
      loc.hostname !== "127.0.0.1" &&
      loc.hostname !== "localhost" &&
      loc.origin &&
      loc.origin !== "null"
    ) {
      return loc.origin.replace(/\/+$/, "");
    }

    return DEFAULT_LOCAL_API_ORIGIN;
  }

  static getDemoApiOrigin() {
    const loc = typeof window !== "undefined" && window.location ? window.location : null;
    const isHttpsPage = Boolean(loc && loc.protocol === "https:");
    const raw = typeof window !== "undefined" ? window.CAMPUSFIX_DEMO_API_BASE_URL : null;
    const validDemo = normalizeConfiguredDemoApiOrigin(raw, isHttpsPage);
    if (validDemo) {
      return validDemo;
    }
    return this.getProductionApiOrigin();
  }

  static getApiOrigin() {
    if (this.isDemoSessionActive()) {
      return this.getDemoApiOrigin();
    }
    return this.getProductionApiOrigin();
  }

  static getApiBaseUrl() {
    return `${this.getApiOrigin()}/api/v1`;
  }

  static resolveAssetUrl(assetPath) {
    if (typeof assetPath !== "string") return "";
    const trimmed = assetPath.trim();
    if (!trimmed.startsWith("/")) return "";
    return `${this.getApiOrigin()}${trimmed}`;
  }

  static _trackedBlobUrls = new Set();
  static _blobCleanupBound = false;
  static _toastTimers = new WeakMap();

  static _bindBlobCleanupListeners() {
    if (this._blobCleanupBound) return;
    if (typeof window !== "undefined" && typeof window.addEventListener === "function") {
      window.addEventListener("pagehide", () => {
        ApiClient.revokeProtectedBlobUrls();
      });
      this._blobCleanupBound = true;
    }
  }

  static _revokeSingleBlobUrl(blobUrl) {
    if (!blobUrl) return;
    if (typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
      URL.revokeObjectURL(blobUrl);
    }
    this._trackedBlobUrls.delete(blobUrl);
  }

  static revokeProtectedBlobUrls() {
    if (typeof URL !== "undefined" && typeof URL.revokeObjectURL === "function") {
      for (const blobUrl of this._trackedBlobUrls) {
        URL.revokeObjectURL(blobUrl);
      }
    }
    this._trackedBlobUrls.clear();
  }

  static getProtectedImageErrorMessage(err) {
    const status = err && typeof err.status === "number" ? err.status : null;
    const code = err && typeof err.code === "string" ? err.code : "";
    if (status === 404 || code === "NOT_FOUND") {
      return "Proof image is unavailable or was removed from the server.";
    }
    if (status === 401 || code === "UNAUTHORIZED") {
      return "Your session has expired. Please sign in again to view this proof image.";
    }
    if (status === 403 || code === "FORBIDDEN") {
      return "You do not have permission to view this proof image.";
    }
    if (status === 0 || code === "NETWORK_ERROR") {
      return "Unable to load the proof image due to a network error. Please check your connection and try again.";
    }
    if (code === "POPUP_BLOCKED") {
      return "Pop-up blocked. Please allow pop-ups in your browser to view the proof image.";
    }
    if (code === "INVALID_CONTENT") {
      return "The requested proof file could not be displayed as an image.";
    }
    if (code === "INVALID_PATH") {
      return "This proof image link is invalid.";
    }
    return "Unable to load the proof image right now. Please try again later.";
  }

  static showToast(message, type = "info", duration = 4000, dedupeKey = "") {
    if (typeof document === "undefined" || typeof document.createElement !== "function") {
      return null;
    }
    const safeType = type === "success" || type === "error" || type === "info" ? type : "info";
    const safeMessage = message === null || message === undefined ? "" : String(message);
    if (!safeMessage) return null;

    let container = typeof document.getElementById === "function"
      ? document.getElementById("toastContainer")
      : null;
    if (!container) {
      if (!document.body || typeof document.body.appendChild !== "function") return null;
      container = document.createElement("div");
      container.id = "toastContainer";
      container.className = "stitch-toast-container";
      container.setAttribute("aria-live", "polite");
      container.setAttribute("aria-atomic", "true");
      document.body.appendChild(container);
    }

    const activeKey = dedupeKey ? String(dedupeKey) : `${safeType}:${safeMessage}`;
    const existingList = typeof container.querySelectorAll === "function"
      ? container.querySelectorAll(".stitch-toast")
      : (Array.isArray(container.children) ? container.children : []);
    for (const existing of existingList) {
      if (
        existing
        && typeof existing.getAttribute === "function"
        && existing.getAttribute("data-toast-key") === activeKey
      ) {
        const existingContent = typeof existing.querySelector === "function"
          ? existing.querySelector(".stitch-toast-content")
          : null;
        if (existingContent) existingContent.textContent = safeMessage;
        const oldTimer = this._toastTimers.get(existing);
        if (oldTimer) clearTimeout(oldTimer);
        const refreshedTimer = setTimeout(() => {
          existing.style.opacity = "0";
          existing.style.transform = "translateY(-10px)";
          setTimeout(() => {
            if (existing.parentNode) existing.parentNode.removeChild(existing);
          }, 200);
        }, duration);
        this._toastTimers.set(existing, refreshedTimer);
        return existing;
      }
    }

    const toast = document.createElement("div");
    toast.className = `stitch-toast toast-${safeType}`;
    toast.setAttribute("role", "status");
    toast.setAttribute("data-toast-key", activeKey);

    let iconPaths = '<circle cx="12" cy="12" r="9"/><path d="m8.5 12.5 2.4 2.4 4.8-5"/>';
    if (safeType === "error") {
      iconPaths = '<circle cx="12" cy="12" r="9"/><line x1="12" y1="8" x2="12" y2="12"/><line x1="12" y1="16" x2="12.01" y2="16"/>';
    } else if (safeType === "info") {
      iconPaths = '<circle cx="12" cy="12" r="9"/><line x1="12" y1="16" x2="12" y2="12"/><line x1="12" y1="8" x2="12.01" y2="8"/>';
    }

    const iconWrap = document.createElement("span");
    iconWrap.className = "stitch-toast-icon";
    iconWrap.setAttribute("aria-hidden", "true");
    iconWrap.innerHTML = `<svg class="ui-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${iconPaths}</svg>`;

    const contentEl = document.createElement("div");
    contentEl.className = "stitch-toast-content";
    contentEl.textContent = safeMessage;

    const closeBtn = document.createElement("button");
    closeBtn.className = "stitch-toast-close";
    closeBtn.type = "button";
    closeBtn.setAttribute("aria-label", "Dismiss notification");
    closeBtn.textContent = "\u00d7";

    const dismissToast = () => {
      const currentTimer = this._toastTimers.get(toast);
      if (currentTimer) {
        clearTimeout(currentTimer);
        this._toastTimers.delete(toast);
      }
      toast.style.opacity = "0";
      toast.style.transform = "translateY(-10px)";
      setTimeout(() => {
        if (toast.parentNode) toast.parentNode.removeChild(toast);
      }, 200);
    };

    closeBtn.addEventListener("click", dismissToast);
    toast.appendChild(iconWrap);
    toast.appendChild(contentEl);
    toast.appendChild(closeBtn);
    container.appendChild(toast);

    const removeTimeout = setTimeout(dismissToast, duration);
    this._toastTimers.set(toast, removeTimeout);
    return toast;
  }

  static async fetchProtectedImageBlobUrl(assetPath) {
    if (typeof assetPath !== "string") {
      const err = new Error("Invalid image path.");
      err.code = "INVALID_PATH";
      throw err;
    }
    const trimmed = assetPath.trim();
    if (!/^\/uploads\/[A-Za-z0-9_-]+\.(jpg|jpeg|png|webp)$/i.test(trimmed)) {
      const err = new Error("Invalid protected upload image path.");
      err.code = "INVALID_PATH";
      throw err;
    }

    if (!this.getUser()) {
      const err = new Error("Authentication required to view image.");
      err.status = 401;
      err.code = "UNAUTHORIZED";
      throw err;
    }

    const url = this.resolveAssetUrl(trimmed);
    let response;
    try {
      response = await fetch(url, {
        method: "GET",
        credentials: "include",
      });
    } catch (_) {
      const err = new Error("Unable to load protected image due to a network error.");
      err.status = 0;
      err.code = "NETWORK_ERROR";
      throw err;
    }

    if (!response.ok) {
      const err = new Error(`Unable to load protected image (HTTP ${response.status}).`);
      err.status = response.status;
      if (response.status === 404) err.code = "NOT_FOUND";
      else if (response.status === 401) err.code = "UNAUTHORIZED";
      else if (response.status === 403) err.code = "FORBIDDEN";
      else err.code = "HTTP_ERROR";
      throw err;
    }

    const blob = await response.blob();
    if (blob && blob.type && !String(blob.type).toLowerCase().startsWith("image/")) {
      const err = new Error("Unexpected non-image content returned.");
      err.code = "INVALID_CONTENT";
      throw err;
    }
    if (typeof URL === "undefined" || typeof URL.createObjectURL !== "function") {
      throw new Error("Blob URL creation is not supported in this environment.");
    }

    this._bindBlobCleanupListeners();
    const blobUrl = URL.createObjectURL(blob);
    this._trackedBlobUrls.add(blobUrl);
    return blobUrl;
  }

  static async openProtectedImage(event, assetPath) {
    if (event && typeof event.preventDefault === "function") {
      event.preventDefault();
    }
    const blobUrl = await this.fetchProtectedImageBlobUrl(assetPath);
    try {
      if (typeof window !== "undefined" && typeof window.open === "function") {
        const opened = window.open(blobUrl, "_blank", "noopener,noreferrer");
        if (opened === null) {
          const popupErr = new Error("Browser blocked opening proof image.");
          popupErr.code = "POPUP_BLOCKED";
          throw popupErr;
        }
      }
    } catch (err) {
      this._revokeSingleBlobUrl(blobUrl);
      throw err;
    }
    return blobUrl;
  }

  static _csrfToken = null;

  static clearCsrfToken() {
    this._csrfToken = null;
  }

  static _readCsrfCookie() {
    if (typeof document === "undefined" || typeof document.cookie !== "string" || !document.cookie) {
      return null;
    }
    const pairs = document.cookie.split(";");
    for (const pair of pairs) {
      const eqIdx = pair.indexOf("=");
      if (eqIdx === -1) continue;
      const name = pair.slice(0, eqIdx).trim();
      if (name === "campus_fix_csrf") {
        return decodeURIComponent(pair.slice(eqIdx + 1).trim());
      }
    }
    return null;
  }

  static getCsrfToken() {
    return this._csrfToken || this._readCsrfCookie() || null;
  }

  static async ensureCsrfToken() {
    const existing = this.getCsrfToken();
    if (existing) return existing;
    const url = `${this.getApiBaseUrl()}/auth/csrf`;
    const response = await fetch(url, {
      method: "GET",
      credentials: "include",
    });
    if (!response.ok) return null;
    const data = await response.json().catch(() => ({}));
    if (data && typeof data.csrf_token === "string" && data.csrf_token) {
      this._csrfToken = data.csrf_token;
      return this._csrfToken;
    }
    return this._readCsrfCookie();
  }

  static _isLoginPath() {
    if (typeof window === "undefined" || !window.location) return false;
    const p = window.location.pathname || "";
    return p.endsWith("index.html") || p === "/";
  }

  static getUser() {
    if (this.isDemoSessionActive()) {
      const store = this._getSessionStorage();
      const demoUserStr = store && typeof store.getItem === "function"
        ? store.getItem(DEMO_USER_STORAGE_KEY)
        : null;
      if (!demoUserStr) return null;
      try {
        return JSON.parse(demoUserStr);
      } catch (_) {
        if (store && typeof store.removeItem === "function") {
          store.removeItem(DEMO_USER_STORAGE_KEY);
        }
        return null;
      }
    }
    const userStr = localStorage.getItem("campus_fix_user");
    if (!userStr) return null;
    try {
      return JSON.parse(userStr);
    } catch (_) {
      localStorage.removeItem("campus_fix_user");
      return null;
    }
  }

  static setUser(user) {
    // Purge any legacy JWT key and persist strictly non-secret display metadata.
    // Demo tab sessions store user metadata in sessionStorage so they never overwrite
    // a production tab's localStorage["campus_fix_user"] on the same origin.
    localStorage.removeItem("campus_fix_token");
    if (this.isDemoSessionActive()) {
      const store = this._getSessionStorage();
      if (!store) return;
      if (!user || typeof user !== "object") {
        if (typeof store.removeItem === "function") store.removeItem(DEMO_USER_STORAGE_KEY);
        return;
      }
      const safeDemoUser = {};
      for (const field of SAFE_USER_DISPLAY_FIELDS) {
        if (user[field] !== undefined) {
          safeDemoUser[field] = user[field];
        }
      }
      if (safeDemoUser.user_id === undefined && safeDemoUser.id !== undefined) {
        safeDemoUser.user_id = safeDemoUser.id;
      }
      if (typeof store.setItem === "function") {
        store.setItem(DEMO_USER_STORAGE_KEY, JSON.stringify(safeDemoUser));
      }
      return;
    }
    if (!user || typeof user !== "object") {
      localStorage.removeItem("campus_fix_user");
      return;
    }
    const safeUser = {};
    for (const field of SAFE_USER_DISPLAY_FIELDS) {
      if (user[field] !== undefined) {
        safeUser[field] = user[field];
      }
    }
    if (safeUser.user_id === undefined && safeUser.id !== undefined) {
      safeUser.user_id = safeUser.id;
    }
    localStorage.setItem("campus_fix_user", JSON.stringify(safeUser));
  }

  static async logout() {
    const wasDemo = this.isDemoSessionActive();
    const targetBase = `${wasDemo ? this.getDemoApiOrigin() : this.getApiOrigin()}/api/v1`;
    try {
      const csrfToken = this.getCsrfToken();
      const headers = csrfToken ? { "X-CSRF-Token": csrfToken } : {};
      await fetch(`${targetBase}/auth/logout`, {
        method: "POST",
        credentials: "include",
        headers,
      }).catch(() => {});
    } finally {
      this.revokeProtectedBlobUrls();
      this.clearCsrfToken();
      this.setDemoSessionActive(false);
      if (!wasDemo) {
        localStorage.removeItem("campus_fix_token");
        localStorage.removeItem("campus_fix_user");
      }
      if (typeof window !== "undefined" && window.location) {
        window.location.href = "index.html";
      }
    }
  }

  static async verifySession() {
    try {
      const me = await this.getMe();
      const existing = this.getUser() || {};
      this.setUser({ ...existing, ...me, user_id: me.id });
      return true;
    } catch (_) {
      return false;
    }
  }

  static async request(endpoint, options = {}) {
    const { apiMode = null, timeoutMs = 0, ...fetchOptions } = options || {};
    let origin;
    if (apiMode === "demo") {
      origin = this.getDemoApiOrigin();
    } else if (apiMode === "production") {
      origin = this.getProductionApiOrigin();
    } else {
      origin = this.getApiOrigin();
    }
    const url = `${origin}/api/v1${endpoint}`;
    const method = String(fetchOptions.method || "GET").toUpperCase();
    const normalizedEndpoint = String(endpoint || "").split("?")[0];
    const requestIsDemo = apiMode === "demo" || (apiMode !== "production" && this.isDemoSessionActive());

    const headers = {
      ...(fetchOptions.headers || {})
    };

    if (!(fetchOptions.body instanceof FormData) && !headers["Content-Type"]) {
      headers["Content-Type"] = "application/json";
    }

    if (CSRF_PROTECTED_METHODS.has(method) && !PREAUTH_ENDPOINTS.has(normalizedEndpoint)) {
      const csrfToken = this.getCsrfToken() || (await this.ensureCsrfToken().catch(() => null));
      if (csrfToken) {
        headers["X-CSRF-Token"] = csrfToken;
      }
    }

    const controller =
      timeoutMs > 0 && typeof AbortController !== "undefined" ? new AbortController() : null;
    const timeoutId =
      controller && timeoutMs > 0 ? setTimeout(() => controller.abort(), timeoutMs) : null;

    try {
      const response = await fetch(url, {
        ...fetchOptions,
        method,
        headers,
        credentials: "include",
        ...(controller ? { signal: controller.signal } : {}),
      });

      const data = await response.json().catch(() => ({}));

      if (response.status === 401) {
        if (PREAUTH_ENDPOINTS.has(normalizedEndpoint)) {
          throw new Error(extractSafeErrorDetail(data, "Invalid email or password."));
        }
        // Session expired, invalid, or revoked server-side
        this.clearCsrfToken();
        this.setDemoSessionActive(false);
        if (!requestIsDemo) {
          localStorage.removeItem("campus_fix_token");
          localStorage.removeItem("campus_fix_user");
        }
        if (!this._isLoginPath() && typeof window !== "undefined" && window.location) {
          window.location.href = requestIsDemo ? "index.html?demo=expired" : "index.html";
        }
        throw new Error(
          requestIsDemo
            ? "Demo session expired or the sandbox reset. Please click Start Demo to try again."
            : "Session expired. Please log in again."
        );
      }

      if (!response.ok) {
        if (response.status === 429) {
          const retryRaw =
            response.headers && typeof response.headers.get === "function"
              ? response.headers.get("Retry-After")
              : null;
          const retrySeconds = retryRaw && /^\d+$/.test(retryRaw.trim()) ? parseInt(retryRaw.trim(), 10) : 0;
          const fallback429 =
            retrySeconds > 0
              ? `Too many requests. Please try again in ${retrySeconds} second${retrySeconds === 1 ? "" : "s"}.`
              : "Too many requests. Please wait a minute and try again.";
          throw new Error(
            retrySeconds > 0 ? fallback429 : extractSafeErrorDetail(data, fallback429)
          );
        }
        if (
          requestIsDemo &&
          response.status === 404 &&
          (!data || typeof data.detail !== "string" || !data.detail.trim())
        ) {
          throw new Error(
            "The demo sandbox service is currently unavailable. Please try again later or register an institutional account."
          );
        }
        throw new Error(extractSafeErrorDetail(data, "Something went wrong with the request"));
      }

      return data;
    } catch (err) {
      if (err && err.name === "AbortError") {
        const timeoutErr = new Error(
          requestIsDemo
            ? "The demo server is taking longer than expected to wake up. Please try again in a moment."
            : "Request timed out. Please try again."
        );
        console.error(`API Error [${endpoint}]:`, timeoutErr);
        throw timeoutErr;
      }
      if (
        requestIsDemo &&
        err &&
        (err.name === "TypeError" || /failed to fetch|networkerror/i.test(String(err.message || "")))
      ) {
        const netErr = new Error(
          "Unable to reach the demo backend right now. It may be waking up or unavailable — please retry shortly."
        );
        console.error(`API Error [${endpoint}]:`, netErr);
        throw netErr;
      }
      console.error(`API Error [${endpoint}]:`, err);
      throw err;
    } finally {
      if (timeoutId !== null) clearTimeout(timeoutId);
    }
  }

  // Auth Endpoints
  static async login(email, password) {
    // Always route normal credential login to the production/default backend and clear any prior demo tab state.
    this.setDemoSessionActive(false);
    const data = await this.request("/auth/login", {
      method: "POST",
      apiMode: "production",
      body: JSON.stringify({ email, password })
    });
    this._csrfToken = (data && data.csrf_token) || this._readCsrfCookie() || null;
    this.setUser(data);
    return data;
  }

  static async demoLogin(roleKey) {
    const useSeparateDemo = this.hasSeparateDemoBackend();
    this.clearCsrfToken();
    try {
      const data = await this.request("/auth/demo-login", {
        method: "POST",
        apiMode: useSeparateDemo ? "demo" : "production",
        timeoutMs: DEMO_LOGIN_TIMEOUT_MS,
        body: JSON.stringify({ role_key: roleKey })
      });
      this._csrfToken = (data && data.csrf_token) || this._readCsrfCookie() || null;
      if (useSeparateDemo) {
        this.setDemoSessionActive(true);
      }
      this.setUser(data);
      return data;
    } catch (err) {
      if (useSeparateDemo) {
        this.setDemoSessionActive(false);
      }
      throw err;
    }
  }

  static async register(userData) {
    // Always route normal registration to the production/default backend and clear any prior demo tab state.
    this.setDemoSessionActive(false);
    const data = await this.request("/auth/register", {
      method: "POST",
      apiMode: "production",
      body: JSON.stringify(userData)
    });
    this._csrfToken = (data && data.csrf_token) || this._readCsrfCookie() || null;
    this.setUser(data);
    return data;
  }

  static async getMe() {
    return this.request("/auth/me");
  }

  static async getProfile() {
    return this.request("/auth/me");
  }

  static async updateProfile(profileData) {
    return this.request("/auth/me", {
      method: "PATCH",
      body: JSON.stringify(profileData)
    });
  }

  static async changePassword(currentPassword, newPassword) {
    return this.request("/auth/change-password", {
      method: "POST",
      body: JSON.stringify({ current_password: currentPassword, new_password: newPassword })
    });
  }

  static async getRegistrationPolicy(options = {}) {
    return this.request("/auth/registration-policy", options);
  }

  // Departments
  static async getDepartments(options = {}) {
    return this.request("/departments", options);
  }

  static async getDepartmentStats(deptId) {
    return this.request(`/departments/${deptId}/stats`);
  }

  // Issues
  static async getIssues(params = {}) {
    const clean = {};
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        clean[k] = String(v).trim();
      }
    });
    const query = new URLSearchParams(clean).toString();
    return this.request(`/issues${query ? `?${query}` : ""}`);
  }

  static async downloadIssuesExport(format, params = {}) {
    const safeFmt = format === "pdf" ? "pdf" : "csv";
    const clean = {};
    Object.entries(params || {}).forEach(([k, v]) => {
      if (v !== undefined && v !== null && String(v).trim() !== "") {
        clean[k] = String(v).trim();
      }
    });
    const query = new URLSearchParams(clean).toString();
    const url = `${this.getApiBaseUrl()}/issues/export/${safeFmt}${query ? `?${query}` : ""}`;
    const response = await fetch(url, {
      method: "GET",
      credentials: "include",
    });
    if (!response.ok) {
      let detail = `Export failed (HTTP ${response.status})`;
      try {
        const errData = await response.json();
        detail = extractSafeErrorDetail(errData, detail);
      } catch (_) {}
      throw new Error(detail);
    }
    const blob = await response.blob();
    const ext = safeFmt === "pdf" ? "pdf" : "csv";
    const objectUrl = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = `campusfix-issues-report.${ext}`;
    document.body.appendChild(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(objectUrl), 1500);
    return true;
  }

  static async getIssueById(issueId) {
    return this.request(`/issues/${issueId}`);
  }

  static async createIssue(issueData) {
    return this.request("/issues", {
      method: "POST",
      body: JSON.stringify(issueData)
    });
  }

  static async toggleUpvote(issueId) {
    return this.request(`/issues/${issueId}/upvote`, {
      method: "POST"
    });
  }

  static async getIssueComments(issueId) {
    return this.request(`/issues/${issueId}/comments`);
  }

  static async addComment(issueId, message, isStaffOnly = false) {
    return this.request(`/issues/${issueId}/comments`, {
      method: "POST",
      body: JSON.stringify({ message, is_staff_only_note: isStaffOnly })
    });
  }

  // Notifications
  static async getNotifications(limit = 25) {
    const safeLimit = Number.isInteger(Number(limit)) ? Math.min(Math.max(Number(limit), 1), 50) : 25;
    return this.request(`/notifications?limit=${safeLimit}`);
  }

  static async markNotificationRead(notificationId) {
    return this.request(`/notifications/${encodeURIComponent(String(notificationId))}/read`, {
      method: "POST"
    });
  }

  static async markAllNotificationsRead() {
    return this.request("/notifications/read-all", {
      method: "POST"
    });
  }

  static async verifyIssue(issueId, action, starRating = null, feedback = null) {
    return this.request(`/issues/${issueId}/verify`, {
      method: "POST",
      body: JSON.stringify({ action, star_rating: starRating, feedback_comment: feedback })
    });
  }

  // Suggestions (Student Senate & Campus Improvements)
  static async getSuggestions(params = {}) {
    const query = new URLSearchParams(params).toString();
    return this.request(`/suggestions${query ? `?${query}` : ""}`);
  }

  static async createSuggestion(suggestionData) {
    return this.request("/suggestions", {
      method: "POST",
      body: JSON.stringify(suggestionData)
    });
  }

  static async toggleSuggestionUpvote(suggestionId) {
    return this.request(`/suggestions/${suggestionId}/upvote`, {
      method: "POST"
    });
  }

  // Staff / Supervisor / Technician Operations
  static async getTechnicians(trade = null) {
    const query = trade ? `?trade=${trade}` : "";
    return this.request(`/staff/technicians${query}`);
  }

  static async getMyTasks() {
    return this.request("/staff/my-tasks");
  }

  static async assignTicket(issueId, techId) {
    return this.request(`/staff/issues/${issueId}/assign`, {
      method: "PUT",
      body: JSON.stringify({ assigned_technician_id: techId })
    });
  }

  static async updateStatus(issueId, status, note = null) {
    return this.request(`/staff/issues/${issueId}/status`, {
      method: "PUT",
      body: JSON.stringify({ status, resolution_note: note })
    });
  }

  static async uploadFile(file) {
    if (!file) throw new Error("No file selected for upload.");
    const formData = new FormData();
    formData.append("file", file);
    return this.request("/uploads", {
      method: "POST",
      body: formData
    });
  }

  static async uploadProof(issueId, photoUrl, note = null) {
    const formData = new FormData();
    formData.append("photo_url", photoUrl);
    formData.append("photo_type", "AFTER_FIX");
    if (note) formData.append("resolution_note", note);

    return this.request(`/staff/issues/${issueId}/proof`, {
      method: "POST",
      body: formData
    });
  }

  // Admin & Governance
  static async getAdminDashboard() {
    return this.request("/admin/dashboard");
  }

  static async getBroadcasts() {
    return this.request("/admin/broadcasts");
  }

  static async createBroadcast(title, message, scope = "CAMPUS_WIDE") {
    return this.request("/admin/broadcasts", {
      method: "POST",
      body: JSON.stringify({ title, message, scope })
    });
  }

  static async updateBroadcast(noticeId, updates) {
    return this.request(`/admin/broadcasts/${encodeURIComponent(String(noticeId))}`, {
      method: "PUT",
      body: JSON.stringify(updates)
    });
  }

  static async deleteBroadcast(noticeId) {
    return this.request(`/admin/broadcasts/${encodeURIComponent(String(noticeId))}`, {
      method: "DELETE"
    });
  }

  static async getAuditReport() {
    return this.request("/admin/audit-report");
  }
}

if (typeof module !== "undefined" && module.exports) {
  module.exports = ApiClient;
}
