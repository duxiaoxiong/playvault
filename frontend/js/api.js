/** API client for PlayVault backend with single-flight Admin PIN prompt, timeouts & client UID scope. */

import { t } from "./i18n.js";
import { pushOverlay, removeOverlay } from "./overlay.js";
import { esc } from "./utils.js";

const PIN_KEY = "playvault_admin_pin";
const VIEW_UID_KEY = "playvault_view_uid";
let activePinPromise = null;

export function getSavedAdminPin() {
  try {
    return sessionStorage.getItem(PIN_KEY) || "";
  } catch {
    return "";
  }
}

export function setSavedAdminPin(pin) {
  try {
    if (pin) sessionStorage.setItem(PIN_KEY, pin);
    else sessionStorage.removeItem(PIN_KEY);
  } catch {
    // ignore sessionStorage errors
  }
}

export function getViewUid() {
  try {
    const v = localStorage.getItem(VIEW_UID_KEY);
    return v && /^\d+$/.test(v) ? Number(v) : null;
  } catch {
    return null;
  }
}

export function setViewUid(uid) {
  try {
    if (uid !== null && uid !== undefined && /^\d+$/.test(String(uid))) {
      localStorage.setItem(VIEW_UID_KEY, String(uid));
    } else {
      localStorage.removeItem(VIEW_UID_KEY);
    }
  } catch {
    // ignore
  }
}

function promptAdminPin(initialError = "") {
  if (activePinPromise) return activePinPromise;

  activePinPromise = new Promise((resolve) => {
    const root = document.getElementById("pin-modal-root");
    if (!root) {
      activePinPromise = null;
      resolve(null);
      return;
    }

    let settled = false;
    const cleanup = (val) => {
      if (settled) return;
      settled = true;
      removeOverlay("pin-modal");
      root.innerHTML = "";
      activePinPromise = null;
      resolve(val);
    };

    root.innerHTML = `
      <div class="modal-backdrop modal-backdrop-top" id="pin-backdrop">
        <div class="modal-card modal-card-sm" role="dialog" aria-modal="true" aria-label="${esc(t("pin.title"))}">
          <div class="modal-head">
            <div>
              <div class="modal-title">${esc(t("pin.title"))}</div>
              <div class="modal-sub">${esc(t("pin.desc"))}</div>
            </div>
          </div>
          <form id="pin-form" class="modal-body">
            <input type="password" id="pin-input" class="glass-input" autocomplete="current-password"
                   inputmode="numeric" placeholder="${esc(t("pin.placeholder"))}" required />
            <div id="pin-err" class="form-banner error" style="display:${initialError ? "block" : "none"}">${esc(initialError)}</div>
            <div class="modal-actions">
              <button type="button" class="btn-glass" id="pin-cancel">${esc(t("pin.cancel"))}</button>
              <button type="submit" class="btn-primary-ps" id="pin-submit">${esc(t("pin.submit"))}</button>
            </div>
          </form>
        </div>
      </div>
    `;

    const card = root.querySelector(".modal-card");
    pushOverlay({ id: "pin-modal", container: card, onClose: () => cleanup(null) });

    const input = root.querySelector("#pin-input");
    const errEl = root.querySelector("#pin-err");
    const submitBtn = root.querySelector("#pin-submit");
    input?.focus();

    root.querySelector("#pin-cancel")?.addEventListener("click", () => cleanup(null));
    root.querySelector("#pin-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pin-backdrop") cleanup(null);
    });

    root.querySelector("#pin-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const pin = (input?.value || "").trim();
      if (!pin || settled) return;
      submitBtn.disabled = true;
      try {
        const res = await fetch("/api/auth/verify", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin }),
        });
        if (settled) return;
        if (!res.ok) {
          let errMsg = t("pin.wrong");
          try {
            const j = await res.json();
            if (j?.detail) errMsg = j.detail;
          } catch {
            // default message
          }
          errEl.textContent = errMsg;
          errEl.style.display = "block";
          submitBtn.disabled = false;
          input?.select();
          return;
        }
        setSavedAdminPin(pin);
        cleanup(pin);
      } catch (err) {
        if (settled) return;
        errEl.textContent = err.message || t("pin.wrong");
        errEl.style.display = "block";
        submitBtn.disabled = false;
      }
    });
  });

  return activePinPromise;
}

function withUid(url, uidOverride = undefined) {
  const uid = uidOverride !== undefined ? uidOverride : getViewUid();
  if (uid === null || uid === undefined) return url;
  const sep = url.includes("?") ? "&" : "?";
  return `${url}${sep}uid=${encodeURIComponent(uid)}`;
}

async function request(url, options = {}) {
  const method = (options.method || "GET").toUpperCase();
  const pin = getSavedAdminPin();
  const headers = {
    ...(method !== "GET" ? { "Content-Type": "application/json" } : {}),
    ...(pin && method !== "GET" ? { "X-Admin-Pin": pin } : {}),
    ...(options.headers || {}),
  };

  const controller = new AbortController();
  const timeoutMs = options.timeoutMs ?? 25000;
  let timedOut = false;
  const timer = timeoutMs > 0 ? setTimeout(() => { timedOut = true; controller.abort(); }, timeoutMs) : null;

  let externalAbortHandler = null;
  if (options.signal) {
    if (options.signal.aborted) {
      if (timer) clearTimeout(timer);
      throw new DOMException("Aborted", "AbortError");
    }
    externalAbortHandler = () => controller.abort();
    options.signal.addEventListener("abort", externalAbortHandler, { once: true });
  }

  let res;
  try {
    res = await fetch(url, {
      ...options,
      method,
      headers,
      signal: controller.signal,
    });
  } catch (err) {
    if (timedOut) throw new Error("Request timeout");
    throw err;
  } finally {
    if (timer) clearTimeout(timer);
    if (externalAbortHandler && options.signal) {
      options.signal.removeEventListener("abort", externalAbortHandler);
    }
  }

  if (res.status === 401 && !options._retried && !options.skipPinPrompt) {
    setSavedAdminPin("");
    const entered = await promptAdminPin();
    if (!entered) {
      throw new Error(t("pin.required"));
    }
    return request(url, { ...options, _retried: true });
  }

  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const msg = (data && (data.detail || data.error)) || `HTTP ${res.status}`;
    throw Object.assign(new Error(msg), { status: res.status });
  }
  return data;
}

export const api = {
  getStatus: (opts = {}) => request(withUid("/api/status", opts.uid), { timeoutMs: 8000, ...opts }),
  triggerSync: () => request("/api/sync", { method: "POST", timeoutMs: 15000 }),
  verifyPin: (pin) =>
    request("/api/auth/verify", {
      method: "POST",
      body: JSON.stringify({ pin }),
      skipPinPrompt: true,
    }),
  getConnection: (opts = {}) => request("/api/connection", opts),
  updateConnection: (payload, opts = {}) =>
    request("/api/connection", { method: "PUT", body: JSON.stringify(payload), ...opts }),
  testConnection: (payload, opts = {}) =>
    request("/api/connection/test", { method: "POST", body: JSON.stringify(payload), timeoutMs: 30000, ...opts }),
  checkHelper: (payload, opts = {}) =>
    request("/api/helper/check", { method: "POST", body: JSON.stringify(payload), timeoutMs: 25000, ...opts }),
  startHelperPair: (payload, opts = {}) =>
    request("/api/helper/pair/start", { method: "POST", body: JSON.stringify(payload), timeoutMs: 25000, ...opts }),
  confirmHelperPair: (payload, opts = {}) =>
    request("/api/helper/pair/confirm", { method: "POST", body: JSON.stringify(payload), timeoutMs: 25000, ...opts }),
  cancelHelperPair: (sessionId = null) =>
    request("/api/helper/pair/cancel", {
      method: "POST",
      body: JSON.stringify({ session_id: sessionId }),
      timeoutMs: 8000,
      skipPinPrompt: true,
    }),
  forgetHelperPeer: (opts = {}) =>
    request("/api/helper/forget", { method: "POST", timeoutMs: 10000, ...opts }),
  selectProfile: (uid) =>
    request("/api/profile/select", { method: "POST", body: JSON.stringify({ uid }) }),
  renameProfile: (uid, username) =>
    request("/api/profile/rename", { method: "POST", body: JSON.stringify({ uid, username }) }),
  getGames: (opts = {}) => request(withUid("/api/games", opts.uid), opts),
  getGameProgress: (titleId, opts = {}) =>
    request(withUid(`/api/games/${encodeURIComponent(titleId)}/progress`, opts.uid), opts),
  getGameWiki: (titleId, opts = {}) =>
    request(`/api/games/${encodeURIComponent(titleId)}/wiki`, opts),
  scanGameSaves: (titleId, opts = {}) =>
    request(withUid(`/api/games/${encodeURIComponent(titleId)}/saves/scan`, opts.uid), {
      method: "POST",
      timeoutMs: 120000,
      ...opts,
    }),
  importGameSave: (titleId, uid, file) =>
    request(withUid(`/api/games/${encodeURIComponent(titleId)}/saves/import`, uid), {
      method: "POST",
      headers: { "Content-Type": "application/octet-stream" },
      body: file,
      timeoutMs: 180000,
    }),
  pinGame: (titleId, pinned) =>
    request(withUid(`/api/games/${encodeURIComponent(titleId)}/pin`), {
      method: "POST",
      body: JSON.stringify({ pinned }),
    }),
  getTrophies: (opts = {}) => request(withUid("/api/trophies", opts.uid), opts),
  getTrophySet: (npCommId, filter = "all", sort = "default", group = "all", opts = {}) =>
    request(
      withUid(
        `/api/trophies/${encodeURIComponent(npCommId)}?filter=${encodeURIComponent(filter)}&sort=${encodeURIComponent(sort)}&group=${encodeURIComponent(group)}`,
        opts.uid
      ),
      opts
    ),
  getPs4TrophySetup: (opts = {}) => request("/api/trophies/ps4/setup", opts),
  savePs4TrophyKey: (payload, opts = {}) =>
    request("/api/trophies/ps4/key", {
      method: "PUT",
      body: JSON.stringify(payload),
      timeoutMs: 120000,
      ...opts,
    }),
  clearPs4TrophyKey: (opts = {}) => request("/api/trophies/ps4/key", { method: "DELETE", ...opts }),
  verifyPs4TrophyKey: (opts = {}) =>
    request("/api/trophies/ps4/verify", { method: "POST", timeoutMs: 120000, ...opts }),
  pinTrophy: (npCommId, trophyId, pinned) =>
    request(withUid(`/api/trophies/${encodeURIComponent(npCommId)}/${trophyId}/pin`), {
      method: "POST",
      body: JSON.stringify({ pinned }),
    }),
  getMedia: ({ kind = "all", titleId = "", favorited = null, archived = null, q = "", sort = "newest", limit = 0, offset = 0, signal } = {}) => {
    const params = new URLSearchParams({ kind, sort });
    if (titleId) params.set("title_id", titleId);
    if (favorited !== null) params.set("favorited", String(favorited));
    if (archived !== null) params.set("archived", String(archived));
    if (q) params.set("q", q);
    if (limit > 0) params.set("limit", String(limit));
    if (offset > 0) params.set("offset", String(offset));
    return request(`/api/media?${params.toString()}`, { signal });
  },
  setFavorite: (id, favorited) =>
    request(`/api/media/${encodeURIComponent(id)}/favorite`, {
      method: "POST",
      body: JSON.stringify({ favorited }),
    }),
  batchFavorite: (ids, favorited) =>
    request("/api/media/batch/favorite", {
      method: "POST",
      body: JSON.stringify({ ids, favorited }),
    }),
  deleteMedia: (id, scope) =>
    request(`/api/media/${encodeURIComponent(id)}?scope=${encodeURIComponent(scope)}`, {
      method: "DELETE",
    }),
  batchDeleteMedia: (ids, scope) =>
    request("/api/media/batch/delete", {
      method: "POST",
      body: JSON.stringify({ ids, scope }),
      timeoutMs: 60000,
    }),
  getStorage: (opts = {}) => request("/api/storage", opts),
  previewSettingsImpact: ({ videoCacheLimitMb = null, storageProfile = null } = {}) => {
    const p = new URLSearchParams();
    if (videoCacheLimitMb !== null) p.set("video_cache_limit_mb", String(videoCacheLimitMb));
    if (storageProfile !== null) p.set("storage_profile", storageProfile);
    return request(`/api/settings/preview-impact?${p.toString()}`);
  },
  updateSettings: (payload, opts = {}) =>
    request("/api/settings", { method: "PATCH", body: JSON.stringify(payload), ...opts }),
  previewPs5Cleanup: (kind = "all", olderThanDays = 0, opts = {}) =>
    request(`/api/storage/ps5-cleanup/preview?kind=${encodeURIComponent(kind)}&older_than_days=${olderThanDays}`, opts),
  executePs5Cleanup: (kind = "all", olderThanDays = 0, manifestId = "") =>
    request("/api/storage/ps5-cleanup", {
      method: "POST",
      body: JSON.stringify({ confirm: true, kind, older_than_days: olderThanDays, manifest_id: manifestId }),
      timeoutMs: 120000,
    }),
};
