/** Slide-over Storage Profile, Video Cache Limit, PS5 Cleanup & Connection drawer. */

import { api } from "../api.js";
import { openConnectionModal } from "./connection_modal.js";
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
    const connPromise =
      typeof api.getConnection === "function"
        ? api.getConnection()
        : fetch("/api/connection").then((r) => (r.ok ? r.json() : null));
    const [st, conn] = await Promise.all([api.getStorage({ signal: ac.signal }), connPromise]);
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
    const total = Math.max(1, nas.total_bytes);
    const ssPct = Math.round((nas.screenshots_bytes / total) * 100);
    const vidPct = Math.round((nas.videos_bytes / total) * 100);
    const assetPct = nas.total_bytes > 0 ? Math.max(0, 100 - ssPct - vidPct) : 0;
    const activeProfile = data.settings.storage_profile || "balanced";
    const limitMb = Number(data.settings.video_cache_limit_mb);
    const syncSec = Number(data.settings.sync_interval_sec);
    const langPref = getUiLangPref();
    const activeTheme = document.documentElement.dataset.theme || data.settings.ui_theme || getTheme();

    const subText = !data.configured
      ? t("drawer.sub_unconfigured")
      : data.online
        ? t("drawer.sub_online", { provider: caps.provider })
        : t("drawer.sub_offline");

    const modeName = connInfo?.provider === "ps5upload"
      ? t("drawer.conn_mode_ps5upload")
      : t("drawer.conn_mode_ftp");
    const endpointDesc = connInfo?.configured
      ? `${connInfo.console_addr}${connInfo.provider === "ftp" ? `:${connInfo.ftp_port}` : ""}`
      : t("drawer.sub_unconfigured");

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
        <div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
          <div style="min-width:0">
            <strong style="font-size:14px">${esc(t("drawer.conn_title"))}</strong>
            <div style="font-size:12px;color:var(--text-dim);margin-top:2px" class="tabular">
              ${esc(modeName)} · ${esc(endpointDesc)}
            </div>
          </div>
          <button type="button" class="btn-glass" id="drawer-open-conn" style="padding:7px 13px;font-size:12px">
            ${esc(t("drawer.conn_edit"))}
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
        <div style="font-size:14px;font-weight:700">${esc(t("drawer.profile_title"))}</div>
        <div style="font-size:12px;color:var(--text-dim);line-height:1.5">${esc(t("drawer.profile_desc"))}</div>
        <div class="profile-choice-list">
          ${PROFILE_OPTIONS.map(
            (opt) => `
            <button type="button" class="profile-choice ${activeProfile === opt.key ? "active" : ""}" data-sprofile="${opt.key}">
              <strong>${esc(t(opt.titleKey))}</strong>
              <span>${esc(t(opt.descKey))}</span>
            </button>`
          ).join("")}
        </div>
      </div>

      <div class="drawer-card">
        <div style="font-size:14px;font-weight:700">${esc(t("drawer.cache_title"))}</div>
        <div style="font-size:12px;color:var(--text-dim);line-height:1.5">${esc(t("drawer.cache_desc"))}</div>
        <div class="filter-pills">
          ${CACHE_PRESETS_MB.map(
            (p) => `<button type="button" class="filter-pill ${limitMb === p.mb ? "active" : ""}" data-limit="${p.mb}">${esc(p.labelKey ? t(p.labelKey) : p.label)}</button>`
          ).join("")}
        </div>
        ${
          pendingEvictConfirm
            ? `<div class="form-banner warn-box">
                <div>${esc(t("drawer.evict_warn", { count: pendingEvictConfirm.wouldEvict, bytes: formatBytes(pendingEvictConfirm.wouldFreeBytes) }))}</div>
                <div style="display:flex;gap:8px;margin-top:8px">
                  <button type="button" class="btn-danger-ghost btn-xs" id="btn-evict-confirm">${esc(t("drawer.evict_confirm_btn"))}</button>
                  <button type="button" class="btn-glass btn-xs" id="btn-evict-cancel">${esc(t("common.cancel"))}</button>
                </div>
              </div>`
            : ""
        }
      </div>

      <div class="drawer-card">
        <div style="display:flex;align-items:center;justify-content:space-between">
          <strong style="font-size:14px">${esc(t("drawer.cleanup_title"))}</strong>
          <span class="tabular" style="font-size:12px;color:var(--text-dim)">${esc(t("drawer.cleanup_reclaimable", { bytes: formatBytes(data.ps5_reclaimable.bytes) }))}</span>
        </div>
        <div style="font-size:12px;color:var(--text-dim);line-height:1.5">
          ${esc(t("drawer.cleanup_desc", { count: data.ps5_reclaimable.count }))}
          ${exclLite > 0 ? `<div style="margin-top:4px;color:var(--warn)">${esc(t("drawer.cleanup_lite_note", { count: exclLite }))}</div>` : ""}
        </div>
        <div class="filter-pills">
          ${[
            { k: "all", label: t("drawer.cleanup_all") },
            { k: "video", label: t("drawer.cleanup_video") },
            { k: "screenshot", label: t("drawer.cleanup_screenshot") },
          ]
            .map((x) => `<button type="button" class="filter-pill ${cleanupKind === x.k ? "active" : ""}" data-ckind="${x.k}">${esc(x.label)}</button>`)
            .join("")}
        </div>
        <button type="button" class="btn-glass" id="btn-cleanup-preview" style="justify-content:center" ${data.ps5_reclaimable.count === 0 ? "disabled" : ""}>
          ${esc(t("drawer.cleanup_preview"))}
        </button>
        ${
          previewData
            ? `<div class="cleanup-preview-box">
                <div>${t("drawer.cleanup_summary", { count: previewData.count, bytes: esc(formatBytes(previewData.bytes)), ss: previewData.screenshots, vid: previewData.videos })}</div>
                ${previewData.sample_names.length ? `<div style="color:var(--text-dim)">${esc(t("drawer.cleanup_sample", { names: previewData.sample_names.join(", ") }))}</div>` : ""}
                <button type="button" class="btn-danger-ghost" id="btn-cleanup-confirm" style="justify-content:center" ${!canDeletePs5 || previewData.count === 0 ? "disabled" : ""}>
                  ${esc(canDeletePs5 ? t("drawer.cleanup_confirm") : t("drawer.cleanup_offline"))}
                </button>
              </div>`
            : ""
        }
      </div>

      <div class="drawer-card">
        <div style="font-size:14px;font-weight:700">${esc(t("drawer.sync_title"))}</div>
        <div style="font-size:12px;color:var(--text-dim);line-height:1.5">${esc(t("drawer.sync_desc"))}</div>
        <div class="filter-pills">
          ${SYNC_PRESETS_SEC.map(
            (p) => `<button type="button" class="filter-pill ${syncSec === p.sec ? "active" : ""}" data-sync-sec="${p.sec}">${esc(t(p.labelKey))}</button>`
          ).join("")}
        </div>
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

      <div class="drawer-card">
        <div style="display:flex;align-items:center;justify-content:space-between">
          <strong style="font-size:14px">${esc(t("drawer.logs_title"))}</strong>
          <button type="button" class="btn-glass" id="drawer-sync-now" style="padding:6px 12px;font-size:12px" ${data.syncing ? "disabled" : ""}>
            ${esc(data.syncing ? t("drawer.syncing") : t("drawer.sync_now"))}
          </button>
        </div>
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
                    return `<div class="sync-log-block"><div class="sync-log-row tabular"><span>${formatDateTime(r.started_at)} (${esc(r.trigger)})</span><span>${esc(desc)}</span></div>${warnDetail}</div>`;
                  })
                  .join("")
              : `<div style="font-size:12px;color:var(--text-dim)">${esc(t("drawer.logs_empty"))}</div>`
          }
        </div>
      </div>
    `;
  };

  const applySettingWithEvictCheck = async (payload, meta) => {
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
        render();
        return;
      }
    } catch {
      // proceed directly if preview unavailable
    }
    await executeSettingsUpdate(payload, meta);
  };

  const executeSettingsUpdate = async (payload, meta) => {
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
        onSaved: () => onChanged?.(),
        onCancel: () => openStorageDrawer({ onChanged }),
      });
    });

    panel.querySelectorAll("[data-sprofile]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = btn.dataset.sprofile;
        applySettingWithEvictCheck({ storage_profile: key }, { kind: "profile", key });
      });
    });

    panel.querySelectorAll("[data-limit]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const mb = Number(btn.dataset.limit);
        applySettingWithEvictCheck({ video_cache_limit_mb: mb }, { kind: "cache", mb });
      });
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

    panel.querySelectorAll("[data-sync-sec]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sec = Number(btn.dataset.syncSec);
        try {
          await api.updateSettings({ sync_interval_sec: sec });
          if (closed) return;
          showToast(t("toast.sync_policy_updated"));
          await load();
          onChanged?.();
        } catch (err) {
          if (!closed) showToast(err.message);
        }
      });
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

    panel.querySelectorAll("[data-ckind]").forEach((btn) => {
      btn.addEventListener("click", () => {
        cleanupKind = btn.dataset.ckind;
        previewData = null;
        render();
      });
    });

    panel.querySelector("#btn-cleanup-preview")?.addEventListener("click", async () => {
      const reqId = ++previewReqToken;
      const requestedKind = cleanupKind;
      try {
        const res = await api.previewPs5Cleanup(requestedKind, 0, { signal: ac.signal });
        if (closed || reqId !== previewReqToken || requestedKind !== cleanupKind) return;
        previewData = res;
        render();
      } catch (err) {
        if (!closed && err.name !== "AbortError") showToast(err.message);
      }
    });

    panel.querySelector("#btn-cleanup-confirm")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      const snap = previewData;
      if (!snap) return;
      btn.disabled = true;
      try {
        const res = await api.executePs5Cleanup(snap.kind, snap.older_than_days, snap.manifest_id || "");
        if (closed) return;
        const errs = res.errors || [];
        if (errs.length) {
          showToast(t("toast.cleanup_partial", { bytes: formatBytes(res.freed_bytes), deleted: res.deleted, errCount: errs.length }), 4800);
        } else {
          showToast(t("toast.cleanup_ok", { bytes: formatBytes(res.freed_bytes), count: res.deleted }));
        }
        previewData = null;
        await load();
        onChanged?.();
      } catch (err) {
        if (!closed) {
          showToast(t("toast.cleanup_fail", { msg: err.message }));
          btn.disabled = false;
        }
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
