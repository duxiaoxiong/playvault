/** Web Connection Onboarding & Diagnostics Modal (Standalone FTP & optional PS5Upload). */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { esc, showToast } from "../utils.js";

let activeClose = null;

export async function openConnectionModal({ initial = null, onSaved, onCancel } = {}) {
  const root = document.getElementById("modal-root");
  if (!root) return;
  if (activeClose) activeClose(false);

  const ac = new AbortController();
  let closed = false;

  let cfg = initial;
  if (!cfg) {
    try {
      cfg = await api.getConnection();
    } catch {
      cfg = {
        configured: false,
        provider: "ftp",
        console_addr: "",
        ftp_port: 2121,
        ftp_user: "anonymous",
        has_ftp_pass: false,
        engine_url: "",
      };
    }
  }
  if (closed) return;

  const state = {
    provider: cfg.provider === "ps5upload" ? "ps5upload" : "ftp",
    console_addr: cfg.console_addr || "",
    ftp_port: cfg.ftp_port || 2121,
    ftp_user: cfg.ftp_user || "anonymous",
    ftp_pass: "",
    clear_ftp_pass: false,
    has_ftp_pass: Boolean(cfg.has_ftp_pass),
    engine_url: cfg.engine_url || "",
    testing: false,
    saving: false,
    banner: null,
  };

  const close = (notifyCancel = true) => {
    if (closed) return;
    closed = true;
    activeClose = null;
    ac.abort();
    removeOverlay("conn-modal");
    root.innerHTML = "";
    if (notifyCancel) onCancel?.();
  };
  activeClose = close;

  const syncInputsToState = () => {
    const addrEl = root.querySelector("#conn-ip");
    const portEl = root.querySelector("#conn-ftp-port");
    const userEl = root.querySelector("#conn-ftp-user");
    const passEl = root.querySelector("#conn-ftp-pass");
    const clearEl = root.querySelector("#conn-clear-pass");
    const engEl = root.querySelector("#conn-engine-url");
    if (addrEl) state.console_addr = addrEl.value.trim();
    if (portEl) state.ftp_port = Number(portEl.value) || 2121;
    if (userEl) state.ftp_user = userEl.value.trim() || "anonymous";
    if (passEl) state.ftp_pass = passEl.value;
    if (clearEl) state.clear_ftp_pass = Boolean(clearEl.checked);
    if (engEl) state.engine_url = engEl.value.trim();
  };

  const renderBannerAndButtons = () => {
    const bannerEl = root.querySelector("#conn-banner-slot");
    if (bannerEl) {
      bannerEl.innerHTML = state.banner
        ? `<div class="form-banner ${state.banner.kind}">${esc(state.banner.text)}</div>`
        : "";
    }
    const testBtn = root.querySelector("#conn-test");
    const saveBtn = root.querySelector("#conn-save");
    if (testBtn) {
      testBtn.disabled = state.testing || state.saving;
      testBtn.textContent = state.testing ? t("conn.testing") : t("conn.test_btn");
    }
    if (saveBtn) {
      saveBtn.disabled = state.testing || state.saving;
      saveBtn.textContent = state.saving ? t("conn.saving") : t("conn.save_btn");
    }
  };

  const buildPayload = () => {
    syncInputsToState();
    const payload = {
      provider: state.provider,
      console_addr: state.console_addr,
      ftp_port: Math.max(1, Math.min(65535, Number(state.ftp_port) || 2121)),
      ftp_user: state.ftp_user || "anonymous",
      ftp_pass: state.clear_ftp_pass
        ? ""
        : state.ftp_pass !== ""
          ? state.ftp_pass
          : state.has_ftp_pass
            ? null
            : "",
      clear_ftp_pass: state.clear_ftp_pass,
      engine_url: state.engine_url,
    };
    if (!payload.console_addr) {
      state.banner = { kind: "error", text: t("conn.ip_required") };
      renderBannerAndButtons();
      root.querySelector("#conn-ip")?.focus();
      return null;
    }
    if (payload.provider === "ps5upload" && !payload.engine_url) {
      state.banner = { kind: "error", text: t("conn.engine_required") };
      renderBannerAndButtons();
      root.querySelector("#conn-engine-url")?.focus();
      return null;
    }
    return payload;
  };

  const render = () => {
    if (closed) return;
    const isFtp = state.provider === "ftp";
    root.innerHTML = `
      <div class="modal-backdrop" id="conn-backdrop">
        <div class="modal-card" role="dialog" aria-modal="true" aria-label="${esc(t("conn.title"))}">
          <div class="modal-head">
            <div>
              <div class="modal-title">${esc(t("conn.title"))}</div>
              <div class="modal-sub">${esc(t("conn.subtitle"))}</div>
            </div>
            <button type="button" class="icon-btn" id="conn-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>

          <form class="modal-body" id="conn-form" novalidate>
            <div class="mode-grid">
              <button type="button" class="mode-card ${isFtp ? "active" : ""}" data-provider="ftp">
                <div class="mode-card-head">
                  <strong>${esc(t("conn.mode_ftp"))}</strong>
                  <span class="pill ps5">${esc(t("conn.mode_ftp_badge"))}</span>
                </div>
                <div class="mode-card-desc">${esc(t("conn.mode_ftp_desc"))}</div>
              </button>

              <button type="button" class="mode-card ${!isFtp ? "active" : ""}" data-provider="ps5upload">
                <div class="mode-card-head">
                  <strong>${esc(t("conn.mode_ps5upload"))}</strong>
                  <span class="pill">${esc(t("conn.mode_ps5upload_badge"))}</span>
                </div>
                <div class="mode-card-desc">${esc(t("conn.mode_ps5upload_desc"))}</div>
              </button>
            </div>

            <div class="form-grid">
              <label class="field-group ${isFtp ? "" : "field-span-2"}">
                <span class="field-label">${esc(t("conn.ip"))}</span>
                <input id="conn-ip" class="glass-input" type="text" inputmode="decimal" placeholder="192.168.50.2"
                       value="${esc(state.console_addr)}" />
              </label>

              ${
                isFtp
                  ? `<div class="field-group">
                      <span class="field-label">${esc(t("conn.ftp_port"))}</span>
                      <div style="display:flex;gap:6px;align-items:center">
                        <input id="conn-ftp-port" class="glass-input tabular" type="number" inputmode="numeric" min="1" max="65535"
                               value="${esc(state.ftp_port)}" />
                      </div>
                      <div class="port-presets">
                        <button type="button" class="filter-pill btn-xs ${Number(state.ftp_port) === 2121 ? "active" : ""}" data-preset-port="2121">${esc(t("conn.port_ftpsrv"))}</button>
                        <button type="button" class="filter-pill btn-xs ${Number(state.ftp_port) === 1337 ? "active" : ""}" data-preset-port="1337">${esc(t("conn.port_etahen"))}</button>
                      </div>
                    </div>
                    <label class="field-group">
                      <span class="field-label">${esc(t("conn.ftp_user"))}</span>
                      <input id="conn-ftp-user" class="glass-input" type="text" placeholder="anonymous"
                             value="${esc(state.ftp_user)}" />
                    </label>
                    <div class="field-group">
                      <span class="field-label">${esc(t("conn.ftp_pass"))}</span>
                      <input id="conn-ftp-pass" class="glass-input" type="password"
                             placeholder="${esc(state.has_ftp_pass ? t("conn.ftp_pass_saved") : t("conn.ftp_pass_empty"))}"
                             value="${esc(state.ftp_pass)}" ${state.clear_ftp_pass ? "disabled" : ""} />
                      ${
                        state.has_ftp_pass
                          ? `<label class="checkbox-inline">
                              <input type="checkbox" id="conn-clear-pass" ${state.clear_ftp_pass ? "checked" : ""} />
                              <span>${esc(t("conn.ftp_pass_clear"))}</span>
                            </label>`
                          : ""
                      }
                    </div>`
                  : `<label class="field-group field-span-2">
                      <span class="field-label">${esc(t("conn.engine_url"))}</span>
                      <input id="conn-engine-url" class="glass-input" type="url" placeholder="http://127.0.0.1:19113"
                             value="${esc(state.engine_url)}" />
                    </label>`
              }
            </div>

            <div id="conn-banner-slot">
              ${state.banner ? `<div class="form-banner ${state.banner.kind}">${esc(state.banner.text)}</div>` : ""}
            </div>

            <div class="modal-actions modal-actions-split">
              <button type="button" class="btn-glass" id="conn-later">${esc(t("conn.cancel_btn"))}</button>
              <div style="display:flex;gap:10px;flex-wrap:wrap">
                <button type="button" class="btn-glass" id="conn-test" ${state.testing || state.saving ? "disabled" : ""}>
                  ${esc(state.testing ? t("conn.testing") : t("conn.test_btn"))}
                </button>
                <button type="submit" class="btn-primary-ps" id="conn-save" ${state.saving || state.testing ? "disabled" : ""}>
                  ${esc(state.saving ? t("conn.saving") : t("conn.save_btn"))}
                </button>
              </div>
            </div>
          </form>
        </div>
      </div>
    `;

    pushOverlay({ id: "conn-modal", container: root.querySelector(".modal-card"), onClose: () => close(true) });

    root.querySelector("#conn-close")?.addEventListener("click", () => close(true));
    root.querySelector("#conn-later")?.addEventListener("click", () => close(true));
    root.querySelector("#conn-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "conn-backdrop") close(true);
    });

    root.querySelectorAll("[data-provider]").forEach((btn) => {
      btn.addEventListener("click", () => {
        syncInputsToState();
        state.provider = btn.dataset.provider;
        state.banner = null;
        render();
      });
    });

    root.querySelectorAll("[data-preset-port]").forEach((btn) => {
      btn.addEventListener("click", () => {
        syncInputsToState();
        state.ftp_port = Number(btn.dataset.presetPort);
        const portInput = root.querySelector("#conn-ftp-port");
        if (portInput) portInput.value = String(state.ftp_port);
        root.querySelectorAll("[data-preset-port]").forEach((b) =>
          b.classList.toggle("active", Number(b.dataset.presetPort) === state.ftp_port)
        );
      });
    });

    root.querySelector("#conn-clear-pass")?.addEventListener("change", (e) => {
      state.clear_ftp_pass = Boolean(e.target.checked);
      const passInput = root.querySelector("#conn-ftp-pass");
      if (passInput) {
        passInput.disabled = state.clear_ftp_pass;
        if (state.clear_ftp_pass) {
          passInput.value = "";
          state.ftp_pass = "";
        }
      }
    });

    root.querySelector("#conn-test")?.addEventListener("click", async () => {
      const payload = buildPayload();
      if (!payload) return;
      state.testing = true;
      state.banner = null;
      renderBannerAndButtons();
      try {
        const res = await api.testConnection(payload);
        if (closed) return;
        if (res.ok) {
          const names = (res.profiles || []).map((p) => p.username).filter(Boolean);
          const usersTxt = names.length ? t("conn.test_users", { names: names.join(", ") }) : "";
          state.banner = { kind: "ok", text: t("conn.test_ok", { ms: res.latency_ms, users: usersTxt }) };
        } else {
          state.banner = { kind: "error", text: t("conn.test_fail", { detail: res.detail || "unreachable" }) };
        }
      } catch (err) {
        if (closed) return;
        state.banner = { kind: "error", text: t("conn.test_fail", { detail: err.message }) };
      } finally {
        state.testing = false;
        if (!closed) renderBannerAndButtons();
      }
    });

    root.querySelector("#conn-form")?.addEventListener("submit", async (e) => {
      e.preventDefault();
      const payload = buildPayload();
      if (!payload) return;
      state.saving = true;
      state.banner = null;
      renderBannerAndButtons();
      try {
        await api.updateConnection(payload);
        if (closed) return;
        showToast(t("conn.saved_sync"));
        close(false);
        onSaved?.();
      } catch (err) {
        if (closed) return;
        state.saving = false;
        state.banner = { kind: "error", text: err.message };
        renderBannerAndButtons();
      }
    });
  };

  render();
}
