/** Web Connection Onboarding & Diagnostics Modal (Standalone FTP & optional PS5Upload). */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { esc, showToast } from "../utils.js";

export async function openConnectionModal({ initial = null, onSaved } = {}) {
  const root = document.getElementById("modal-root");
  if (!root) return;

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

  let state = {
    provider: cfg.provider === "ps5upload" ? "ps5upload" : "ftp",
    console_addr: cfg.console_addr || "",
    ftp_port: cfg.ftp_port || 2121,
    ftp_user: cfg.ftp_user || "anonymous",
    ftp_pass: "",
    has_ftp_pass: Boolean(cfg.has_ftp_pass),
    engine_url: cfg.engine_url || "",
    testing: false,
    saving: false,
    banner: null, // { kind: 'ok'|'error', text: string }
  };

  const close = () => {
    document.removeEventListener("keydown", onKey);
    root.innerHTML = "";
  };

  const onKey = (e) => {
    if (e.key === "Escape") close();
  };
  document.addEventListener("keydown", onKey);

  const syncInputsToState = () => {
    const addrEl = root.querySelector("#conn-ip");
    const portEl = root.querySelector("#conn-ftp-port");
    const userEl = root.querySelector("#conn-ftp-user");
    const passEl = root.querySelector("#conn-ftp-pass");
    const engEl = root.querySelector("#conn-engine-url");
    if (addrEl) state.console_addr = addrEl.value.trim();
    if (portEl) state.ftp_port = Number(portEl.value) || 2121;
    if (userEl) state.ftp_user = userEl.value.trim() || "anonymous";
    if (passEl) state.ftp_pass = passEl.value;
    if (engEl) state.engine_url = engEl.value.trim();
  };

  const buildPayload = ({ testOnly = false } = {}) => {
    syncInputsToState();
    const payload = {
      provider: state.provider,
      console_addr: state.console_addr,
      ftp_port: Math.max(1, Math.min(65535, Number(state.ftp_port) || 2121)),
      ftp_user: state.ftp_user || "anonymous",
      ftp_pass: state.ftp_pass !== "" ? state.ftp_pass : (state.has_ftp_pass ? null : ""),
      engine_url: state.engine_url,
    };
    if (testOnly && !payload.console_addr) {
      state.banner = { kind: "error", text: t("conn.ip_required") };
      render();
      return null;
    }
    if (!payload.console_addr) {
      state.banner = { kind: "error", text: t("conn.ip_required") };
      render();
      return null;
    }
    if (payload.provider === "ps5upload" && !payload.engine_url) {
      state.banner = { kind: "error", text: t("conn.engine_required") };
      render();
      return null;
    }
    return payload;
  };

  const render = () => {
    const isFtp = state.provider === "ftp";
    root.innerHTML = `
      <div class="modal-backdrop" id="conn-backdrop">
        <div class="modal-card" role="dialog" aria-modal="true" aria-label="${esc(t("conn.title"))}">
          <div class="modal-head">
            <div>
              <div class="modal-title">${esc(t("conn.title"))}</div>
              <div class="modal-sub">${esc(t("conn.subtitle"))}</div>
            </div>
            <button class="icon-btn" id="conn-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>

          <div class="modal-body">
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
                <input id="conn-ip" class="glass-input" type="text" placeholder="192.168.50.2"
                       value="${esc(state.console_addr)}" />
              </label>

              ${
                isFtp
                  ? `<label class="field-group">
                      <span class="field-label">${esc(t("conn.ftp_port"))}</span>
                      <input id="conn-ftp-port" class="glass-input tabular" type="number" min="1" max="65535"
                             value="${esc(state.ftp_port)}" />
                    </label>
                    <label class="field-group">
                      <span class="field-label">${esc(t("conn.ftp_user"))}</span>
                      <input id="conn-ftp-user" class="glass-input" type="text" placeholder="anonymous"
                             value="${esc(state.ftp_user)}" />
                    </label>
                    <label class="field-group">
                      <span class="field-label">${esc(t("conn.ftp_pass"))}</span>
                      <input id="conn-ftp-pass" class="glass-input" type="password"
                             placeholder="${esc(state.has_ftp_pass ? t("conn.ftp_pass_saved") : t("conn.ftp_pass_empty"))}"
                             value="${esc(state.ftp_pass)}" />
                    </label>`
                  : `<label class="field-group field-span-2">
                      <span class="field-label">${esc(t("conn.engine_url"))}</span>
                      <input id="conn-engine-url" class="glass-input" type="url" placeholder="http://127.0.0.1:19113"
                             value="${esc(state.engine_url)}" />
                    </label>`
              }
            </div>

            ${
              state.banner
                ? `<div class="form-banner ${state.banner.kind}">${esc(state.banner.text)}</div>`
                : ""
            }

            <div class="modal-actions modal-actions-split">
              <button type="button" class="btn-glass" id="conn-later">${esc(t("conn.cancel_btn"))}</button>
              <div style="display:flex;gap:10px;flex-wrap:wrap">
                <button type="button" class="btn-glass" id="conn-test" ${state.testing || state.saving ? "disabled" : ""}>
                  ${esc(state.testing ? t("conn.testing") : t("conn.test_btn"))}
                </button>
                <button type="button" class="btn-primary-ps" id="conn-save" ${state.saving || state.testing ? "disabled" : ""}>
                  ${esc(state.saving ? t("conn.saving") : t("conn.save_btn"))}
                </button>
              </div>
            </div>
          </div>
        </div>
      </div>
    `;

    root.querySelector("#conn-close")?.addEventListener("click", close);
    root.querySelector("#conn-later")?.addEventListener("click", close);
    root.querySelector("#conn-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "conn-backdrop") close();
    });

    root.querySelectorAll("[data-provider]").forEach((btn) => {
      btn.addEventListener("click", () => {
        syncInputsToState();
        state.provider = btn.dataset.provider;
        state.banner = null;
        render();
      });
    });

    root.querySelector("#conn-test")?.addEventListener("click", async () => {
      const payload = buildPayload({ testOnly: true });
      if (!payload) return;
      state.testing = true;
      state.banner = null;
      render();
      try {
        const res = await api.testConnection(payload);
        if (res.ok) {
          const names = (res.profiles || []).map((p) => p.username).filter(Boolean);
          const usersTxt = names.length ? t("conn.test_users", { names: names.join(", ") }) : "";
          state.banner = { kind: "ok", text: t("conn.test_ok", { ms: res.latency_ms, users: usersTxt }) };
        } else {
          state.banner = { kind: "error", text: t("conn.test_fail", { detail: res.detail || "unreachable" }) };
        }
      } catch (err) {
        state.banner = { kind: "error", text: t("conn.test_fail", { detail: err.message }) };
      } finally {
        state.testing = false;
        render();
      }
    });

    root.querySelector("#conn-save")?.addEventListener("click", async () => {
      const payload = buildPayload();
      if (!payload) return;
      state.saving = true;
      state.banner = null;
      render();
      try {
        await api.updateConnection(payload);
        showToast(t("conn.saved_sync"));
        close();
        onSaved?.();
      } catch (err) {
        state.saving = false;
        state.banner = { kind: "error", text: err.message };
        render();
      }
    });
  };

  render();
}
