/** Slide-over Storage Profile, Video Cache Limit, PS5 Cleanup & Connection drawer. */

import { api } from "../api.js";
import { openConnectionModal } from "./connection_modal.js";
import { uiIcons } from "../icons.js";
import { getUiLangPref, setUiLang, t } from "../i18n.js";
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

export async function openStorageDrawer({ onChanged } = {}) {
  const root = document.getElementById("drawer-root");
  if (!root) return;

  let cleanupKind = "all";
  let previewData = null;
  let data = null;
  let connInfo = null;

  const close = () => {
    root.innerHTML = "";
  };

  const load = async () => {
    const connPromise =
      typeof api.getConnection === "function"
        ? api.getConnection()
        : fetch("/api/connection").then((r) => (r.ok ? r.json() : null));
    const [st, conn] = await Promise.all([api.getStorage(), connPromise]);
    data = st;
    connInfo = conn;
    render();
  };

  const render = () => {
    if (!data) return;
    const nas = data.nas;
    const caps = data.capabilities || { provider: "ftp", delete: true };
    const canDeletePs5 = Boolean(data.online && caps.delete);
    const total = Math.max(1, nas.total_bytes);
    const ssPct = Math.round((nas.screenshots_bytes / total) * 100);
    const vidPct = Math.round((nas.videos_bytes / total) * 100);
    const assetPct = Math.max(0, 100 - ssPct - vidPct);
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

    root.innerHTML = `
      <div class="drawer-backdrop" id="drawer-backdrop">
        <aside class="drawer-panel" role="dialog" aria-label="${esc(t("drawer.title"))}">
          <div class="drawer-head">
            <div>
              <div style="font-size:18px;font-weight:800">${esc(t("drawer.title"))}</div>
              <div style="font-size:12px;color:var(--text-dim);margin-top:2px">${esc(subText)}</div>
            </div>
            <button class="icon-btn" id="drawer-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>

          <div class="drawer-card">
            <div style="display:flex;align-items:center;justify-content:space-between;gap:10px">
              <div>
                <strong style="font-size:14px">${esc(t("drawer.conn_title"))}</strong>
                <div style="font-size:12px;color:var(--text-dim);margin-top:2px" class="tabular">
                  ${esc(modeName)} · ${esc(endpointDesc)}
                </div>
              </div>
              <button class="btn-glass" id="drawer-open-conn" style="padding:7px 13px;font-size:12px">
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
              <div class="kv-row"><span>${esc(t("drawer.videos_row", { count: nas.archived_videos, evicted: nas.evicted_videos ? t("drawer.videos_evicted", { count: nas.evicted_videos }) : "" }))}</span><strong>${formatBytes(nas.videos_bytes)}</strong></div>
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
                (p) => `<button class="filter-pill ${limitMb === p.mb ? "active" : ""}" data-limit="${p.mb}">${esc(p.labelKey ? t(p.labelKey) : p.label)}</button>`
              ).join("")}
            </div>
          </div>

          <div class="drawer-card">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <strong style="font-size:14px">${esc(t("drawer.cleanup_title"))}</strong>
              <span class="tabular" style="font-size:12px;color:var(--text-dim)">${esc(t("drawer.cleanup_reclaimable", { bytes: formatBytes(data.ps5_reclaimable.bytes) }))}</span>
            </div>
            <div style="font-size:12px;color:var(--text-dim);line-height:1.5">
              ${esc(t("drawer.cleanup_desc", { count: data.ps5_reclaimable.count }))}
            </div>
            <div class="filter-pills">
              ${[
                { k: "all", label: t("drawer.cleanup_all") },
                { k: "video", label: t("drawer.cleanup_video") },
                { k: "screenshot", label: t("drawer.cleanup_screenshot") },
              ]
                .map((x) => `<button class="filter-pill ${cleanupKind === x.k ? "active" : ""}" data-ckind="${x.k}">${esc(x.label)}</button>`)
                .join("")}
            </div>
            <button class="btn-glass" id="btn-cleanup-preview" style="justify-content:center" ${data.ps5_reclaimable.count === 0 ? "disabled" : ""}>
              ${esc(t("drawer.cleanup_preview"))}
            </button>
            ${
              previewData
                ? `<div style="padding:12px;border-radius:12px;background:rgba(255,93,108,0.08);border:1px solid rgba(255,93,108,0.28);font-size:12px;display:flex;flex-direction:column;gap:8px">
                    <div>${t("drawer.cleanup_summary", { count: previewData.count, bytes: esc(formatBytes(previewData.bytes)), ss: previewData.screenshots, vid: previewData.videos })}</div>
                    ${previewData.sample_names.length ? `<div style="color:var(--text-dim)">${esc(t("drawer.cleanup_sample", { names: previewData.sample_names.join(", ") }))}</div>` : ""}
                    <button class="btn-danger-ghost" id="btn-cleanup-confirm" style="justify-content:center" ${!canDeletePs5 || previewData.count === 0 ? "disabled" : ""}>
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
                (p) => `<button class="filter-pill ${syncSec === p.sec ? "active" : ""}" data-sync-sec="${p.sec}">${esc(t(p.labelKey))}</button>`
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
                .map((x) => `<button class="filter-pill ${langPref === x.v ? "active" : ""}" data-ui-lang="${x.v}">${esc(x.label)}</button>`)
                .join("")}
            </div>
          </div>

          <div class="drawer-card">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <strong style="font-size:14px">${esc(t("drawer.logs_title"))}</strong>
              <button class="btn-glass" id="drawer-sync-now" style="padding:6px 12px;font-size:12px" ${data.syncing ? "disabled" : ""}>
                ${esc(data.syncing ? t("drawer.syncing") : t("drawer.sync_now"))}
              </button>
            </div>
            <div>
              ${
                data.sync_runs.length
                  ? data.sync_runs
                      .slice(0, 6)
                      .map((r) => {
                        const s = r.summary || {};
                        const desc =
                          r.status === "ok"
                            ? t("drawer.log_ok", {
                                games: s.games_synced || 0,
                                trophies: s.trophies_synced || 0,
                                ss: s.screenshots_archived || 0,
                                vid: s.videos_archived || 0,
                              })
                            : r.error || r.status;
                        return `<div class="sync-log-row tabular"><span>${formatDateTime(r.started_at)} (${esc(r.trigger)})</span><span>${esc(desc)}</span></div>`;
                      })
                      .join("")
                  : `<div style="font-size:12px;color:var(--text-dim)">${esc(t("drawer.logs_empty"))}</div>`
              }
            </div>
          </div>
        </aside>
      </div>
    `;

    root.querySelector("#drawer-close")?.addEventListener("click", close);
    root.querySelector("#drawer-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "drawer-backdrop") close();
    });

    root.querySelector("#drawer-open-conn")?.addEventListener("click", () => {
      const snapshot = connInfo;
      close();
      openConnectionModal({
        initial: snapshot,
        onSaved: () => onChanged?.(),
      });
    });

    root.querySelectorAll("[data-sprofile]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const key = btn.dataset.sprofile;
        try {
          await api.updateSettings({ storage_profile: key });
          const label = t(`drawer.profile_${key}`);
          showToast(t("toast.profile_updated", { name: label }));
          await load();
          onChanged?.();
        } catch (err) {
          showToast(err.message);
        }
      });
    });

    root.querySelectorAll("[data-limit]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mb = Number(btn.dataset.limit);
        try {
          const res = await api.updateSettings({ video_cache_limit_mb: mb });
          const ev = res.eviction?.evicted || 0;
          showToast(ev > 0 ? t("toast.cache_evicted", { count: ev }) : t("toast.cache_updated"));
          await load();
          onChanged?.();
        } catch (err) {
          showToast(err.message);
        }
      });
    });

    root.querySelectorAll("[data-sync-sec]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const sec = Number(btn.dataset.syncSec);
        try {
          await api.updateSettings({ sync_interval_sec: sec });
          showToast(t("toast.sync_policy_updated"));
          await load();
          onChanged?.();
        } catch (err) {
          showToast(err.message);
        }
      });
    });

    root.querySelectorAll("[data-ui-theme]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const themeId = btn.dataset.uiTheme;
        const picked = applyTheme(themeId, { persistLocal: true });
        render();
        try {
          await api.updateSettings({ ui_theme: picked.id });
        } catch {
          // keep immediate local theme preview even when PIN dialog is dismissed
        }
        showToast(t("toast.theme_updated", { name: t(picked.nameKey) }));
      });
    });

    root.querySelectorAll("[data-ui-lang]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const lang = btn.dataset.uiLang;
        setUiLang(lang);
        try {
          await api.updateSettings({ ui_lang: lang });
        } catch {
          // client preference is already applied even if read-only PIN declined
        }
        showToast(t("toast.lang_updated"));
        render();
        onChanged?.();
      });
    });

    root.querySelectorAll("[data-ckind]").forEach((btn) => {
      btn.addEventListener("click", () => {
        cleanupKind = btn.dataset.ckind;
        previewData = null;
        render();
      });
    });

    root.querySelector("#btn-cleanup-preview")?.addEventListener("click", async () => {
      try {
        previewData = await api.previewPs5Cleanup(cleanupKind, 0);
        render();
      } catch (err) {
        showToast(err.message);
      }
    });

    root.querySelector("#btn-cleanup-confirm")?.addEventListener("click", async (e) => {
      e.target.disabled = true;
      try {
        const res = await api.executePs5Cleanup(cleanupKind, 0);
        showToast(t("toast.cleanup_ok", { bytes: formatBytes(res.freed_bytes), count: res.deleted }));
        previewData = null;
        await load();
        onChanged?.();
      } catch (err) {
        showToast(t("toast.cleanup_fail", { msg: err.message }));
        e.target.disabled = false;
      }
    });

    root.querySelector("#drawer-sync-now")?.addEventListener("click", async () => {
      try {
        await api.triggerSync();
        showToast(t("toast.sync_started"));
        setTimeout(() => load().catch(() => {}), 1800);
      } catch (err) {
        showToast(err.message);
      }
    });
  };

  root.innerHTML = `<div class="drawer-backdrop"><aside class="drawer-panel"><div class="empty-state">${esc(t("common.loading"))}</div></aside></div>`;
  try {
    await load();
  } catch (err) {
    close();
    showToast(err.message);
  }
}
