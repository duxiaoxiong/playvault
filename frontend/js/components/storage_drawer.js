/** Slide-over Storage Profile, Video Cache Limit, PS5 Cleanup & Connection drawer. */

import { api } from "../api.js";
import { openConnectionModal } from "./connection_modal.js";
import { openPs4TrophySetup } from "./ps4_trophy_setup.js";
import { uiIcons } from "../icons.js";
import { getUiLangPref, setUiLang, t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { THEMES, applyTheme, getTheme } from "../theme.js";
import { esc, formatBytes, formatDateTime, showToast } from "../utils.js";

const CACHE_PRESETS_MB = [
  { mb: 2048, label: "2 GB" },
  { mb: 5120, label: "5 GB" },
  { mb: 10240, label: "10 GB" },
  { mb: 20480, label: "20 GB" },
  { mb: 51200, label: "50 GB" },
  { mb: 0, labelKey: "drawer.cache_unlimited" },
];

const SYNC_PRESETS_SEC = [
  { sec: 900, labelKey: "drawer.sync_15m" },
  { sec: 1800, labelKey: "drawer.sync_30m" },
  { sec: 3600, labelKey: "drawer.sync_1h" },
  { sec: 0, labelKey: "drawer.sync_manual" },
];

const PROFILE_OPTIONS = [
  { key: "lite", titleKey: "drawer.profile_lite", descKey: "drawer.profile_lite_desc" },
  { key: "balanced", titleKey: "drawer.profile_balanced", descKey: "drawer.profile_balanced_desc" },
  { key: "archive", titleKey: "drawer.profile_archive", descKey: "drawer.profile_archive_desc" },
];

let activeDrawerClose = null;

export async function openStorageDrawer({ onChanged } = {}) {
  const root = document.getElementById("drawer-root");
  if (!root) return;
  if (activeDrawerClose) activeDrawerClose();

  const ac = new AbortController();
  let closed = false;
  let cleanupKind = "all";
  let previewData = null;
  let previewReqToken = 0;
  let previewBusy = false;
  let cleanupBusy = false;
  let settingBusy = false;
  let showStorageAdvanced = false;
  let showSyncHistory = false;
  let pendingEvictConfirm = null; // { payload, toastName?, toastType, wouldEvict, wouldFreeBytes }
  let data = null;
  let connInfo = null;
  let syncPollTimer = null;

  const stopSyncPoll = () => {
    if (syncPollTimer) {
      clearTimeout(syncPollTimer);
      syncPollTimer = null;
    }
  };

  const close = () => {
    if (closed) return;
    closed = true;
    activeDrawerClose = null;
    stopSyncPoll();
    ac.abort();
    removeOverlay("storage-drawer");
    root.innerHTML = "";
  };
  activeDrawerClose = close;

  const scheduleSyncPoll = () => {
    stopSyncPoll();
    if (closed || !data?.syncing) return;
    syncPollTimer = setTimeout(async () => {
      if (closed) return;
      try {
        await load();
        if (!closed && !data?.syncing) onChanged?.();
      } catch {
        // ignore transient refresh fail
      }
    }, 1500);
  };

  const load = async () => {
    const [st, conn] = await Promise.all([api.getStorage({ signal: ac.signal }), api.getConnection({ signal: ac.signal })]);
    if (closed) return;
    data = st;
    connInfo = conn;
    render();
    scheduleSyncPoll();
  };

  const renderPanelContent = (panelEl) => {
    const nas = data.nas;
    const caps = data.capabilities || { provider: "ftp", delete: true };
    const canDeletePs5 = Boolean(data.online && caps.delete);
    const usesHelper = (connInfo?.provider || caps.provider) === "ava1";
    const total = Math.max(1, nas.total_bytes);
    const ssPct = Math.round((nas.screenshots_bytes / total) * 100);
    const vidPct = Math.round((nas.videos_bytes / total) * 100);
    const assetPct = nas.total_bytes > 0 ? Math.max(0, 100 - ssPct - vidPct) : 0;
    const activeProfile = data.settings.storage_profile || "balanced";
    const profile = PROFILE_OPTIONS.find((p) => p.key === activeProfile) || PROFILE_OPTIONS[1];
    const limitMb = Number(data.settings.video_cache_limit_mb);
    const syncSec = Number(data.settings.sync_interval_sec);
    const langPref = getUiLangPref();
    const activeTheme = document.documentElement.dataset.theme || data.settings.ui_theme || getTheme();

    const subText = !data.configured
      ? t("drawer.sub_unconfigured")
      : data.online
        ? t("drawer.sub_online")
        : t("drawer.sub_offline");

    const endpointDesc = connInfo?.configured
      ? `${t(usesHelper ? "conn.mode_ava1" : "conn.mode_ftp")} · ${connInfo.console_addr}`
      : "";

    const vidExtraParts = [];
    if (nas.evicted_videos) vidExtraParts.push(t("drawer.videos_evicted", { count: nas.evicted_videos }));
    if (nas.protected_videos) vidExtraParts.push(t("drawer.videos_protected", { count: nas.protected_videos }));

    const exclLite = Number(data.ps5_reclaimable?.excluded_lite || 0);

    panelEl.innerHTML = `
      <div class="drawer-head">
        <div>
          <div style="font-size:18px;font-weight:800">${esc(t("drawer.title"))}</div>
          <div style="font-size:12px;color:var(--text-dim);margin-top:2px">${esc(subText)}</div>
        </div>
        <button type="button" class="icon-btn" id="drawer-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
      </div>

      <div class="drawer-card">
        <div class="settings-row">
          <div style="min-width:0">
            <strong style="font-size:14px">${esc(t("drawer.conn_title"))}</strong>
            ${endpointDesc ? `<div class="settings-note">${esc(endpointDesc)}</div>` : ""}
          </div>
          <button type="button" class="btn-glass" id="drawer-open-conn" style="padding:7px 13px;font-size:12px">
            ${esc(t("drawer.conn_edit"))}
          </button>
        </div>
      </div>

      <div class="drawer-card">
        <div class="settings-row">
          <div style="min-width:0">
            <strong style="font-size:14px">${esc(t("ps4setup.settings_entry"))}</strong>
            <div class="settings-note" id="drawer-ps4-note">${esc(t("ps4setup.settings_note"))}</div>
          </div>
          <button type="button" class="btn-glass" id="drawer-open-ps4" style="padding:7px 13px;font-size:12px">
            ${esc(t("ps4setup.open_btn"))}
          </button>
        </div>
      </div>

      <div class="drawer-card">
        <div class="settings-row">
          <label for="drawer-sync-interval"><strong>${esc(t("drawer.sync_title"))}</strong></label>
          <select class="glass-input settings-select" id="drawer-sync-interval">
            ${SYNC_PRESETS_SEC.some((p) => p.sec === syncSec) ? "" : `<option value="${syncSec}" selected>${esc(t("drawer.sync_custom", { min: Math.round(syncSec / 60) }))}</option>`}
            ${SYNC_PRESETS_SEC.map((p) => `<option value="${p.sec}" ${p.sec === syncSec ? "selected" : ""}>${esc(t(p.labelKey))}</option>`).join("")}
          </select>
        </div>
        ${data.configured ? `<p class="settings-note">${esc(t(usesHelper ? "drawer.sync_desc_helper" : "drawer.sync_desc_ftp"))}</p>` : ""}
        <div class="settings-row">
          <button type="button" class="btn-glass btn-xs" id="drawer-sync-now" ${data.syncing || !data.configured ? "disabled" : ""}>
            ${esc(data.syncing ? t("drawer.syncing") : t("drawer.sync_now"))}
          </button>
        </div>
      </div>

      <div class="drawer-card">
        <div style="display:flex;align-items:center;justify-content:space-between">
          <strong style="font-size:14px">${esc(t("drawer.archive_title"))}</strong>
          <span class="tabular" style="font-size:13px;color:var(--ps-glow)">${formatBytes(nas.total_bytes)}</span>
        </div>
        <div class="storage-bar">
          <div class="storage-seg-ss" style="width:${ssPct}%"></div>
          <div class="storage-seg-vid" style="width:${vidPct}%"></div>
          <div class="storage-seg-assets" style="width:${assetPct}%"></div>
        </div>
        <div class="kv-list tabular">
          <div class="kv-row"><span>${esc(t("drawer.screenshots_row", { count: nas.archived_screenshots }))}</span><strong>${formatBytes(nas.screenshots_bytes)}</strong></div>
          <div class="kv-row"><span>${esc(t("drawer.videos_row", { count: nas.archived_videos, extra: vidExtraParts.join("") }))}</span><strong>${formatBytes(nas.videos_bytes)}</strong></div>
          <div class="kv-row"><span>${esc(t("drawer.assets_row"))}</span><strong>${formatBytes(nas.assets_bytes + nas.thumbs_bytes + nas.db_bytes)}</strong></div>
        </div>
      </div>

      <div class="drawer-card">
        <div class="settings-row">
          <label for="drawer-storage-profile"><strong>${esc(t("drawer.profile_title"))}</strong></label>
          <select class="glass-input settings-select" id="drawer-storage-profile" ${settingBusy || pendingEvictConfirm ? "disabled" : ""}>
            ${PROFILE_OPTIONS.map((p) => `<option value="${p.key}" ${p.key === profile.key ? "selected" : ""}>${esc(t(`drawer.profile_option_${p.key}`))}</option>`).join("")}
          </select>
        </div>
        <p class="settings-note">${esc(t(profile.descKey, { limit: limitMb > 0 ? formatBytes(limitMb * 1024 ** 2) : t("drawer.cache_unlimited") }))}</p>
        <details class="settings-details" id="drawer-storage-advanced" ${showStorageAdvanced ? "open" : ""}>
          <summary>${esc(t("conn.advanced"))}</summary>
          <div class="settings-row">
            <label for="drawer-video-limit">${esc(t("drawer.cache_title"))}</label>
            <select class="glass-input settings-select" id="drawer-video-limit" ${settingBusy || pendingEvictConfirm ? "disabled" : ""}>
              ${CACHE_PRESETS_MB.some((p) => p.mb === limitMb) ? "" : `<option value="${limitMb}" selected>${esc(formatBytes(limitMb * 1024 ** 2))}</option>`}
              ${CACHE_PRESETS_MB.map((p) => `<option value="${p.mb}" ${p.mb === limitMb ? "selected" : ""}>${esc(p.labelKey ? t(p.labelKey) : p.label)}</option>`).join("")}
            </select>
          </div>
          <p class="settings-note">${esc(t("drawer.cache_desc"))}</p>
        </details>
        ${
          pendingEvictConfirm
            ? `<div class="form-banner warn-box">
                <div>${esc(t("drawer.evict_warn", { count: pendingEvictConfirm.wouldEvict, bytes: formatBytes(pendingEvictConfirm.wouldFreeBytes) }))}</div>
                <div style="display:flex;gap:8px;margin-top:8px">
                  <button type="button" class="btn-danger-ghost btn-xs" id="btn-evict-confirm" ${settingBusy ? "disabled" : ""}>${esc(t("drawer.evict_confirm_btn"))}</button>
                  <button type="button" class="btn-glass btn-xs" id="btn-evict-cancel" ${settingBusy ? "disabled" : ""}>${esc(t("common.cancel"))}</button>
                </div>
              </div>`
            : ""
        }
      </div>

      <div class="drawer-card">
        <div class="settings-row">
          <strong style="font-size:14px">${esc(t("drawer.cleanup_title"))}</strong>
          <span class="tabular" style="font-size:12px;color:var(--text-dim)">${esc(t("drawer.cleanup_reclaimable", { bytes: formatBytes(data.ps5_reclaimable.bytes) }))}</span>
        </div>
        <p class="settings-note">${esc(t("drawer.cleanup_desc"))}</p>
        <div class="settings-row">
          <select class="glass-input settings-select" id="drawer-cleanup-kind" aria-label="${esc(t("drawer.cleanup_type"))}" ${cleanupBusy ? "disabled" : ""}>
            ${[
            { k: "all", label: t("drawer.cleanup_all") },
            { k: "video", label: t("drawer.cleanup_video") },
            { k: "screenshot", label: t("drawer.cleanup_screenshot") },
          ]
            .map((x) => `<option value="${x.k}" ${cleanupKind === x.k ? "selected" : ""}>${esc(x.label)}</option>`)
            .join("")}
          </select>
          <button type="button" class="btn-glass btn-xs" id="btn-cleanup-preview" ${previewBusy || cleanupBusy || data.ps5_reclaimable.count === 0 ? "disabled" : ""}>
            ${esc(t(cleanupBusy ? "drawer.cleanup_running" : previewBusy ? "drawer.cleanup_previewing" : "drawer.cleanup_preview"))}
          </button>
        </div>
        ${exclLite > 0 && previewData ? `<p class="settings-note">${esc(t("drawer.cleanup_lite_note", { count: exclLite }))}</p>` : ""}
        ${
          previewData
            ? `<div class="cleanup-preview-box">
                <div>${esc(previewData.count ? t("drawer.cleanup_summary", { bytes: formatBytes(previewData.bytes), ss: previewData.screenshots, vid: previewData.videos }) : t("drawer.cleanup_empty"))}</div>
                ${previewData.sample_names?.length ? `<details><summary>${esc(t("drawer.cleanup_sample"))}</summary><div class="settings-note">${esc(previewData.sample_names.join(" · "))}</div></details>` : ""}
                ${!canDeletePs5 && previewData.count ? `<p class="settings-note">${esc(t(data.online ? "drawer.cleanup_unavailable" : "drawer.cleanup_offline"))}</p>` : ""}
                <div class="conn-buttons">
                  ${previewData.count ? `<button type="button" class="btn-danger-ghost btn-xs" id="btn-cleanup-confirm" ${canDeletePs5 ? "" : "disabled"}>${esc(t("drawer.cleanup_confirm"))}</button>` : ""}
                  <button type="button" class="btn-glass btn-xs" id="btn-cleanup-cancel" ${cleanupBusy ? "disabled" : ""}>${esc(t("common.cancel"))}</button>
                </div>
              </div>`
            : ""
        }
      </div>

      <div class="drawer-card">
        <div style="font-size:14px;font-weight:700">${esc(t("drawer.theme_title"))}</div>
        <div class="theme-swatch-grid">
          ${THEMES.map(
            (th) => `
            <button type="button" class="theme-swatch-btn ${activeTheme === th.id ? "active" : ""}" data-ui-theme="${th.id}">
              <span class="theme-swatch-dot" style="background:linear-gradient(135deg, ${th.swatch[0]}, ${th.swatch[1]})"></span>
              <span>${esc(t(th.nameKey))}</span>
            </button>`
          ).join("")}
        </div>
      </div>

      <div class="drawer-card">
        <div style="font-size:14px;font-weight:700">${esc(t("drawer.lang_title"))}</div>
        <div class="filter-pills">
          ${[
            { v: "auto", label: t("drawer.lang_auto") },
            { v: "zh", label: t("drawer.lang_zh") },
            { v: "en", label: t("drawer.lang_en") },
          ]
            .map((x) => `<button type="button" class="filter-pill ${langPref === x.v ? "active" : ""}" data-ui-lang="${x.v}">${esc(x.label)}</button>`)
            .join("")}
        </div>
      </div>

      <details class="drawer-card settings-details" id="drawer-sync-history" ${showSyncHistory ? "open" : ""}>
        <summary>${esc(t("drawer.logs_title"))}</summary>
        <div>
          ${
            data.sync_runs.length
              ? data.sync_runs
                  .slice(0, 10)
                  .map((r) => {
                    const s = r.summary || {};
                    const warns = Array.isArray(s.warnings) ? s.warnings : [];
                    const desc =
                      r.status === "ok"
                        ? t("drawer.log_ok", {
                            games: s.games_synced || 0,
                            trophies: s.trophies_synced || 0,
                            ss: s.screenshots_archived || 0,
                            vid: s.videos_archived || 0,
                          })
                        : r.error || r.status;
                    const warnDetail = warns.length
                      ? `<details class="sync-warn-details"><summary>${esc(t("drawer.log_warnings", { count: warns.length }))}</summary><div class="sync-warn-list">${warns.map((w) => `<div>${esc(w)}</div>`).join("")}</div></details>`
                      : "";
                    const known = ["manual", "startup", "online", "game_exit", "auto", "profile_switch"].includes(r.trigger);
                    return `<div class="sync-log-block"><div class="sync-log-row tabular"><span>${formatDateTime(r.started_at)}${known ? ` · ${esc(t(`drawer.trigger_${r.trigger}`))}` : ""}</span><span>${esc(desc)}</span></div>${warnDetail}</div>`;
                  })
                  .join("")
              : `<div style="font-size:12px;color:var(--text-dim)">${esc(t("drawer.logs_empty"))}</div>`
          }
        </div>
      </details>
    `;
  };

  const applySettingWithEvictCheck = async (payload, meta) => {
    if (settingBusy || pendingEvictConfirm) return;
    settingBusy = true;
    render();
    try {
      const impact = await api.previewSettingsImpact({
        videoCacheLimitMb: payload.video_cache_limit_mb ?? null,
        storageProfile: payload.storage_profile ?? null,
      });
      if (closed) return;
      if (impact.would_evict > 0) {
        pendingEvictConfirm = {
          payload,
          meta,
          wouldEvict: impact.would_evict,
          wouldFreeBytes: impact.would_free_bytes,
        };
        return;
      }
    } catch (err) {
      if (!closed) showToast(err.message);
      return;
    } finally {
      settingBusy = false;
      if (!closed) render();
    }
    await executeSettingsUpdate(payload, meta);
  };

  const executeSettingsUpdate = async (payload, meta) => {
    if (settingBusy || closed) return;
    settingBusy = true;
    render();
    try {
      const res = await api.updateSettings(payload);
      if (closed) return;
      pendingEvictConfirm = null;
      if (meta.kind === "profile") {
        showToast(t("toast.profile_updated", { name: t(`drawer.profile_${meta.key}`) }));
      } else if (meta.kind === "cache") {
        const ev = res.eviction?.evicted || 0;
        showToast(ev > 0 ? t("toast.cache_evicted", { count: ev }) : t("toast.cache_updated"));
      }
      await load();
      onChanged?.();
    } catch (err) {
      if (!closed) showToast(err.message);
    } finally {
      settingBusy = false;
      if (!closed) render();
    }
  };

  const render = () => {
    if (!data || closed) return;
    let panel = root.querySelector("aside.drawer-panel");
    const savedScroll = panel ? panel.scrollTop : 0;

    if (!panel) {
      root.innerHTML = `<div class="drawer-backdrop" id="drawer-backdrop"><aside class="drawer-panel" role="dialog" aria-modal="true" aria-label="${esc(t("drawer.title"))}"></aside></div>`;
      panel = root.querySelector("aside.drawer-panel");
      root.querySelector("#drawer-backdrop")?.addEventListener("click", (e) => {
        if (e.target.id === "drawer-backdrop") close();
      });
      pushOverlay({ id: "storage-drawer", container: panel, onClose: close });
    }

    renderPanelContent(panel);
    panel.scrollTop = savedScroll;

    panel.querySelector("#drawer-close")?.addEventListener("click", close);

    panel.querySelector("#drawer-open-conn")?.addEventListener("click", () => {
      const snapshot = connInfo;
      close();
      openConnectionModal({
        initial: snapshot,
        onSaved: () => {
          onChanged?.();
          openStorageDrawer({ onChanged });
        },
        onCancel: () => openStorageDrawer({ onChanged }),
      });
    });

    panel.querySelector("#drawer-open-ps4")?.addEventListener("click", () => {
      close();
      void openPs4TrophySetup({
        onDone: ({ changed }) => {
          if (changed) onChanged?.();
          openStorageDrawer({ onChanged });
        },
      });
    });

    // Status is optional chrome: fill it when the probe answers, ignore failures.
    if (data.configured) {
      const note = panel.querySelector("#drawer-ps4-note");
      api
        .getPs4TrophySetup()
        .then((ps4) => {
          if (closed || !note) return;
          const keyText = ps4.key_configured ? t("ps4setup.key_configured") : t("ps4setup.key_missing");
          const loaderText = ps4.loader?.reachable
            ? t("ps4setup.loader_ok", { port: ps4.loader.port })
            : t("ps4setup.loader_missing", { port: ps4.loader?.port || 9021 });
          note.textContent = `${keyText} · ${loaderText}`;
        })
        .catch(() => {});
    }

    panel.querySelector("#drawer-storage-advanced")?.addEventListener("toggle", (event) => {
      showStorageAdvanced = event.currentTarget.open;
    });
    panel.querySelector("#drawer-sync-history")?.addEventListener("toggle", (event) => {
      showSyncHistory = event.currentTarget.open;
    });
    panel.querySelector("#drawer-storage-profile")?.addEventListener("change", (event) => {
      const key = event.currentTarget.value;
      applySettingWithEvictCheck({ storage_profile: key }, { kind: "profile", key });
    });
    panel.querySelector("#drawer-video-limit")?.addEventListener("change", (event) => {
      const mb = Number(event.currentTarget.value);
      applySettingWithEvictCheck({ video_cache_limit_mb: mb }, { kind: "cache", mb });
    });

    panel.querySelector("#btn-evict-confirm")?.addEventListener("click", () => {
      if (pendingEvictConfirm) {
        executeSettingsUpdate(pendingEvictConfirm.payload, pendingEvictConfirm.meta);
      }
    });
    panel.querySelector("#btn-evict-cancel")?.addEventListener("click", () => {
      pendingEvictConfirm = null;
      render();
    });

    panel.querySelector("#drawer-sync-interval")?.addEventListener("change", async (event) => {
      const sec = Number(event.currentTarget.value);
      event.currentTarget.disabled = true;
      try {
        await api.updateSettings({ sync_interval_sec: sec });
        if (closed) return;
        showToast(t("toast.sync_policy_updated"));
        await load();
        onChanged?.();
      } catch (err) {
        if (!closed) {
          showToast(err.message);
          render();
        }
      }
    });

    panel.querySelectorAll("[data-ui-theme]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const themeId = btn.dataset.uiTheme;
        const picked = applyTheme(themeId, { persistLocal: true });
        render();
        try {
          await api.updateSettings({ ui_theme: picked.id }, { skipPinPrompt: true });
          if (!closed) showToast(t("toast.theme_updated", { name: t(picked.nameKey) }));
        } catch {
          if (!closed) showToast(t("toast.theme_local_only", { name: t(picked.nameKey) }));
        }
      });
    });

    panel.querySelectorAll("[data-ui-lang]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const lang = btn.dataset.uiLang;
        setUiLang(lang);
        render();
        onChanged?.();
        try {
          await api.updateSettings({ ui_lang: lang }, { skipPinPrompt: true });
        } catch {
          // local language still active
        }
        if (!closed) showToast(t("toast.lang_updated"));
      });
    });

    panel.querySelector("#drawer-cleanup-kind")?.addEventListener("change", (event) => {
      cleanupKind = event.currentTarget.value;
      previewReqToken++;
      previewBusy = false;
      previewData = null;
      render();
    });

    panel.querySelector("#btn-cleanup-preview")?.addEventListener("click", async () => {
      if (previewBusy || cleanupBusy) return;
      const reqId = ++previewReqToken;
      const requestedKind = cleanupKind;
      previewBusy = true;
      previewData = null;
      render();
      try {
        const res = await api.previewPs5Cleanup(requestedKind, 0, { signal: ac.signal });
        if (closed || reqId !== previewReqToken || requestedKind !== cleanupKind) return;
        previewData = res;
      } catch (err) {
        if (!closed && reqId === previewReqToken && err.name !== "AbortError") showToast(err.message);
      } finally {
        if (!closed && reqId === previewReqToken) {
          previewBusy = false;
          render();
        }
      }
    });

    panel.querySelector("#btn-cleanup-cancel")?.addEventListener("click", () => {
      previewData = null;
      render();
    });

    panel.querySelector("#btn-cleanup-confirm")?.addEventListener("click", async () => {
      const snap = previewData;
      if (!snap || cleanupBusy) return;
      cleanupBusy = true;
      previewData = null;
      render();
      try {
        const res = await api.executePs5Cleanup(snap.kind, snap.older_than_days, snap.manifest_id || "");
        if (closed) return;
        const errs = res.errors || [];
        if (errs.length) {
          showToast(t("toast.cleanup_partial", { bytes: formatBytes(res.freed_bytes), deleted: res.deleted, errCount: errs.length }), 4800);
        } else {
          showToast(t("toast.cleanup_ok", { bytes: formatBytes(res.freed_bytes), count: res.deleted }));
        }
        await load();
        onChanged?.();
      } catch (err) {
        if (!closed) showToast(t("toast.cleanup_fail", { msg: err.message }));
      } finally {
        cleanupBusy = false;
        if (!closed) render();
      }
    });

    panel.querySelector("#drawer-sync-now")?.addEventListener("click", async () => {
      try {
        const res = await api.triggerSync();
        if (closed) return;
        if (res.started) {
          showToast(t("toast.sync_started"));
        } else if (res.reason === "console_offline") {
          showToast(t("toast.sync_offline"));
        } else {
          showToast(t("toast.sync_running"));
        }
        await load();
      } catch (err) {
        if (!closed) showToast(err.message);
      }
    });
  };

  root.innerHTML = `<div class="drawer-backdrop" id="drawer-backdrop"><aside class="drawer-panel" role="dialog" aria-modal="true"><div class="empty-state">${esc(t("common.loading"))}</div></aside></div>`;
  root.querySelector("#drawer-backdrop")?.addEventListener("click", (e) => {
    if (e.target.id === "drawer-backdrop") close();
  });
  pushOverlay({ id: "storage-drawer", container: root.querySelector("aside.drawer-panel"), onClose: close });

  try {
    await load();
  } catch (err) {
    if (!closed && err.name !== "AbortError") {
      close();
      showToast(err.message);
    }
  }
}
