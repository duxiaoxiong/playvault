/** Slide-over Storage, Video Cache Limit & Confirmed PS5 Cleanup drawer. */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { esc, formatBytes, formatDateTime, showToast } from "../utils.js";

const CACHE_PRESETS_MB = [
  { mb: 5120, label: "5 GB" },
  { mb: 10240, label: "10 GB" },
  { mb: 20480, label: "20 GB" },
  { mb: 51200, label: "50 GB" },
];

const SYNC_PRESETS_SEC = [
  { sec: 900, label: "15 分钟" },
  { sec: 1800, label: "30 分钟" },
  { sec: 3600, label: "1 小时" },
  { sec: 0, label: "仅事件/手动" },
];

export async function openStorageDrawer({ onChanged } = {}) {
  const root = document.getElementById("drawer-root");
  if (!root) return;

  let cleanupKind = "all";
  let previewData = null;
  let data = null;

  const close = () => {
    root.innerHTML = "";
  };

  const load = async () => {
    data = await api.getStorage();
    render();
  };

  const render = () => {
    if (!data) return;
    const nas = data.nas;
    const total = Math.max(1, nas.total_bytes);
    const ssPct = Math.round((nas.screenshots_bytes / total) * 100);
    const vidPct = Math.round((nas.videos_bytes / total) * 100);
    const assetPct = Math.max(0, 100 - ssPct - vidPct);
    const limitMb = data.settings.video_cache_limit_mb;
    const syncSec = data.settings.sync_interval_sec;

    root.innerHTML = `
      <div class="drawer-backdrop" id="drawer-backdrop">
        <aside class="drawer-panel" role="dialog" aria-label="存储与同步">
          <div class="drawer-head">
            <div>
              <div style="font-size:18px;font-weight:800">存储与同步</div>
              <div style="font-size:12px;color:var(--text-dim);margin-top:2px">
                ${data.online ? "PS5 当前在线，后台增量同步中" : "PS5 离线 · 当前展示 NAS 持久档案"}
              </div>
            </div>
            <button class="icon-btn" id="drawer-close" aria-label="关闭">${uiIcons.close}</button>
          </div>

          <div class="drawer-card">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <strong style="font-size:14px">NAS 持久化档案</strong>
              <span class="tabular" style="font-size:13px;color:var(--ps-glow)">${formatBytes(nas.total_bytes)}</span>
            </div>
            <div class="storage-bar">
              <div class="storage-seg-ss" style="width:${ssPct}%"></div>
              <div class="storage-seg-vid" style="width:${vidPct}%"></div>
              <div class="storage-seg-assets" style="width:${assetPct}%"></div>
            </div>
            <div class="kv-list tabular">
              <div class="kv-row"><span>截图 (${nas.archived_screenshots} 张 · 永久保留)</span><strong>${formatBytes(nas.screenshots_bytes)}</strong></div>
              <div class="kv-row"><span>录像 (${nas.archived_videos} 段${nas.evicted_videos ? ` · ${nas.evicted_videos} 段仅存主机` : ""})</span><strong>${formatBytes(nas.videos_bytes)}</strong></div>
              <div class="kv-row"><span>数据库与游戏/奖杯素材</span><strong>${formatBytes(nas.assets_bytes + nas.thumbs_bytes + nas.db_bytes)}</strong></div>
            </div>
          </div>

          <div class="drawer-card">
            <div style="font-size:14px;font-weight:700">录像半自动缓存上限</div>
            <div style="font-size:12px;color:var(--text-dim);line-height:1.5">
              超额时自动清理最旧且未收藏的本地录像文件（缩略图与记录永久保留）；已收藏录像永不清理。
            </div>
            <div class="filter-pills">
              ${CACHE_PRESETS_MB.map(
                (p) => `<button class="filter-pill ${limitMb === p.mb ? "active" : ""}" data-limit="${p.mb}">${p.label}</button>`
              ).join("")}
            </div>
          </div>

          <div class="drawer-card">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <strong style="font-size:14px">PS5 主机空间清理</strong>
              <span class="tabular" style="font-size:12px;color:var(--text-dim)">可释放 ${formatBytes(data.ps5_reclaimable.bytes)}</span>
            </div>
            <div style="font-size:12px;color:var(--text-dim);line-height:1.5">
              仅处理已完整归档至 NAS 的原文件（${data.ps5_reclaimable.count} 项），删除后 NAS 副本仍完整保留。
            </div>
            <div class="filter-pills">
              ${[
                { k: "all", label: "全部已归档" },
                { k: "video", label: "仅录像" },
                { k: "screenshot", label: "仅截图" },
              ]
                .map((x) => `<button class="filter-pill ${cleanupKind === x.k ? "active" : ""}" data-ckind="${x.k}">${x.label}</button>`)
                .join("")}
            </div>
            <button class="btn-glass" id="btn-cleanup-preview" style="justify-content:center" ${data.ps5_reclaimable.count === 0 ? "disabled" : ""}>
              预览可清理列表
            </button>
            ${
              previewData
                ? `<div style="padding:12px;border-radius:12px;background:rgba(255,93,108,0.08);border:1px solid rgba(255,93,108,0.28);font-size:12px;display:flex;flex-direction:column;gap:8px">
                    <div>将从 PS5 删除 <strong>${previewData.count}</strong> 个已归档文件（释放 <strong>${formatBytes(previewData.bytes)}</strong>）：截图 ${previewData.screenshots} · 录像 ${previewData.videos}</div>
                    ${previewData.sample_names.length ? `<div style="color:var(--text-dim)">示例：${esc(previewData.sample_names.join(", "))}</div>` : ""}
                    <button class="btn-danger-ghost" id="btn-cleanup-confirm" style="justify-content:center" ${!data.online || previewData.count === 0 ? "disabled" : ""}>
                      ${data.online ? "确认从 PS5 删除原文件（保留 NAS 副本）" : "PS5 离线，暂不可执行主机删除"}
                    </button>
                  </div>`
                : ""
            }
          </div>

          <div class="drawer-card">
            <div style="font-size:14px;font-weight:700">自动同步策略</div>
            <div style="font-size:12px;color:var(--text-dim);line-height:1.5">
              PS5 刚开机上线或退出游戏时自动同步一次；平时按所选周期低频兜底，无变动时零文件下载。
            </div>
            <div class="filter-pills">
              ${SYNC_PRESETS_SEC.map(
                (p) => `<button class="filter-pill ${syncSec === p.sec ? "active" : ""}" data-sync-sec="${p.sec}">${p.label}</button>`
              ).join("")}
            </div>
          </div>

          <div class="drawer-card">
            <div style="display:flex;align-items:center;justify-content:space-between">
              <strong style="font-size:14px">最近同步记录</strong>
              <button class="btn-glass" id="drawer-sync-now" style="padding:6px 12px;font-size:12px" ${data.syncing ? "disabled" : ""}>
                ${data.syncing ? "同步中…" : "立即同步"}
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
                            ? `游戏 ${s.games_synced || 0} · 奖杯 ${s.trophies_synced || 0} · 截${s.screenshots_archived || 0}/录${s.videos_archived || 0}`
                            : r.error || r.status;
                        return `<div class="sync-log-row tabular"><span>${formatDateTime(r.started_at)} (${esc(r.trigger)})</span><span>${esc(desc)}</span></div>`;
                      })
                      .join("")
                  : `<div style="font-size:12px;color:var(--text-dim)">暂无记录</div>`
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

    root.querySelectorAll("[data-limit]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const mb = Number(btn.dataset.limit);
        try {
          const res = await api.updateSettings({ video_cache_limit_mb: mb });
          const ev = res.eviction?.evicted || 0;
          showToast(ev > 0 ? `上限已更新，并清理了 ${ev} 段旧缓存` : "视频缓存上限已更新");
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
          showToast("自动同步策略已更新");
          await load();
          onChanged?.();
        } catch (err) {
          showToast(err.message);
        }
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
        showToast(`已从 PS5 释放 ${formatBytes(res.freed_bytes)}（共 ${res.deleted} 项）`);
        previewData = null;
        await load();
        onChanged?.();
      } catch (err) {
        showToast(`清理失败：${err.message}`);
        e.target.disabled = false;
      }
    });

    root.querySelector("#drawer-sync-now")?.addEventListener("click", async () => {
      try {
        await api.triggerSync();
        showToast("已触发增量同步");
        setTimeout(() => load().catch(() => {}), 1800);
      } catch (err) {
        showToast(err.message);
      }
    });
  };

  root.innerHTML = `<div class="drawer-backdrop"><aside class="drawer-panel"><div class="empty-state">加载中…</div></aside></div>`;
  try {
    await load();
  } catch (err) {
    close();
    showToast(err.message);
  }
}
