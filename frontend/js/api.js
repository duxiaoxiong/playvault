/** API client for PlayVault backend with Admin PIN prompt & single retry. */

import { t } from "./i18n.js";
import { esc } from "./utils.js";

const PIN_KEY = "playvault_admin_pin";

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

function promptAdminPin(initialError = "") {
  return new Promise((resolve) => {
    const root = document.getElementById("pin-modal-root");
    if (!root) {
      resolve(null);
      return;
    }

    const cleanup = (val) => {
      document.removeEventListener("keydown", onKey);
      root.innerHTML = "";
      resolve(val);
    };

    const onKey = (e) => {
      if (e.key === "Escape") cleanup(null);
    };
    document.addEventListener("keydown", onKey);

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
                   placeholder="${esc(t("pin.placeholder"))}" required />
            <div id="pin-err" class="form-banner error" style="display:${initialError ? "block" : "none"}">${esc(initialError)}</div>
            <div class="modal-actions">
              <button type="button" class="btn-glass" id="pin-cancel">${esc(t("pin.cancel"))}</button>
              <button type="submit" class="btn-primary-ps" id="pin-submit">${esc(t("pin.submit"))}</button>
            </div>
          </form>
        </div>
      </div>
    `;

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
      if (!pin) return;
      submitBtn.disabled = true;
      try {
        const res = await fetch("/api/auth/verify", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ pin }),
        });
        if (!res.ok) {
          errEl.textContent = t("pin.wrong");
          errEl.style.display = "block";
          submitBtn.disabled = false;
          input?.select();
          return;
        }
        setSavedAdminPin(pin);
        cleanup(pin);
      } catch (err) {
        errEl.textContent = err.message || t("pin.wrong");
        errEl.style.display = "block";
        submitBtn.disabled = false;
      }
    });
  });
}

async function request(url, options = {}) {
  const pin = getSavedAdminPin();
  const headers = {
    "Content-Type": "application/json",
    ...(pin ? { "X-Admin-Pin": pin } : {}),
    ...(options.headers || {}),
  };
  const res = await fetch(url, { ...options, headers });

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
    throw new Error(msg);
  }
  return data;
}

export const api = {
  getStatus: () => request("/api/status"),
  triggerSync: () => request("/api/sync", { method: "POST" }),
  verifyPin: (pin) =>
    request("/api/auth/verify", {
      method: "POST",
      body: JSON.stringify({ pin }),
      skipPinPrompt: true,
    }),
  getConnection: () => request("/api/connection"),
  updateConnection: (payload) =>
    request("/api/connection", { method: "PUT", body: JSON.stringify(payload) }),
  testConnection: (payload) =>
    request("/api/connection/test", { method: "POST", body: JSON.stringify(payload) }),
  selectProfile: (uid) =>
    request("/api/profile/select", { method: "POST", body: JSON.stringify({ uid }) }),
  renameProfile: (uid, username) =>
    request("/api/profile/rename", { method: "POST", body: JSON.stringify({ uid, username }) }),
  getGames: () => request("/api/games"),
  launchGame: (titleId) =>
    request(`/api/games/${encodeURIComponent(titleId)}/launch`, { method: "POST" }),
  getTrophies: () => request("/api/trophies"),
  getTrophySet: (npCommId, filter = "all", sort = "default") =>
    request(`/api/trophies/${encodeURIComponent(npCommId)}?filter=${filter}&sort=${sort}`),
  getMedia: ({ kind = "all", titleId = "", favorited = null, sort = "newest" } = {}) => {
    const params = new URLSearchParams({ kind, sort });
    if (titleId) params.set("title_id", titleId);
    if (favorited !== null) params.set("favorited", String(favorited));
    return request(`/api/media?${params.toString()}`);
  },
  setFavorite: (id, favorited) =>
    request(`/api/media/${encodeURIComponent(id)}/favorite`, {
      method: "POST",
      body: JSON.stringify({ favorited }),
    }),
  deleteMedia: (id, scope) =>
    request(`/api/media/${encodeURIComponent(id)}?scope=${encodeURIComponent(scope)}`, {
      method: "DELETE",
    }),
  getStorage: () => request("/api/storage"),
  updateSettings: (payload) =>
    request("/api/settings", { method: "PATCH", body: JSON.stringify(payload) }),
  previewPs5Cleanup: (kind = "all", olderThanDays = 0) =>
    request(`/api/storage/ps5-cleanup/preview?kind=${encodeURIComponent(kind)}&older_than_days=${olderThanDays}`),
  executePs5Cleanup: (kind = "all", olderThanDays = 0) =>
    request("/api/storage/ps5-cleanup", {
      method: "POST",
      body: JSON.stringify({ confirm: true, kind, older_than_days: olderThanDays }),
    }),
};
