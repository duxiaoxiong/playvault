/** PS5 connection settings and pairing. */
import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { openPs4TrophySetup } from "./ps4_trophy_setup.js";
import { esc, showToast } from "../utils.js";

let activeClose = null;

function pairFeedback(res) {
  const reason = res?.reason || res?.state;
  const messages = {
    disabled: "disabled", reachable: "reachable", paired: "paired",
    awaiting_code: "awaiting_code", not_paired: "not_paired",
    pairing_required: "pairing_required", pairing_closed: "pairing_closed",
    console_did_not_request_code: "no_code", pairing_code_rejected: "code_rejected",
    pairing_expired: "expired", identity_mismatch: "identity_mismatch",
    wrong_peer: "identity_mismatch", identity_missing: "identity_mismatch",
    protocol_incompatible: "protocol_incompatible", version_mismatch: "protocol_incompatible",
    unsupported_method: "protocol_incompatible", probe_missing: "probe_missing",
    invalid_code: "invalid_code", invalid_console_key: "invalid_key",
    connection_refused: "refused", timeout: "timeout",
  };
  if (reason === "invalid_address") return t("conn.ip_invalid");
  const key = messages[reason] || messages[res?.state] || "unreachable";
  return t(`conn.helper_state_${key}`, { sec: res?.expires_in_sec || 55 });
}

export async function openConnectionModal({ initial = null, onSaved, onCancel } = {}) {
  const root = document.getElementById("modal-root");
  if (!root) return;
  activeClose?.(false);
  const ac = new AbortController();
  let closed = false;
  let busy = "";
  let pairSession = null;
  let paired = false;
  let confirmForget = false;
  let feedback = null;
  const $ = (selector) => root.querySelector(selector);
  const cancelPair = () => {
    if (!pairSession) return;
    const session = pairSession;
    pairSession = null;
    api.cancelHelperPair(session).catch(() => {});
  };
  const close = (notify = true) => {
    if (closed) return;
    closed = true;
    activeClose = null;
    cancelPair();
    ac.abort();
    removeOverlay("conn-modal");
    root.innerHTML = "";
    if (notify) onCancel?.();
  };
  activeClose = close;

  let cfg;
  try {
    cfg = initial ?? await api.getConnection({ signal: ac.signal });
  } catch (err) {
    if (!closed) {
      showToast(t("conn.load_failed"));
      close();
    }
    return;
  }
  if (closed) return;
  paired = Boolean(cfg.helper_identity?.paired);

  const field = (id, key, props) => `
    <label class="field-group" for="${id}">
      <span class="field-label">${esc(t(key))}</span>
      <input id="${id}" class="glass-input" ${props} />
    </label>`;

  root.innerHTML = `
    <div class="modal-backdrop" id="conn-backdrop">
      <div class="modal-card connection-settings" role="dialog" aria-modal="true" aria-label="${esc(t("conn.title"))}">
        <div class="modal-head">
          <div class="modal-title">${esc(t("conn.title"))}</div>
          <button type="button" class="icon-btn" id="conn-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
        </div>
        <form class="modal-body" id="conn-form" novalidate>
          <fieldset id="conn-fields" class="conn-fields">
            <div class="form-grid">
              ${field("conn-ip", "conn.ip", `type="text" autocapitalize="off" spellcheck="false" placeholder="192.168.1.50" value="${esc(cfg.console_addr || "")}"`)}
              <label class="field-group" for="conn-provider">
                <span class="field-label">${esc(t("conn.sync_provider"))}</span>
                <select class="glass-input" id="conn-provider">
                  <option value="ava1" ${cfg.provider === "ava1" ? "selected" : ""}>${esc(t("conn.mode_ava1"))}</option>
                  <option value="ftp" ${cfg.provider === "ava1" ? "" : "selected"}>${esc(t("conn.mode_ftp"))}</option>
                </select>
              </label>
            </div>
            <section id="conn-helper-fields" class="conn-section" hidden>
              <p class="settings-note" id="conn-helper-instructions">${esc(t("conn.mode_ava1_desc"))}</p>
              <div class="conn-pair-row">
                <span id="conn-pair-state"></span>
                <button type="button" class="btn-glass btn-xs" id="conn-helper-pair">${esc(t("conn.helper_pair_btn"))}</button>
              </div>
              <div class="conn-pair-code" id="conn-pairing" hidden>
                ${field("conn-pair-code", "conn.helper_code_label", 'type="password" inputmode="numeric" autocomplete="one-time-code" maxlength="6"')}
                <div class="conn-buttons">
                  <button type="button" class="btn-primary-ps btn-xs" id="conn-pair-confirm">${esc(t("conn.helper_confirm_btn"))}</button>
                  <button type="button" class="btn-glass btn-xs" id="conn-pair-cancel">${esc(t("conn.helper_cancel_pair_btn"))}</button>
                </div>
              </div>
              <details class="settings-details" id="conn-helper-advanced">
                <summary>${esc(t("conn.advanced"))}</summary>
                ${field("conn-ava1-port", "conn.helper_port", `type="number" inputmode="numeric" min="1" max="65535" value="${esc(cfg.ava1_port || 9120)}"`)}
                ${field("conn-trusted-key", "conn.helper_trusted_key_label", 'type="text" autocomplete="off" spellcheck="false" maxlength="64"')}
                <p class="settings-note">${esc(t("conn.helper_trusted_key_hint"))}</p>
                <div class="conn-buttons">
                  <button type="button" class="btn-glass btn-xs" id="conn-helper-pair-key">${esc(t("conn.helper_trusted_key_toggle"))}</button>
                  <button type="button" class="btn-glass btn-xs" id="conn-helper-forget">${esc(t("conn.helper_forget_btn"))}</button>
                </div>
                <div class="form-banner warn-box" id="conn-forget-confirm" hidden>
                  ${esc(t("conn.helper_forget_confirm"))}
                  <div class="conn-buttons">
                    <button type="button" class="btn-danger-ghost btn-xs" id="conn-helper-forget-yes">${esc(t("common.confirm"))}</button>
                    <button type="button" class="btn-glass btn-xs" id="conn-helper-forget-no">${esc(t("common.cancel"))}</button>
                  </div>
                </div>
              </details>
            </section>
            <section class="conn-section">
              <div class="conn-pair-row">
                <span>${esc(t("ps4setup.settings_entry"))}</span>
                <button type="button" class="btn-glass btn-xs" id="conn-ps4-trophy">${esc(t("ps4setup.title"))}</button>
              </div>
              <p class="settings-note">${esc(t("ps4setup.settings_note"))}</p>
            </section>
            <section id="conn-ftp-fields" class="conn-section" hidden>
              ${field("conn-ftp-port", "conn.ftp_port", `type="number" inputmode="numeric" min="1" max="65535" value="${esc(cfg.ftp_port || 2121)}"`)}
              <p class="settings-note">${esc(t("conn.mode_ftp_desc"))}</p>
              <details class="settings-details" id="conn-ftp-advanced">
                <summary>${esc(t("conn.advanced"))}</summary>
                <div class="form-grid">
                  ${field("conn-ftp-user", "conn.ftp_user", `type="text" placeholder="anonymous" value="${esc(cfg.ftp_user || "")}"`)}
                  ${field("conn-ftp-pass", "conn.ftp_pass", `type="password" autocomplete="new-password" placeholder="${esc(t(cfg.has_ftp_pass ? "conn.ftp_pass_saved" : "conn.ftp_pass_empty"))}"`)}
                </div>
                ${cfg.has_ftp_pass ? `<label class="checkbox-inline"><input type="checkbox" id="conn-clear-pass" /><span>${esc(t("conn.ftp_pass_clear"))}</span></label>` : ""}
                ${field("conn-save-root", "conn.ftp_save_root", `type="text" value="${esc(cfg.ftp_save_root || "")}"`)}
                <p class="settings-note">${esc(t("conn.ftp_save_hint"))}</p>
                ${field("conn-ftp-helper-port", "conn.ftp_helper_port", `type="number" inputmode="numeric" min="0" max="65535" value="${esc(cfg.ava1_port || 0)}"`)}
              </details>
            </section>
          </fieldset>
          <div id="conn-banner-slot" aria-live="polite"></div>
          <div class="modal-actions modal-actions-split">
            <button type="button" class="btn-glass" id="conn-later">${esc(t("common.cancel"))}</button>
            <div class="conn-buttons">
              <button type="button" class="btn-glass" id="conn-test">${esc(t("conn.test_btn"))}</button>
              <button type="submit" class="btn-primary-ps" id="conn-save">${esc(t("conn.save_btn"))}</button>
            </div>
          </div>
        </form>
      </div>
    </div>`;

  const provider = () => $("#conn-provider").value;
  const refresh = () => {
    if (closed) return;
    const helper = provider() === "ava1";
    $("#conn-helper-fields").hidden = !helper;
    $("#conn-ftp-fields").hidden = helper;
    $("#conn-pairing").hidden = !pairSession;
    $("#conn-helper-instructions").hidden = paired || Boolean(pairSession);
    $("#conn-pair-state").textContent = t(paired ? "conn.pair_saved" : "conn.pair_first");
    $("#conn-helper-pair").hidden = paired || Boolean(pairSession);
    $("#conn-helper-pair").textContent = t(busy === "pair" ? "conn.helper_pairing" : "conn.helper_pair_btn");
    $("#conn-helper-forget").hidden = !paired || confirmForget;
    $("#conn-helper-pair-key").disabled = Boolean(pairSession);
    $("#conn-forget-confirm").hidden = !confirmForget;
    $("#conn-fields").disabled = Boolean(busy);
    $("#conn-test").disabled = Boolean(busy || pairSession);
    $("#conn-save").disabled = Boolean(busy || pairSession);
    $("#conn-test").textContent = t(busy === "test" ? "conn.testing" : "conn.test_btn");
    $("#conn-save").textContent = t(busy === "save" ? "conn.saving" : "conn.save_btn");
    $("#conn-banner-slot").innerHTML = feedback ? `<div class="form-banner ${feedback.kind}">${esc(feedback.text)}</div>` : "";
  };

  const fail = (key, input) => {
    feedback = { kind: "error", text: t(key) };
    if (input.closest("#conn-helper-advanced, #conn-ftp-advanced")) input.closest("details").open = true;
    refresh();
    input.focus();
    return null;
  };

  const readPort = (selector, min = 1) => {
    const el = $(selector);
    const port = Number(el.value);
    if (!el.value.trim() || !Number.isInteger(port) || port < min || port > 65535) return fail("conn.port_invalid", el);
    return port;
  };

  const readConnection = () => {
    const console_addr = $("#conn-ip").value.trim();
    if (!console_addr) return fail("conn.ip_required", $("#conn-ip"));
    const mode = provider();
    const portSelector = mode === "ava1" ? "#conn-ava1-port" : "#conn-ftp-helper-port";
    const ava1_port = readPort(portSelector, mode === "ava1" ? 1 : 0);
    if (ava1_port === null) return null;
    return { console_addr, provider: mode, ava1_port };
  };

  const payloadForSave = () => {
    const conn = readConnection();
    if (!conn) return null;
    const ftp_port = conn.provider === "ftp" ? readPort("#conn-ftp-port") : (cfg.ftp_port || 2121);
    if (ftp_port === null) return null;
    const ftp = conn.provider === "ftp";
    const clear = ftp && Boolean($("#conn-clear-pass")?.checked);
    return {
      ...conn, ftp_port,
      ftp_user: (ftp ? $("#conn-ftp-user").value.trim() : cfg.ftp_user) || "anonymous",
      ftp_pass: ftp ? (clear ? "" : $("#conn-ftp-pass").value || (cfg.has_ftp_pass ? null : "")) : null,
      clear_ftp_pass: clear,
      ...(ftp ? { ftp_save_root: $("#conn-save-root").value.trim() } : {}),
    };
  };

  const act = async (kind, action) => {
    if (busy || closed) return;
    busy = kind;
    feedback = null;
    refresh();
    try {
      await action();
    } catch (err) {
      if (!closed && err?.name !== "AbortError") feedback = { kind: "error", text: err.message };
    } finally {
      busy = "";
      refresh();
    }
  };

  const acceptPair = (res) => {
    if (closed) {
      if (res.session_id) api.cancelHelperPair(res.session_id).catch(() => {});
      return;
    }
    pairSession = res.state === "awaiting_code" ? res.session_id : null;
    if (res.state === "paired") paired = true;
    feedback = { kind: res.state === "paired" ? "ok" : "warn", text: pairFeedback(res) };
  };

  const startPair = (withKey = false) => {
    const conn = readConnection();
    if (!conn) return;
    const key = withKey ? $("#conn-trusted-key").value.trim() : "";
    if (withKey && !/^[0-9a-f]{64}$/i.test(key)) return fail("conn.helper_state_invalid_key", $("#conn-trusted-key"));
    void act("pair", async () => {
      // Let a late start return its ID so a dialog already closed can cancel it.
      acceptPair(await api.startHelperPair({ ...conn, ...(key ? { console_key: key } : {}) }));
    }).then(() => {
      if (!closed && pairSession) $("#conn-pair-code").focus();
    });
  };

  const check = () => {
    if (pairSession) return;
    const payload = payloadForSave();
    if (!payload) return;
    void act("test", async () => {
      const res = await api.testConnection(payload, { signal: ac.signal });
      if (closed) return;
      if (res.ok) {
        if (payload.provider === "ava1") paired = true;
        const names = (res.profiles || []).map((p) => p.username).filter(Boolean);
        feedback = { kind: "ok", text: names.length ? t("conn.test_connected_users", { names: names.join(", ") }) : t("conn.test_connected") };
      } else {
        const detail = res.detail || "";
        if (payload.provider === "ava1" && /^(not_paired|pairing_required|pairing_closed)$/.test(detail)) paired = false;
        feedback = {
          kind: "error",
          text: payload.provider === "ava1" ? pairFeedback({ reason: detail })
            : /(?:530|incorrect login|authentication)/i.test(detail) ? t("conn.ftp_login_failed")
              : res.checks?.tcp_auth ? t("conn.ftp_access_failed") : t("conn.ftp_unreachable"),
        };
      }
    });
  };

  pushOverlay({ id: "conn-modal", container: $(".modal-card"), onClose: () => close() });
  $("#conn-close").onclick = () => close();
  $("#conn-later").onclick = () => close();
  $("#conn-backdrop").onclick = (e) => { if (e.target.id === "conn-backdrop") close(); };
  $("#conn-provider").onchange = () => {
    cancelPair();
    confirmForget = false;
    feedback = null;
    refresh();
  };
  $("#conn-ip").addEventListener("input", () => { cancelPair(); feedback = null; refresh(); });
  $("#conn-ava1-port").addEventListener("input", () => { cancelPair(); feedback = null; refresh(); });
  $("#conn-ftp-port").addEventListener("input", () => { feedback = null; refresh(); });
  $("#conn-clear-pass")?.addEventListener("change", (event) => {
    $("#conn-ftp-pass").disabled = event.currentTarget.checked;
  });
  $("#conn-helper-pair").onclick = () => startPair();
  $("#conn-helper-pair-key").onclick = () => startPair(true);
  $("#conn-pair-cancel").onclick = () => { cancelPair(); feedback = null; refresh(); };
  $("#conn-pair-confirm").onclick = () => {
    const codeInput = $("#conn-pair-code");
    const code = codeInput.value.trim();
    if (!/^[0-9]{6}$/.test(code)) return fail("conn.helper_state_invalid_code", codeInput);
    if (!pairSession) return;
    codeInput.value = "";
    void act("pair", async () => {
      const session_id = pairSession;
      const res = await api.confirmHelperPair({ session_id, code }, { signal: ac.signal });
      acceptPair(res);
    });
  };
  $("#conn-pair-code").addEventListener("keydown", (e) => {
    if (e.key === "Enter") {
      e.preventDefault();
      $("#conn-pair-confirm").click();
    }
  });
  $("#conn-helper-forget").onclick = () => { confirmForget = true; refresh(); };
  $("#conn-helper-forget-no").onclick = () => { confirmForget = false; refresh(); };
  $("#conn-helper-forget-yes").onclick = () => {
    void act("forget", async () => {
      await api.forgetHelperPeer({ signal: ac.signal });
      if (closed) return;
      cancelPair();
      paired = false;
      confirmForget = false;
      feedback = { kind: "warn", text: t("conn.helper_forgot") };
    });
  };
  $("#conn-ps4-trophy").onclick = () => {
    void openPs4TrophySetup({});
  };
  $("#conn-test").onclick = check;
  $("#conn-form").onsubmit = (e) => {
    e.preventDefault();
    if (pairSession) return;
    const payload = payloadForSave();
    if (!payload) return;
    void act("save", async () => {
      await api.updateConnection(payload, { signal: ac.signal });
      if (closed) return;
      showToast(t("conn.saved_sync"));
      close(false);
      onSaved?.();
    });
  };
  refresh();
}
