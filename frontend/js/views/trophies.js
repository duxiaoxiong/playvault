/** 「奖杯」View — Official PlayStation App profile level, recent trophies & sets. */

import { api } from "../api.js";
import { trophyGradeSvg, uiIcons } from "../icons.js";
import { esc, formatDateTime, formatRelativeTime } from "../utils.js";

const GRADE_LABELS = {
  platinum: "白金",
  gold: "黄金",
  silver: "白银",
  bronze: "青铜",
};

export function createTrophiesView({ setHeroBackdrop }) {
  let containerEl = null;
  let activeSetId = "";
  let filter = "all";
  let sort = "default";
  let revealedHidden = new Set();

  function renderRingSvg(pct, tier) {
    const r = 37;
    const c = 2 * Math.PI * r;
    const offset = c * (1 - Math.max(0, Math.min(100, pct)) / 100);
    const color =
      tier === "platinum"
        ? "var(--platinum)"
        : tier === "gold"
          ? "var(--gold)"
          : tier === "silver"
            ? "var(--silver)"
            : "var(--bronze)";
    return `
      <svg width="86" height="86" viewBox="0 0 86 86" aria-hidden="true">
        <circle cx="43" cy="43" r="${r}" fill="none" stroke="var(--ring-track, rgba(255,255,255,0.1))" stroke-width="5"/>
        <circle cx="43" cy="43" r="${r}" fill="none" stroke="${color}" stroke-width="5"
          stroke-linecap="round" stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}"/>
      </svg>
    `;
  }

  async function renderOverview() {
    const data = await api.getTrophies();
    setHeroBackdrop("", false);
    const lv = data.level;
    const tot = data.totals;

    containerEl.innerHTML = `
      <div class="trophies-page">
        <div class="glass-panel trophy-hero-header">
          <div class="level-ring-wrap">
            <div class="ring-box">
              ${renderRingSvg(lv.progress_pct, lv.tier)}
              <div class="ring-label">
                <div class="ring-level tabular">${lv.level}</div>
                <div class="ring-pct tabular">${lv.progress_pct}%</div>
              </div>
            </div>
            <div>
              <div style="font-size:13px;color:var(--text-dim)">奖杯等级</div>
              <div style="font-size:22px;font-weight:800;margin-top:2px" class="tabular">Lv.${lv.level}</div>
              <div style="font-size:12px;color:var(--text-dim);margin-top:4px" class="tabular">
                总解锁 ${tot.earned} / ${tot.total} · ${lv.points} pt
              </div>
            </div>
          </div>

          <div class="grade-totals-grid">
            ${["platinum", "gold", "silver", "bronze"]
              .map(
                (g) => `
                <div class="grade-stat-box">
                  ${trophyGradeSvg(g, 26)}
                  <div>
                    <div class="grade-stat-val tabular">${tot[g]}</div>
                    <div class="grade-stat-lbl">${GRADE_LABELS[g]}</div>
                  </div>
                </div>`
              )
              .join("")}
          </div>
        </div>

        ${
          data.recent.length
            ? `<section>
                <h3 style="font-size:16px;font-weight:700;margin-bottom:12px">最近解锁</h3>
                <div class="recent-trophies-strip">
                  ${data.recent
                    .map(
                      (r) => `
                      <button class="recent-trophy-card" data-open-set="${esc(r.np_comm_id)}">
                        ${r.icon_url ? `<img src="${esc(r.icon_url)}" alt="" loading="lazy" />` : ""}
                        <div style="min-width:0;flex:1">
                          <div style="display:flex;align-items:center;gap:6px">
                            ${trophyGradeSvg(r.grade, 14)}
                            <span style="font-weight:700;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(r.name)}</span>
                          </div>
                          <div style="font-size:12px;color:var(--text-dim);margin-top:2px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(r.set_name)}</div>
                          <div class="tabular" style="font-size:11px;color:var(--text-muted);margin-top:2px">${esc(formatRelativeTime(r.earned_at))}</div>
                        </div>
                      </button>`
                    )
                    .join("")}
                </div>
              </section>`
            : ""
        }

        <section>
          <div style="display:flex;align-items:center;justify-content:space-between;margin-bottom:12px">
            <h3 style="font-size:16px;font-weight:700">游戏奖杯组</h3>
            <span class="tabular" style="font-size:12px;color:var(--text-dim)">共 ${data.sets.length} 组</span>
          </div>
          ${
            data.sets.length
              ? `<div class="trophy-sets-list">
                  ${data.sets
                    .map(
                      (s) => `
                      <button class="trophy-set-row" data-open-set="${esc(s.np_comm_id)}">
                        ${s.icon_url ? `<img class="trophy-set-icon" src="${esc(s.icon_url)}" alt="" loading="lazy" />` : `<div class="trophy-set-icon"></div>`}
                        <div style="min-width:0">
                          <div style="font-size:16px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(s.name)}</div>
                          <div class="tabular" style="font-size:12px;color:var(--text-dim);margin-top:3px">
                            已解锁 ${s.earned_count} / ${s.total_count} · ${s.progress_pct}%
                            ${s.last_earned_at ? ` · 最近 ${formatRelativeTime(s.last_earned_at)}` : ""}
                          </div>
                          <div class="progress-bar-track">
                            <div class="progress-bar-fill" style="width:${s.progress_pct}%"></div>
                          </div>
                        </div>
                        <div class="trophy-grades-row">
                          <span class="grade-chip">${trophyGradeSvg("platinum", 15)} ${s.counts.platinum.earned}</span>
                          <span class="grade-chip">${trophyGradeSvg("gold", 15)} ${s.counts.gold.earned}</span>
                          <span class="grade-chip">${trophyGradeSvg("silver", 15)} ${s.counts.silver.earned}</span>
                          <span class="grade-chip">${trophyGradeSvg("bronze", 15)} ${s.counts.bronze.earned}</span>
                        </div>
                      </button>`
                    )
                    .join("")}
                </div>`
              : `<div class="empty-state">暂未解析到 PS5 奖杯数据，请在 PS5 在线时同步一次。</div>`
          }
        </section>
      </div>
    `;

    containerEl.querySelectorAll("[data-open-set]").forEach((btn) => {
      btn.addEventListener("click", () => {
        activeSetId = btn.dataset.openSet;
        filter = "all";
        sort = "default";
        revealedHidden.clear();
        render();
      });
    });
  }

  async function renderSetDetail() {
    const data = await api.getTrophySet(activeSetId, filter, sort);
    const s = data.set;
    setHeroBackdrop(s.hero_url || "", true);

    containerEl.innerHTML = `
      <div class="trophies-page">
        <div class="detail-topbar">
          <button class="library-toggle-btn" id="btn-trophy-back">${uiIcons.back} <span>返回奖杯列表</span></button>
          <div style="display:flex;gap:10px;flex-wrap:wrap">
            <div class="filter-pills">
              ${[
                { id: "all", label: "全部" },
                { id: "earned", label: "已解锁" },
                { id: "locked", label: "未解锁" },
              ]
                .map((f) => `<button class="filter-pill ${filter === f.id ? "active" : ""}" data-tfilter="${f.id}">${f.label}</button>`)
                .join("")}
            </div>
            <div class="filter-pills">
              ${[
                { id: "default", label: "默认" },
                { id: "earned", label: "解锁时间" },
                { id: "grade", label: "品级" },
              ]
                .map((o) => `<button class="filter-pill ${sort === o.id ? "active" : ""}" data-tsort="${o.id}">${o.label}</button>`)
                .join("")}
            </div>
          </div>
        </div>

        <div class="glass-panel" style="display:flex;align-items:center;justify-content:space-between;gap:18px;flex-wrap:wrap">
          <div style="display:flex;align-items:center;gap:16px">
            ${s.icon_url ? `<img class="trophy-set-icon" src="${esc(s.icon_url)}" alt="" />` : ""}
            <div>
              <h2 style="font-size:21px;font-weight:800">${esc(s.name)}</h2>
              <div class="tabular" style="font-size:13px;color:var(--text-dim);margin-top:4px">
                完成度 ${s.progress_pct}% · ${s.earned_count} / ${s.total_count} 个奖杯
              </div>
            </div>
          </div>
          <div class="trophy-grades-row">
            <span class="grade-chip">${trophyGradeSvg("platinum", 17)} ${s.counts.platinum.earned}/${s.counts.platinum.total}</span>
            <span class="grade-chip">${trophyGradeSvg("gold", 17)} ${s.counts.gold.earned}/${s.counts.gold.total}</span>
            <span class="grade-chip">${trophyGradeSvg("silver", 17)} ${s.counts.silver.earned}/${s.counts.silver.total}</span>
            <span class="grade-chip">${trophyGradeSvg("bronze", 17)} ${s.counts.bronze.earned}/${s.counts.bronze.total}</span>
          </div>
        </div>

        <div class="trophy-items-list">
          ${
            data.trophies.length
              ? data.trophies
                  .map((t) => {
                    const isMasked = t.hidden && !t.earned && !revealedHidden.has(t.trophy_id);
                    return `
                    <div class="trophy-row ${t.earned ? "" : "locked"}">
                      ${
                        isMasked
                          ? `<div class="trophy-row-icon masked">${uiIcons.lock}</div>`
                          : t.icon_url
                          ? `<img class="trophy-row-icon" src="${esc(t.icon_url)}" alt="" loading="lazy" />`
                          : `<div class="trophy-row-icon"></div>`
                      }
                      <div style="min-width:0">
                        <div class="trophy-row-title">
                          ${trophyGradeSvg(t.grade, 16)}
                          <span>${isMasked ? "隐藏奖杯" : esc(t.name)}</span>
                        </div>
                        <div class="trophy-row-desc">
                          ${
                            isMasked
                              ? `<button class="link-subtle" data-reveal-tid="${t.trophy_id}">点击查看隐藏奖杯详情</button>`
                              : esc(t.detail)
                          }
                        </div>
                      </div>
                      <div class="trophy-row-right tabular">
                        ${
                          t.earned
                            ? `<div style="color:var(--ok);font-weight:700">已解锁</div><div style="margin-top:2px">${esc(formatDateTime(t.earned_at))}</div>`
                            : `<div>未解锁</div>`
                        }
                      </div>
                    </div>`;
                  })
                  .join("")
              : `<div class="empty-state">当前筛选条件下没有奖杯</div>`
          }
        </div>
      </div>
    `;

    containerEl.querySelector("#btn-trophy-back")?.addEventListener("click", () => {
      activeSetId = "";
      render();
    });
    containerEl.querySelectorAll("[data-tfilter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        filter = btn.dataset.tfilter;
        render();
      });
    });
    containerEl.querySelectorAll("[data-tsort]").forEach((btn) => {
      btn.addEventListener("click", () => {
        sort = btn.dataset.tsort;
        render();
      });
    });
    containerEl.querySelectorAll("[data-reveal-tid]").forEach((btn) => {
      btn.addEventListener("click", () => {
        revealedHidden.add(Number(btn.dataset.revealTid));
        render();
      });
    });
  }

  async function render() {
    if (!containerEl) return;
    if (activeSetId) await renderSetDetail();
    else await renderOverview();
  }

  return {
    async mount(el, { setId = "" } = {}) {
      containerEl = el;
      activeSetId = setId;
      await render();
    },
    refresh: render,
  };
}
