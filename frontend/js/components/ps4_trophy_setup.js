/** PS4 trophy setup: collect the release trophy key and check the payload loader. */
import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { esc } from "../utils.js";

let activeClose = null;

const KEY_RE = /^(?:0x)?[0-9a-f]{32}$/i;

function statusLine(ok, text) {
  return `<li class="ps4-status ${ok ? "is-ok" : "is-missing"}">
    <span class="ps4-status-dot" aria-hidden="true"></span>
    <span class="ps4-status-text">${esc(text)}</span>
  </li>`;
}

function verifyMessage(res) {
  if (!res) return "";
  if (res.reason === "no_console_sets") return t("ps4setup.verify_no_sets");
  if (res.reason === "console_unreadable") return t("ps4setup.verify_unreadable", { detail: res.detail || "" });
  if (res.reason === "decrypt_failed") return t("ps4setup.verify_wrong_key", { checked: res.checked || 0 });
  if (res.reason === "cleared") return t("ps4setup.key_cleared");
  if (!res.ok) return t("ps4setup.verify_failed");
  const title = (res.titles || [])[0] || "";
  return t("ps4setup.verify_ok", {
    count: res.trophy_count || 0,
    checked: res.checked || 0,
    title: title ? ` · ${title}` : "",
  });
}

/**
 * Open the PS4 trophy setup dialog.
 * Resolves after close with `{ changed }` so the caller can refresh the trophy page.
 */
export async function openPs4TrophySetup({ onDone } = {}) {
  const root = document.getElementById("modal-root");
  if (!root) return { changed: false };
  activeClose?.(false);
  const ac = new AbortController();
  let closed = false;
  let changed = false;
  let busy = "";
  let data = null;
  let feedback = null;

  const $ = (selector) => root.querySelector(selector);
  const close = () => {
    if (closed) return;
    closed = true;
    activeClose = null;
    ac.abort();
    removeOverlay("ps4setup-modal");
    root.innerHTML = "";
    onDone?.({ changed });
  };
  activeClose = close;

  try {
    data = await api.getPs4TrophySetup({ signal: ac.signal });
  } catch (err) {
    if (!closed) close();
    return { changed: false };
  }
  if (closed) return { changed: false };

  root.innerHTML = `
    <div class="modal-backdrop" id="ps4setup-backdrop">
      <div class="modal-card ps4setup-card" role="dialog" aria-modal="true" aria-label="${esc(t("ps4setup.title"))}">
        <div class="modal-head">
          <div>
            <div class="modal-title">${esc(t("ps4setup.title"))}</div>
            <div class="modal-sub">${esc(t("ps4setup.subtitle"))}</div>
          </div>
          <button type="button" class="icon-btn" id="ps4setup-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
        </div>
        <form class="modal-body" id="ps4setup-form" novalidate>
          <ul class="ps4-status-list" id="ps4setup-status"></ul>

          <label class="field-group" for="ps4setup-key">
            <span class="field-label">${esc(t("ps4setup.key_label"))}</span>
            <input id="ps4setup-key" class="glass-input" type="password" autocomplete="off" spellcheck="false"
              placeholder="${esc(t("ps4setup.key_placeholder"))}" />
          </label>
          <p class="settings-note">${esc(t("ps4setup.key_hint"))}</p>

          <details class="settings-details" id="ps4setup-advanced">
            <summary>${esc(t("conn.advanced"))}</summary>
            <label class="field-group" for="ps4setup-port">
              <span class="field-label">${esc(t("ps4setup.port_label"))}</span>
              <input id="ps4setup-port" class="glass-input" type="number" inputmode="numeric" min="1" max="65535"
                value="${esc(String(data.loader?.port || 9021))}" />
            </label>
            <p class="settings-note">${esc(t("ps4setup.port_hint"))}</p>
          </details>

          <ol class="ps4-steps">
            <li>${esc(t("ps4setup.step_loader"))}</li>
            <li>${esc(t("ps4setup.step_key"))}</li>
            <li>${esc(t("ps4setup.step_verify"))}</li>
          </ol>

          <div id="ps4setup-banner" aria-live="polite"></div>
          <div class="modal-actions modal-actions-split">
            <button type="button" class="btn-glass btn-danger-ghost" id="ps4setup-clear">${esc(t("ps4setup.clear_btn"))}</button>
            <div class="conn-buttons">
              <button type="button" class="btn-glass" id="ps4setup-recheck">${esc(t("ps4setup.recheck_btn"))}</button>
              <button type="submit" class="btn-primary-ps" id="ps4setup-save">${esc(t("ps4setup.save_btn"))}</button>
            </div>
          </div>
        </form>
      </div>
    </div>`;

  const refresh = () => {
    if (closed) return;
    const loader = data.loader || {};
    const sourceText =
      data.key_source === "env"
        ? t("ps4setup.key_source_env")
        : data.key_source === "settings"
          ? t("ps4setup.key_source_settings")
          : t("ps4setup.key_source_builtin");
    const keyText = data.key_configured
      ? `${t("ps4setup.key_configured")} · ${sourceText}`
      : t("ps4setup.key_missing");
    $("#ps4setup-status").innerHTML = [
      statusLine(Boolean(data.key_configured), keyText),
      statusLine(
        Boolean(loader.reachable),
        loader.reachable
          ? t("ps4setup.loader_ok", { port: loader.port || 9021 })
          : t("ps4setup.loader_missing", { port: loader.port || 9021 })
      ),
    ].join("");
    const banner = [];
    if (feedback) banner.push(`<div class="form-banner ${feedback.kind}">${esc(feedback.text)}</div>`);
    $("#ps4setup-banner").innerHTML = banner.join("");
    $("#ps4setup-form").disabled = Boolean(busy);
    $("#ps4setup-save").textContent = t(busy === "save" ? "ps4setup.saving" : "ps4setup.save_btn");
    $("#ps4setup-recheck").textContent = t(busy === "check" ? "ps4setup.checking" : "ps4setup.recheck_btn");
    // Classes such as .btn-glass set their own display, so `hidden` alone is not enough.
    $("#ps4setup-clear").style.display = data.key_overridden ? "" : "none";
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

  pushOverlay({ id: "ps4setup-modal", container: $(".modal-card"), onClose: close });
  $("#ps4setup-close").onclick = close;
  $("#ps4setup-backdrop").onclick = (event) => {
    if (event.target.id === "ps4setup-backdrop") close();
  };
  $("#ps4setup-recheck").onclick = () => {
    void act("check", async () => {
      data = await api.getPs4TrophySetup({ signal: ac.signal });
      if (closed) return;
      feedback = data.key_configured
        ? { kind: data.loader?.reachable ? "ok" : "warn", text: t("ps4setup.recheck_done") }
        : { kind: "warn", text: t("ps4setup.key_missing") };
    });
  };
  $("#ps4setup-clear").onclick = () => {
    void act("save", async () => {
      data = await api.clearPs4TrophyKey({ signal: ac.signal });
      if (closed) return;
      changed = true;
      feedback = { kind: "ok", text: t("ps4setup.key_cleared") };
    });
  };
  $("#ps4setup-form").onsubmit = (event) => {
    event.preventDefault();
    const raw = $("#ps4setup-key").value.trim();
    if (raw && !KEY_RE.test(raw)) {
      feedback = { kind: "error", text: t("ps4setup.key_invalid") };
      refresh();
      $("#ps4setup-key").focus();
      return;
    }
    const port = Number($("#ps4setup-port").value);
    if (!Number.isInteger(port) || port < 1 || port > 65535) {
      feedback = { kind: "error", text: t("conn.port_invalid") };
      refresh();
      return;
    }
    void act("save", async () => {
      const payload = { loader_port: port, verify: true, ...(raw ? { key: raw } : {}) };
      const res = await api.savePs4TrophyKey(payload, { signal: ac.signal });
      if (closed) return;
      data = res;
      changed = true;
      $("#ps4setup-key").value = "";
      if (res.verify_error) {
        feedback = { kind: "warn", text: t("ps4setup.verify_skipped", { detail: res.verify_error }) };
      } else {
        const verified = res.verified || {};
        feedback = { kind: verified.ok ? "ok" : "error", text: verifyMessage(verified) };
      }
    });
  };
  refresh();
  $("#ps4setup-key").focus();
  return { changed: false };
}

/** Compact onboarding card for the trophy page. */
export function renderPs4SetupCard(status) {
  const ps4 = status || {};
  return `
    <div class="ps4-setup-card">
      <div class="ps4-setup-head">
        <span class="mini-pill">PS4</span>
        <strong>${esc(t("ps4setup.card_title"))}</strong>
      </div>
      <p class="ps4-setup-desc">${esc(t("ps4setup.card_desc"))}</p>
      <ol class="ps4-steps">
        <li>${esc(t("ps4setup.step_loader"))}</li>
        <li>${esc(t("ps4setup.step_key"))}</li>
        <li>${esc(t("ps4setup.step_verify"))}</li>
      </ol>
      <div class="ps4-setup-actions">
        <button type="button" class="btn-primary-ps btn-xs" id="ps4setup-open">${esc(t("ps4setup.open_btn"))}</button>
        <button type="button" class="btn-glass btn-xs" id="ps4setup-refresh">${esc(t("ps4setup.recheck_btn"))}</button>
      </div>
    </div>`;
}
