/** Trophies tab: PS5 level, pinned chase targets, recent feed, DLC groups, in-place spoiler reveal & unlock moments. */

import { api, getViewUid } from "../api.js";
import { trophyGradeSvg, uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { esc, formatDateTime, formatRelativeTime, showToast } from "../utils.js";
import { openFilterSheet } from "../components/filter_sheet.js";
import { openLightbox } from "../components/lightbox.js";
import { openPs4TrophySetup, renderPs4SetupCard } from "../components/ps4_trophy_setup.js";

const GRADES = ["platinum", "gold", "silver", "bronze"];

function revealedStorageKey(uid, npCommId) {
  return `playvault_revealed:${uid || "0"}:${npCommId}`;
}

function loadRevealedSet(uid, npCommId) {
  try {
    const raw = localStorage.getItem(revealedStorageKey(uid, npCommId));
    if (!raw) return new Set();
    const arr = JSON.parse(raw);
    return new Set(Array.isArray(arr) ? arr.map(Number) : []);
  } catch {
    return new Set();
  }
}

function saveRevealedSet(uid, npCommId, set) {
  try {
    if (!set.size) {
      localStorage.removeItem(revealedStorageKey(uid, npCommId));
    } else {
      localStorage.setItem(revealedStorageKey(uid, npCommId), JSON.stringify(Array.from(set)));
    }
  } catch {
    // ignore storage quota errors
  }
}

function isTrophyRevealed(item, revealedSet) {
  return !item.hidden || Boolean(item.earned) || revealedSet.has(Number(item.trophy_id));
}

function guideSearchUrl(setName, trophyName) {
  const q = `${setName || ""} ${trophyName || ""} trophy guide`.trim();
  return `https://www.google.com/search?q=${encodeURIComponent(q)}`;
}

function iconSlotHtml(item, revealed) {
  if (!revealed) {
    return `<div class="trophy-row-icon masked" data-role="icon-slot" title="${esc(t("trophies.hidden_title"))}">${uiIcons.lock}</div>`;
  }
  return item.icon_url
    ? `<img class="trophy-row-icon" data-role="icon-slot" src="${esc(item.icon_url)}" alt="${esc(item.name)}" loading="lazy" />`
    : `<div class="trophy-row-icon masked" data-role="icon-slot">${trophyGradeSvg(item.grade, 24)}</div>`;
}

function guideSlotHtml(setName, item, revealed) {
  if (!revealed) return `<span data-role="guide-slot"></span>`;
  return `
    <a
      class="tr-icon-act"
      data-role="guide-slot"
      href="${esc(guideSearchUrl(setName, item.name))}"
      target="_blank"
      rel="noopener noreferrer"
      title="${esc(t("trophies.guide_btn"))}"
      aria-label="${esc(t("trophies.guide_btn"))}"
    >
      ${uiIcons.external}
    </a>`;
}

function progressBarSlotHtml(item, revealed) {
  if (!revealed || !item.target_value) return `<div data-role="prog-slot"></div>`;
  const targetNum = Number(item.target_value || 0);
  if (!Number.isFinite(targetNum) || targetNum <= 0) {
    return `<div class="tr-prog-row" data-role="prog-slot"><span class="tr-prog-num tabular-num">${esc(item.target_value)}</span></div>`;
  }
  const rawCur = Number(item.progress_value || 0);
  const cur = item.earned && rawCur < targetNum ? targetNum : rawCur;
  const pct = Math.min(100, Math.max(0, (cur / targetNum) * 100));
  return `
    <div class="tr-prog-row" data-role="prog-slot">
      <div class="pv-line-track"><div class="pv-line-fill ${item.earned || pct >= 100 ? "done" : ""}" style="width:${pct}%"></div></div>
      <span class="tr-prog-num tabular-num">${cur.toLocaleString()} / ${targetNum.toLocaleString()}</span>
    </div>`;
}

export function createTrophiesView({
  setHeroBackdrop,
  navigateToGame,
  navigateToMedia,
  navigateToProgress,
  onRouteChange,
  getStatusData,
}) {
  let detailSetId = null;
  let detailFilter = "all";
  let detailSort = "locked_first";
  let detailSortExplicit = false;
  let detailGroup = "all";
  let detailGrade = "";
  let detailQuery = "";
  let focusTrophyId = null;

  let overviewTab = "sets"; // sets | recent | pinned
  let recentExpanded = false;
  let setQuery = "";
  let setFilter = "all";
  let setSort = "recent";
  let ovSearchOpen = false;
  let detSearchOpen = false;
  let detMoreOpen = false;
  let detMoreOutside = null;
  let detMoreEsc = null;

  let overviewData = null;
  let detailData = null;
  let containerEl = null;
  let requestToken = 0;
  let activeController = null;

  function activeUid() {
    return getViewUid() ?? detailData?.uid ?? overviewData?.uid ?? "0";
  }

  function getRouteFragment() {
    if (!detailSetId) return "trophies";
    const params = new URLSearchParams();
    if (detailFilter && detailFilter !== "all") params.set("filter", detailFilter);
    if (detailSortExplicit && detailSort) params.set("sort", detailSort);
    if (detailGroup && detailGroup !== "all") params.set("group", detailGroup);
    const qs = params.toString();
    return `trophies/${encodeURIComponent(detailSetId)}${qs ? `?${qs}` : ""}`;
  }

  function filterAndSortSets(sets) {
    const q = setQuery.trim().toLowerCase();
    let list = (sets || []).filter((s) => {
      if (setFilter === "plat" && !s.platinum_earned) return false;
      if (setFilter === "chase" && (!s.has_platinum || s.platinum_earned)) return false;
      if (setFilter === "inprog" && (s.earned_count <= 0 || s.progress_pct >= 100)) return false;
      if (setFilter === "zero" && s.earned_count > 0) return false;
      if (q) {
        const hay = `${s.name || ""} ${s.title_id || ""} ${s.np_comm_id || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list = [...list].sort((a, b) => {
      if (setSort === "pct") {
        return (
          (b.progress_pct || 0) - (a.progress_pct || 0) ||
          (b.last_earned_at || 0) - (a.last_earned_at || 0)
        );
      }
      if (setSort === "name") {
        return (a.name || "").localeCompare(b.name || "");
      }
      return (
        (b.last_earned_at || 0) - (a.last_earned_at || 0) ||
        (b.earned_count || 0) - (a.earned_count || 0)
      );
    });
    return list;
  }

  function renderSetsRows() {
    if (!containerEl || !overviewData) return;
    const listMount = containerEl.querySelector("#trophies-sets-list");
    const countEl = containerEl.querySelector("#trophies-sets-count");
    const allSets = overviewData.sets || [];
    const filtered = filterAndSortSets(allSets);

    if (countEl) {
      countEl.textContent = t("trophies.sets_count", { count: filtered.length });
    }
    if (!listMount) return;

    if (!allSets.length) {
      listMount.innerHTML = `<div class="empty-state">${esc(t("trophies.sets_empty"))}</div>`;
      return;
    }
    if (!filtered.length) {
      listMount.innerHTML = `<div class="empty-state">${esc(t("trophies.sets_empty_filter"))}</div>`;
      return;
    }

    listMount.innerHTML = `<div class="trophy-sets-list">${filtered
      .map((s) => {
        const dlcCount = s.has_dlc ? Math.max(0, (s.groups || []).length - 1) : 0;
        return `
          <button type="button" class="trophy-set-row" data-open-set="${esc(s.np_comm_id)}">
            ${
              s.icon_url
                ? `<img class="trophy-set-icon" src="${esc(s.icon_url)}" alt="${esc(s.name)}" loading="lazy" />`
                : `<div class="trophy-set-icon"></div>`
            }
            <div style="min-width:0">
              <div class="trophy-set-title-row">
                <span class="trophy-set-name">${esc(s.name)}</span>
                ${
                  s.platform === "PS4"
                    ? `<span class="mini-pill">${esc(t("trophies.platform_ps4"))}</span>`
                    : ""
                }
                ${
                  dlcCount > 0
                    ? `<span class="mini-pill">${dlcCount} DLC</span>`
                    : ""
                }
                ${
                  s.platinum_earned
                    ? `<span class="mini-pill plat-done">${trophyGradeSvg("platinum", 13)} ${esc(t("trophies.plat_done"))}</span>`
                    : s.has_platinum && s.remaining_to_platinum > 0
                    ? `<span class="mini-pill plat-chase">${esc(t("trophies.plat_left", { n: s.remaining_to_platinum }))}</span>`
                    : ""
                }
              </div>
              <div style="font-size:12px;color:var(--text-dim);margin-top:3px">
                ${
                  s.has_dlc
                    ? `${esc(t("trophies.base_pct", { pct: s.base_progress_pct }))} · ${esc(t("trophies.all_pct", { pct: s.progress_pct }))} (${s.earned_count}/${s.total_count})`
                    : esc(
                        t("trophies.set_progress_line", {
                          earned: s.earned_count,
                          total: s.total_count,
                          pct: s.progress_pct,
                        })
                      )
                }
                ${
                  s.last_earned_at
                    ? esc(t("trophies.recent_suffix", { time: formatRelativeTime(s.last_earned_at) }))
                    : ""
                }
              </div>
              <div class="progress-bar-track" style="max-width:360px">
                <div class="progress-bar-fill" style="width:${s.progress_pct}%"></div>
              </div>
            </div>
            <div class="trophy-set-right">
              <div class="trophy-grades-row" style="gap:10px">
                <span class="grade-chip">${trophyGradeSvg("platinum", 15)} ${s.counts?.platinum?.earned || 0}</span>
                <span class="grade-chip">${trophyGradeSvg("gold", 15)} ${s.counts?.gold?.earned || 0}</span>
                <span class="grade-chip">${trophyGradeSvg("silver", 15)} ${s.counts?.silver?.earned || 0}</span>
                <span class="grade-chip">${trophyGradeSvg("bronze", 15)} ${s.counts?.bronze?.earned || 0}</span>
              </div>
            </div>
          </button>`;
      })
      .join("")}</div>`;

    listMount.querySelectorAll("[data-open-set]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openSet(btn.dataset.openSet);
      });
    });
  }

  function renderOverview(data) {
    overviewData = data;
    setHeroBackdrop("", true);

    const lv = data.level || { level: 1, tier: "bronze", progress_pct: 0, points: 0, points_into_level: 0, next_level_points: 60 };
    const tot = data.totals || { platinum: 0, gold: 0, silver: 0, bronze: 0, earned: 0, total: 0 };
    const allRecent = data.recent || [];
    const recentVisibleCount = recentExpanded ? Math.min(30, allRecent.length) : Math.min(12, allRecent.length);
    const recent = allRecent.slice(0, recentVisibleCount);
    const pinned = data.pinned_targets || [];
    const uid = activeUid();

    const r = 36;
    const c = 2 * Math.PI * r;
    const offset = c * (1 - (lv.progress_pct || 0) / 100);
    const remPoints = Math.max(0, (lv.next_level_points || 0) - (lv.points_into_level || 0));

    const tabs = [
      { id: "sets", label: t("trophies.sets_section"), count: (data.sets || []).length },
      ...(allRecent.length ? [{ id: "recent", label: t("trophies.recent_section"), count: allRecent.length }] : []),
      ...(pinned.length ? [{ id: "pinned", label: t("trophies.pinned_section"), count: pinned.length }] : []),
    ];
    if (!tabs.some((tb) => tb.id === overviewTab)) overviewTab = "sets";

    const sectionHtml =
      overviewTab === "pinned"
        ? `<section class="ed-section">
             <div class="pinned-targets-grid">
               ${pinned
                 .map((item) => {
                   const revSet = loadRevealedSet(uid, item.np_comm_id);
                   const isRev = !item.hidden || revSet.has(Number(item.trophy_id));
                   return `
                     <div class="pinned-target-card" role="button" tabindex="0" data-jump-set="${esc(item.np_comm_id)}" data-jump-trophy="${item.trophy_id}">
                       ${
                         isRev && item.icon_url
                           ? `<img src="${esc(item.icon_url)}" alt="" loading="lazy" />`
                           : `<div class="pinned-target-mask">${item.hidden ? uiIcons.lock : trophyGradeSvg(item.grade, 20)}</div>`
                       }
                       <div style="min-width:0;flex:1">
                         <div style="font-weight:700;font-size:13.5px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
                           isRev ? item.name : t("trophies.hidden_title")
                         )}</div>
                         <div style="font-size:12px;color:var(--text-dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
                           item.set_name
                         )}</div>
                       </div>
                       <button type="button" class="icon-btn icon-btn-sm" data-unpin-overview="${esc(item.np_comm_id)}::${item.trophy_id}" title="${esc(t("trophies.pinned_btn"))}">
                         ${uiIcons.close}
                       </button>
                     </div>`;
                 })
                 .join("")}
             </div>
           </section>`
        : overviewTab === "recent"
          ? `<section class="ed-section">
               <div class="recent-trophies-strip">
                 ${recent
                   .map(
                     (rItem) => `
                     <button type="button" class="recent-trophy-card" data-jump-set="${esc(rItem.np_comm_id)}" data-jump-trophy="${rItem.trophy_id}">
                       ${
                         rItem.icon_url
                           ? `<img src="${esc(rItem.icon_url)}" alt="${esc(rItem.name)}" loading="lazy" />`
                           : `<div style="width:44px;height:44px;display:grid;place-items:center">${trophyGradeSvg(rItem.grade, 22)}</div>`
                       }
                       <div style="min-width:0;flex:1">
                         <div style="font-weight:700;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
                           rItem.name
                         )}</div>
                         <div style="font-size:12px;color:var(--text-dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
                           rItem.set_name
                         )}</div>
                         <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px;display:flex;align-items:center;gap:6px">
                           ${trophyGradeSvg(rItem.grade, 13)}
                           <span>${esc(formatRelativeTime(rItem.earned_at))}</span>
                         </div>
                       </div>
                     </button>`
                   )
                   .join("")}
               </div>
               ${
                 allRecent.length > 12
                   ? `<div style="margin-top:12px">
                        <button type="button" class="link-subtle" id="btn-toggle-recent">${esc(
                          recentExpanded ? t("trophies.recent_less") : t("trophies.recent_more")
                        )}</button>
                      </div>`
                   : ""
               }
             </section>`
          : `<section class="ed-section">
               <div id="trophies-ps4-hint"></div>
               <div id="trophies-sets-list"></div>
             </section>`;

    containerEl.innerHTML = `
      <div class="ed-page">
        <div class="trophy-summary-band">
          <div class="level-ring-wrap">
            <div class="ring-box">
              <svg viewBox="0 0 86 86" width="86" height="86">
                <circle cx="43" cy="43" r="${r}" stroke="rgba(255,255,255,0.12)" stroke-width="5" fill="none"/>
                <circle cx="43" cy="43" r="${r}" stroke="var(--ps-glow)" stroke-width="5" fill="none"
                  stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round"/>
              </svg>
              <div class="ring-label">
                <div class="ring-level">${lv.level}</div>
                <div class="ring-pct">${lv.progress_pct}%</div>
              </div>
            </div>
            <div>
              <div style="font-size:11.5px;color:var(--text-muted);font-weight:700">${esc(
                t("trophies.level_label")
              )}</div>
              <div style="font-size:22px;font-weight:800;line-height:1.15">Lv.${lv.level}</div>
              <div style="font-size:12.5px;color:var(--text-dim);margin-top:2px">${esc(
                t("trophies.points_summary", {
                  earned: tot.earned || 0,
                  total: tot.total || 0,
                  points: lv.points || 0,
                })
              )}</div>
              <div style="font-size:11.5px;color:var(--text-muted);margin-top:2px">${esc(
                lv.level >= 999
                  ? t("trophies.max_level")
                  : t("trophies.next_level_hint", { rem: remPoints })
              )}</div>
            </div>
          </div>

          <div class="grade-totals-grid">
            ${GRADES.map(
              (g) => `
              <div class="grade-stat-box">
                ${trophyGradeSvg(g, 20)}
                <div>
                  <div class="grade-stat-val tabular-num">${tot[g] || 0}</div>
                  <div class="grade-stat-lbl">${esc(t(`trophies.grade_${g}`))}</div>
                </div>
              </div>`
            ).join("")}
          </div>
        </div>

        <div class="ed-sticky-head">
          <nav class="ed-tabs" role="tablist">
            ${tabs
              .map(
                (tb) => `
                <button type="button" role="tab" aria-selected="${overviewTab === tb.id ? "true" : "false"}"
                        class="ed-tab ${overviewTab === tb.id ? "active" : ""}" data-trophy-ov-tab="${tb.id}">
                  <span>${esc(tb.label)}</span>
                  <span class="ed-tab-num tabular-num">${tb.count}</span>
                </button>`
              )
              .join("")}
          </nav>
          ${overviewTab === "sets" ? `<div id="sets-action-mount"></div>` : ""}
        </div>

        ${sectionHtml}
      </div>`;

    containerEl.querySelectorAll("[data-trophy-ov-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.trophyOvTab || "sets";
        if (next === overviewTab) return;
        overviewTab = next;
        renderOverview(overviewData);
      });
    });

    containerEl.querySelectorAll("[data-jump-set]").forEach((el) => {
      const go = () => {
        const tid = Number(el.dataset.jumpTrophy || 0);
        openSet(el.dataset.jumpSet, { focusTrophyId: tid || null });
      };
      el.addEventListener("click", go);
      el.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          go();
        }
      });
    });

    containerEl.querySelectorAll("[data-unpin-overview]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const [npId, tIdRaw] = btn.dataset.unpinOverview.split("::");
        btn.disabled = true;
        try {
          await api.pinTrophy(npId, Number(tIdRaw), false);
          showToast(t("toast.unpinned"));
          await loadOverview({ notifyRoute: false });
        } catch (err) {
          btn.disabled = false;
          showToast(err.message);
        }
      });
    });

    containerEl.querySelector("#btn-toggle-recent")?.addEventListener("click", () => {
      recentExpanded = !recentExpanded;
      renderOverview(overviewData);
    });

    function renderSetsActionBar() {
      const mount = containerEl?.querySelector("#sets-action-mount");
      if (!mount) return;

      if (ovSearchOpen) {
        mount.innerHTML = `
          <div class="pv-action-bar is-searching">
            <div class="pv-search-inline-full">
              <span class="pv-search-ico">${uiIcons.search}</span>
              <input type="search" id="sets-search-input" class="pv-search-field"
                     value="${esc(setQuery)}" placeholder="${esc(t("trophies.search_sets"))}" enterkeyhint="search" />
              <button type="button" class="pv-icon-action" id="btn-sets-close-search" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
            </div>
          </div>`;
        const inp = mount.querySelector("#sets-search-input");
        inp?.addEventListener("input", (e) => {
          setQuery = e.target.value;
          renderSetsRows();
        });
        mount.querySelector("#btn-sets-close-search")?.addEventListener("click", () => {
          ovSearchOpen = false;
          setQuery = "";
          renderSetsActionBar();
          renderSetsRows();
        });
        inp?.focus();
        return;
      }

      const filterParts = [];
      if (setFilter !== "all") filterParts.push(t(`trophies.sfilter_${setFilter}`));
      if (setSort !== "recent") filterParts.push(t(`trophies.ssort_${setSort}`));
      const hasFilter = filterParts.length > 0;

      mount.innerHTML = `
        <div class="pv-action-bar">
          <div class="pv-action-left">
            <span class="pv-bar-count tabular-num" id="trophies-sets-count"></span>
            ${
              hasFilter
                ? `<button type="button" class="pv-active-tag" id="btn-sets-clear-filter">
                     <span>${esc(filterParts.join(" · "))}</span>
                     <span class="pv-active-tag-x" aria-hidden="true">×</span>
                   </button>`
                : ""
            }
          </div>
          <div class="pv-action-right">
            <div class="pv-search-desktop">
              <span class="pv-search-ico">${uiIcons.search}</span>
              <input type="search" id="sets-search-input" class="pv-search-field"
                     value="${esc(setQuery)}" placeholder="${esc(t("trophies.search_sets"))}" enterkeyhint="search" />
            </div>
            <button type="button" class="pv-icon-action pv-mobile-only ${setQuery ? "has-dot" : ""}" id="btn-sets-open-search" aria-label="${esc(t("trophies.search_sets"))}">
              ${uiIcons.search}
            </button>
            <button type="button" class="pv-filter-btn ${hasFilter ? "has-active" : ""}" id="btn-sets-open-filter">
              ${uiIcons.filter}
              <span>${esc(t("progress.filter_btn"))}</span>
              ${hasFilter ? `<span class="pv-active-dot" aria-hidden="true"></span>` : ""}
            </button>
          </div>
        </div>`;

      mount.querySelector("#sets-search-input")?.addEventListener("input", (e) => {
        setQuery = e.target.value;
        renderSetsRows();
      });
      mount.querySelector("#btn-sets-open-search")?.addEventListener("click", () => {
        ovSearchOpen = true;
        renderSetsActionBar();
      });
      mount.querySelector("#btn-sets-clear-filter")?.addEventListener("click", () => {
        setFilter = "all";
        setSort = "recent";
        renderSetsActionBar();
        renderSetsRows();
      });
      mount.querySelector("#btn-sets-open-filter")?.addEventListener("click", () => {
        openFilterSheet({
          title: t("progress.filter_title"),
          groups: [
            {
              key: "setFilter",
              label: t("progress.filter_status"),
              options: ["all", "chase", "plat", "inprog", "zero"].map((f) => ({
                id: f,
                label: t(`trophies.sfilter_${f}`),
              })),
            },
            {
              key: "setSort",
              label: t("trophies.ssort_recent"),
              options: ["recent", "pct", "name"].map((s) => ({
                id: s,
                label: t(`trophies.ssort_${s}`),
              })),
            },
          ],
          initial: { setFilter, setSort },
          defaults: { setFilter: "all", setSort: "recent" },
          onApply: (vals) => {
            setFilter = vals.setFilter || "all";
            setSort = vals.setSort || "recent";
            renderSetsActionBar();
            renderSetsRows();
          },
        });
      });
    }

    if (overviewTab === "sets") {
      renderSetsActionBar();
      renderSetsRows();

      const ps4Hint = containerEl.querySelector("#trophies-ps4-hint");
      if (ps4Hint) {
        const ps4 = overviewData.ps4_status || {};
        const showCard = (ps4.games || 0) > 0 && !ps4.sets;
        ps4Hint.innerHTML = showCard ? renderPs4SetupCard(ps4) : "";
        if (showCard) {
          ps4Hint.querySelector("#ps4setup-open")?.addEventListener("click", () => {
            void openPs4TrophySetup({
              onDone: ({ changed }) => {
                if (changed) void loadOverview();
              },
            });
          });
          ps4Hint.querySelector("#ps4setup-refresh")?.addEventListener("click", () => {
            void loadOverview();
          });
        }
      }
    }
  }

  function closeDetMoreMenu() {
    if (!detMoreOpen) return;
    detMoreOpen = false;
    if (detMoreOutside) {
      document.removeEventListener("click", detMoreOutside, true);
      detMoreOutside = null;
    }
    if (detMoreEsc) {
      document.removeEventListener("keydown", detMoreEsc, true);
      detMoreEsc = null;
    }
    containerEl?.querySelector("#tr-more-popover")?.remove();
    containerEl?.querySelector("#btn-tr-more")?.setAttribute("aria-expanded", "false");
  }

  function updateBulkRevealButton() {
    if (!containerEl || !detailData) return;
    const btn = containerEl.querySelector("#btn-bulk-reveal");
    if (!btn) return;
    const uid = activeUid();
    const revSet = loadRevealedSet(uid, detailSetId);
    const lockedHidden = (detailData.trophies || []).filter((x) => x.hidden && !x.earned);
    const anyUnrevealed = lockedHidden.some((x) => !revSet.has(Number(x.trophy_id)));
    btn.textContent = anyUnrevealed ? t("trophies.reveal_all") : t("trophies.hide_all");
  }

  function patchRowRevealInPlace(rowEl, item, revealed) {
    if (!rowEl || !detailData) return;
    const setName = detailData.set?.name || "";

    const oldIcon = rowEl.querySelector('[data-role="icon-slot"]');
    if (oldIcon) oldIcon.outerHTML = iconSlotHtml(item, revealed);

    const titleEl = rowEl.querySelector('[data-role="title-slot"]');
    if (titleEl) titleEl.textContent = revealed ? item.name : t("trophies.hidden_title");

    const detailEl = rowEl.querySelector('[data-role="detail-slot"]');
    if (detailEl) {
      if (revealed) {
        detailEl.innerHTML = esc(item.detail || "—");
      } else {
        detailEl.innerHTML = `<button type="button" class="tr-reveal-link" data-toggle-reveal="${item.trophy_id}">${uiIcons.eye} ${esc(
          t("trophies.hidden_reveal_btn")
        )}</button>`;
        detailEl.querySelector("[data-toggle-reveal]")?.addEventListener("click", () => toggleRevealFor(item.trophy_id));
      }
    }

    const progSlot = rowEl.querySelector('[data-role="prog-slot"]');
    if (progSlot) progSlot.outerHTML = progressBarSlotHtml(item, revealed);

    const toggleIcon = rowEl.querySelector('[data-role="reveal-icon"]');
    if (toggleIcon) {
      toggleIcon.innerHTML = revealed ? uiIcons.eyeOff : uiIcons.eye;
      toggleIcon.setAttribute("title", revealed ? t("trophies.hidden_hide_btn") : t("trophies.hidden_reveal_btn"));
      toggleIcon.setAttribute("aria-expanded", revealed ? "true" : "false");
    }

    const guideSlot = rowEl.querySelector('[data-role="guide-slot"]');
    if (guideSlot) guideSlot.outerHTML = guideSlotHtml(setName, item, revealed);
  }

  function toggleRevealFor(tid) {
    if (!detailData) return;
    const uid = activeUid();
    const s = detailData.set;
    const item = (detailData.trophies || []).find((x) => x.trophy_id === tid);
    if (!item) return;
    const nextSet = loadRevealedSet(uid, s.np_comm_id);
    const nextRev = !nextSet.has(tid);
    if (nextRev) nextSet.add(tid);
    else nextSet.delete(tid);
    saveRevealedSet(uid, s.np_comm_id, nextSet);
    const rowEl = containerEl?.querySelector(`.trophy-row[data-trophy-id="${tid}"]`);
    if (rowEl) patchRowRevealInPlace(rowEl, item, nextRev);
    updateBulkRevealButton();
  }

  function renderDetailList() {
    if (!containerEl || !detailData) return;
    const mountEl = containerEl.querySelector("#detail-list-mount");
    const countEl = containerEl.querySelector("#detail-result-count");
    if (!mountEl) return;

    const uid = activeUid();
    const s = detailData.set;
    const revSet = loadRevealedSet(uid, s.np_comm_id);
    const groupsById = new Map((s.groups || []).map((g) => [g.id, g]));
    const q = detailQuery.trim().toLowerCase();

    const items = (detailData.trophies || []).filter((item) => {
      if (detailGrade && item.grade !== detailGrade) return false;
      if (q) {
        const rev = isTrophyRevealed(item, revSet);
        if (!rev) return false;
        const hay = `${item.name || ""} ${item.detail || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (countEl) {
      countEl.textContent = `${items.length} / ${s.total_count}`;
    }

    if (!items.length) {
      mountEl.innerHTML = `<div class="pv-empty-block"><p>${esc(t("trophies.empty_items"))}</p></div>`;
      updateBulkRevealButton();
      return;
    }

    mountEl.innerHTML = `<div class="trophy-list">${items
      .map((item) => {
        const rev = isTrophyRevealed(item, revSet);
        const grp = groupsById.get(item.group_id);
        const dlcTag =
          s.has_dlc && detailGroup === "all" && item.group_id !== "0000" && grp?.name
            ? `<span class="tr-dlc-tag">${esc(grp.name)}</span>`
            : "";
        const moments = item.matched_media || [];
        return `
          <div class="trophy-row tr-clean-row ${item.earned ? "earned" : "locked"} ${
            focusTrophyId === item.trophy_id ? "is-focused" : ""
          }" data-trophy-id="${item.trophy_id}">
            ${iconSlotHtml(item, rev)}

            <div class="tr-main">
              <div class="tr-head">
                <div class="tr-title-wrap">
                  <strong class="tr-title" data-role="title-slot">${esc(rev ? item.name : t("trophies.hidden_title"))}</strong>
                  <span class="tr-grade">${trophyGradeSvg(item.grade, 15)}</span>
                  ${dlcTag}
                </div>
                <div class="tr-actions">
                  ${
                    item.hidden && !item.earned
                      ? `<button type="button" class="tr-icon-act" data-role="reveal-icon" data-toggle-reveal="${item.trophy_id}"
                                 aria-expanded="${rev ? "true" : "false"}"
                                 title="${esc(rev ? t("trophies.hidden_hide_btn") : t("trophies.hidden_reveal_btn"))}">
                           ${rev ? uiIcons.eyeOff : uiIcons.eye}
                         </button>`
                      : ""
                  }
                  ${
                    !item.earned
                      ? `<button type="button" class="tr-icon-act ${item.pinned ? "active" : ""}" data-pin-trophy="${item.trophy_id}"
                                 aria-pressed="${item.pinned ? "true" : "false"}"
                                 title="${esc(item.pinned ? t("trophies.pinned_btn") : t("trophies.pin_btn"))}">
                           ${uiIcons.pin(Boolean(item.pinned))}
                         </button>`
                      : ""
                  }
                  ${guideSlotHtml(s.name, item, rev)}
                </div>
              </div>

              <div class="tr-desc" data-role="detail-slot">
                ${
                  rev
                    ? esc(item.detail || "—")
                    : `<button type="button" class="tr-reveal-link" data-toggle-reveal="${item.trophy_id}">${uiIcons.eye} ${esc(
                        t("trophies.hidden_reveal_btn")
                      )}</button>`
                }
              </div>

              ${progressBarSlotHtml(item, rev)}

              ${
                item.earned
                  ? `<div class="tr-earned-line tabular-num">
                       <span class="tr-earned-ok">${uiIcons.check} ${esc(t("trophies.earned_badge"))}</span>
                       ${item.earned_at ? `<span class="pv-sep" aria-hidden="true">·</span><span>${esc(formatDateTime(item.earned_at))}</span>` : ""}
                     </div>`
                  : ""
              }

              ${
                rev && moments.length > 0
                  ? `<div class="trophy-moments-row">
                       ${moments
                         .map((m, mIdx) => {
                           const isClip = m.kind === "video" || m.moment_kind === "unlock_clip";
                           const thumb = m.thumb_url || (m.kind === "screenshot" ? m.file_url : "");
                           return `
                             <button
                               type="button"
                               class="moment-chip"
                               data-moment-trophy="${item.trophy_id}"
                               data-moment-idx="${mIdx}"
                             >
                               ${
                                 thumb
                                   ? `<img src="${esc(thumb)}" alt="" loading="lazy" />`
                                   : `<span class="moment-chip-icon">${isClip ? uiIcons.film : uiIcons.camera}</span>`
                               }
                               <span>${esc(isClip ? t("trophies.moment_clip") : t("trophies.moment_shot"))}</span>
                             </button>`;
                         })
                         .join("")}
                     </div>`
                  : ""
              }
            </div>
          </div>`;
      })
      .join("")}</div>`;

    updateBulkRevealButton();

    mountEl.querySelectorAll("[data-toggle-reveal]").forEach((btn) => {
      btn.addEventListener("click", () => toggleRevealFor(Number(btn.dataset.toggleReveal)));
    });

    mountEl.querySelectorAll("[data-pin-trophy]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const tid = Number(btn.dataset.pinTrophy);
        const item = (detailData.trophies || []).find((x) => x.trophy_id === tid);
        if (!item) return;
        btn.disabled = true;
        const nextPinned = !item.pinned;
        try {
          await api.pinTrophy(s.np_comm_id, tid, nextPinned);
          item.pinned = nextPinned;
          showToast(nextPinned ? t("toast.pinned") : t("toast.unpinned"));
          const keepScroll = window.scrollY;
          renderDetailList();
          window.scrollTo({ top: keepScroll, behavior: "instant" });
        } catch (err) {
          btn.disabled = false;
          showToast(err.message);
        }
      });
    });

    mountEl.querySelectorAll("[data-moment-trophy]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tid = Number(btn.dataset.momentTrophy);
        const mIdx = Number(btn.dataset.momentIdx || 0);
        const item = (detailData.trophies || []).find((x) => x.trophy_id === tid);
        if (!item || !item.matched_media?.length) return;
        openLightbox(item.matched_media, mIdx, {
          consoleOnline: Boolean(getStatusData?.()?.online),
          onMutated: () => refresh(),
        });
      });
    });

    if (focusTrophyId !== null) {
      const targetRow = mountEl.querySelector(`.trophy-row[data-trophy-id="${focusTrophyId}"]`);
      if (targetRow) {
        requestAnimationFrame(() => {
          targetRow.scrollIntoView({ behavior: "smooth", block: "center" });
        });
        setTimeout(() => targetRow.classList.remove("is-focused"), 2600);
      }
      focusTrophyId = null;
    }
  }

  function renderDetail(data) {
    closeDetMoreMenu();
    detailData = data;
    const s = data.set;
    const lockedHiddenCount = (data.trophies || []).filter((x) => x.hidden && !x.earned).length;
    setHeroBackdrop("", false);

    function renderDetMorePopover() {
      const anchor = containerEl?.querySelector("#tr-more-anchor");
      const btn = containerEl?.querySelector("#btn-tr-more");
      if (!anchor) return;
      anchor.querySelector("#tr-more-popover")?.remove();
      if (!detMoreOpen) {
        btn?.setAttribute("aria-expanded", "false");
        return;
      }
      const uid = activeUid();
      const revSet = loadRevealedSet(uid, s.np_comm_id);
      const lockedHidden = (detailData.trophies || []).filter((x) => x.hidden && !x.earned);
      const anyUnrevealed = lockedHidden.some((x) => !revSet.has(Number(x.trophy_id)));

      const pop = document.createElement("div");
      pop.id = "tr-more-popover";
      pop.className = "pv-more-popover";
      pop.setAttribute("role", "menu");
      pop.innerHTML = `
        <div class="pv-more-sec">
          ${
            s.title_id
              ? `<button type="button" class="pv-save-pop-item" id="btn-goto-progress">
                   <span class="pv-save-pop-title">${esc(t("games.view_progress"))}</span>
                 </button>
                 <button type="button" class="pv-save-pop-item" id="btn-goto-game">
                   <span class="pv-save-pop-title">${esc(t("trophies.goto_game"))}</span>
                 </button>`
              : ""
          }
          ${
            s.title_id && s.media_count > 0
              ? `<button type="button" class="pv-save-pop-item" id="btn-goto-media">
                   <span class="pv-save-pop-title">${esc(t("trophies.goto_media", { count: s.media_count }))}</span>
                 </button>`
              : ""
          }
          ${
            lockedHiddenCount > 0
              ? `<button type="button" class="pv-save-pop-item" id="btn-bulk-reveal">
                   <span class="pv-save-pop-title">${esc(anyUnrevealed ? t("trophies.reveal_all") : t("trophies.hide_all"))}</span>
                 </button>`
              : ""
          }
        </div>`;
      anchor.appendChild(pop);
      btn?.setAttribute("aria-expanded", "true");

      if (detMoreOutside) document.removeEventListener("click", detMoreOutside, true);
      if (detMoreEsc) document.removeEventListener("keydown", detMoreEsc, true);
      detMoreOutside = (ev) => {
        if (!anchor.contains(ev.target)) closeDetMoreMenu();
      };
      detMoreEsc = (ev) => {
        if (ev.key === "Escape") {
          ev.preventDefault();
          closeDetMoreMenu();
        }
      };
      document.addEventListener("click", detMoreOutside, true);
      document.addEventListener("keydown", detMoreEsc, true);

      pop.querySelector("#btn-goto-progress")?.addEventListener("click", () => {
        closeDetMoreMenu();
        if (s.title_id) navigateToProgress?.(s.title_id);
      });
      pop.querySelector("#btn-goto-game")?.addEventListener("click", () => {
        closeDetMoreMenu();
        if (s.title_id) navigateToGame?.(s.title_id);
      });
      pop.querySelector("#btn-goto-media")?.addEventListener("click", () => {
        closeDetMoreMenu();
        if (s.title_id) navigateToMedia?.(s.title_id);
      });
      pop.querySelector("#btn-bulk-reveal")?.addEventListener("click", () => {
        const curSet = loadRevealedSet(uid, s.np_comm_id);
        const revealAll = lockedHidden.some((x) => !curSet.has(Number(x.trophy_id)));
        for (const item of lockedHidden) {
          if (revealAll) curSet.add(Number(item.trophy_id));
          else curSet.delete(Number(item.trophy_id));
        }
        saveRevealedSet(uid, s.np_comm_id, curSet);
        const listMount = containerEl.querySelector("#detail-list-mount");
        if (listMount) {
          for (const item of lockedHidden) {
            const rowEl = listMount.querySelector(`.trophy-row[data-trophy-id="${item.trophy_id}"]`);
            if (rowEl) patchRowRevealInPlace(rowEl, item, revealAll);
          }
        }
        closeDetMoreMenu();
      });
    }

    function renderDetailActionBar() {
      const mount = containerEl?.querySelector("#detail-action-mount");
      if (!mount) return;

      if (detSearchOpen) {
        mount.innerHTML = `
          <div class="pv-action-bar is-searching">
            <div class="pv-search-inline-full">
              <span class="pv-search-ico">${uiIcons.search}</span>
              <input type="search" id="detail-search-input" class="pv-search-field"
                     value="${esc(detailQuery)}" placeholder="${esc(t("trophies.search_items"))}" enterkeyhint="search" />
              <button type="button" class="pv-icon-action" id="btn-det-close-search" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
            </div>
          </div>`;
        const inp = mount.querySelector("#detail-search-input");
        inp?.addEventListener("input", (e) => {
          detailQuery = e.target.value;
          renderDetailList();
        });
        mount.querySelector("#btn-det-close-search")?.addEventListener("click", () => {
          detSearchOpen = false;
          detailQuery = "";
          renderDetailActionBar();
          renderDetailList();
        });
        inp?.focus();
        return;
      }

      const filterParts = [];
      if (detailFilter !== "all") filterParts.push(t(`trophies.filter_${detailFilter}`));
      if (detailGrade) filterParts.push(t(`trophies.grade_${detailGrade}`));
      if (detailSortExplicit && detailSort !== "locked_first") filterParts.push(t(`trophies.sort_${detailSort}`));
      const hasFilter = filterParts.length > 0;

      mount.innerHTML = `
        <div class="pv-action-bar">
          <div class="pv-action-left">
            <span class="pv-bar-count tabular-num" id="detail-result-count"></span>
            ${
              hasFilter
                ? `<button type="button" class="pv-active-tag" id="btn-det-clear-filter">
                     <span>${esc(filterParts.join(" · "))}</span>
                     <span class="pv-active-tag-x" aria-hidden="true">×</span>
                   </button>`
                : ""
            }
          </div>
          <div class="pv-action-right">
            <div class="pv-search-desktop">
              <span class="pv-search-ico">${uiIcons.search}</span>
              <input type="search" id="detail-search-input" class="pv-search-field"
                     value="${esc(detailQuery)}" placeholder="${esc(t("trophies.search_items"))}" enterkeyhint="search" />
            </div>
            <button type="button" class="pv-icon-action pv-mobile-only ${detailQuery ? "has-dot" : ""}" id="btn-det-open-search" aria-label="${esc(t("trophies.search_items"))}">
              ${uiIcons.search}
            </button>
            <button type="button" class="pv-filter-btn ${hasFilter ? "has-active" : ""}" id="btn-det-open-filter">
              ${uiIcons.filter}
              <span>${esc(t("progress.filter_btn"))}</span>
              ${hasFilter ? `<span class="pv-active-dot" aria-hidden="true"></span>` : ""}
            </button>
          </div>
        </div>`;

      mount.querySelector("#detail-search-input")?.addEventListener("input", (e) => {
        detailQuery = e.target.value;
        renderDetailList();
      });
      mount.querySelector("#btn-det-open-search")?.addEventListener("click", () => {
        detSearchOpen = true;
        renderDetailActionBar();
      });
      mount.querySelector("#btn-det-clear-filter")?.addEventListener("click", () => {
        const needReload = detailFilter !== "all" || detailSort !== "locked_first";
        detailFilter = "all";
        detailGrade = "";
        detailSort = "locked_first";
        detailSortExplicit = false;
        if (needReload) {
          loadDetail({ notifyRoute: true });
        } else {
          renderDetailActionBar();
          renderDetailList();
        }
      });
      mount.querySelector("#btn-det-open-filter")?.addEventListener("click", () => {
        openFilterSheet({
          title: t("progress.filter_title"),
          groups: [
            {
              key: "filter",
              label: t("progress.filter_status"),
              options: ["all", "locked", "earned", "hidden", "pinned"].map((f) => ({
                id: f,
                label: t(`trophies.filter_${f}`),
                meta: f === "pinned" && s.pinned_count > 0 ? String(s.pinned_count) : "",
              })),
            },
            {
              key: "grade",
              label: t("trophies.sort_grade"),
              options: [
                { id: "", label: t("trophies.filter_all") },
                ...GRADES.map((g) => ({
                  id: g,
                  label: t(`trophies.grade_${g}`),
                  meta: `${s.counts?.[g]?.earned || 0}/${s.counts?.[g]?.total || 0}`,
                })),
              ],
            },
            {
              key: "sort",
              label: t("trophies.sort_locked_first"),
              options: ["locked_first", "default", "earned", "grade"].map((so) => ({
                id: so,
                label: t(`trophies.sort_${so}`),
              })),
            },
          ],
          initial: { filter: detailFilter, grade: detailGrade, sort: detailSort },
          defaults: { filter: "all", grade: "", sort: "locked_first" },
          onApply: (vals) => {
            const needReload = vals.filter !== detailFilter || vals.sort !== detailSort;
            detailFilter = vals.filter || "all";
            detailGrade = vals.grade || "";
            detailSort = vals.sort || "locked_first";
            detailSortExplicit = detailSort !== "locked_first";
            if (needReload) {
              loadDetail({ notifyRoute: true });
            } else {
              renderDetailActionBar();
              renderDetailList();
            }
          },
        });
      });
    }

    const hasMoreActions = Boolean(s.title_id || lockedHiddenCount > 0);
    containerEl.innerHTML = `
      <div class="ed-page tr-detail-page">
        <div class="ed-sticky-head">
          <div class="pv-nav-bar">
            <button type="button" class="pv-back-link" id="btn-trophies-back" aria-label="${esc(t("trophies.back_list"))}">
              ${uiIcons.back}
              <span class="pv-back-text">${esc(t("trophies.back_list"))}</span>
            </button>
            <div class="pv-nav-center tr-det-title-group">
              ${s.platform === "PS4" ? `<span class="mini-pill">${esc(t("trophies.platform_ps4"))}</span>` : ""}
              <span class="pv-nav-game-title">${esc(s.name)}</span>
              <span class="tr-det-pct tabular-num">${s.progress_pct}% · ${s.earned_count}/${s.total_count}</span>
            </div>
            ${
              hasMoreActions
                ? `<div class="pv-more-anchor" id="tr-more-anchor">
                     <button type="button" class="pv-icon-action" id="btn-tr-more" aria-label="${esc(t("progress.more_menu"))}" aria-expanded="false">
                       ${uiIcons.more}
                     </button>
                   </div>`
                : ""
            }
          </div>

          <div class="pv-line-track tr-det-bar">
            <div class="pv-line-fill" style="width:${s.progress_pct}%"></div>
          </div>

          ${
            s.has_dlc && Array.isArray(s.groups) && s.groups.length > 1
              ? `<nav class="ed-tabs" role="tablist" aria-label="Trophy Groups">
                   <button type="button" class="ed-tab ${detailGroup === "all" ? "active" : ""}" data-group="all" role="tab" aria-selected="${detailGroup === "all" ? "true" : "false"}">
                     <span>${esc(t("trophies.group_all"))}</span>
                     <span class="ed-tab-num tabular-num">${s.progress_pct}%</span>
                   </button>
                   ${s.groups
                     .map(
                       (grp) => `
                       <button type="button" class="ed-tab ${detailGroup === grp.id ? "active" : ""}" data-group="${esc(grp.id)}" role="tab" aria-selected="${detailGroup === grp.id ? "true" : "false"}">
                         <span>${esc(grp.is_base ? t("trophies.group_base") : grp.name || grp.id)}</span>
                         <span class="ed-tab-num tabular-num">${grp.earned_count}/${grp.total_count}</span>
                       </button>`
                     )
                     .join("")}
                 </nav>`
              : ""
          }

          <div id="detail-action-mount"></div>
        </div>
        <div id="detail-list-mount"></div>
      </div>`;

    containerEl.querySelector("#btn-trophies-back")?.addEventListener("click", () => {
      closeDetMoreMenu();
      detailSetId = null;
      detailData = null;
      detailGrade = "";
      detailQuery = "";
      detailFilter = "all";
      detailGroup = "all";
      detSearchOpen = false;
      detailSortExplicit = false;
      loadOverview({ notifyRoute: true });
    });

    containerEl.querySelector("#btn-tr-more")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (detMoreOpen) closeDetMoreMenu();
      else {
        detMoreOpen = true;
        renderDetMorePopover();
      }
    });

    containerEl.querySelectorAll("[data-group]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextGrp = btn.dataset.group;
        if (nextGrp === detailGroup) return;
        detailGroup = nextGrp;
        loadDetail({ notifyRoute: true });
      });
    });

    renderDetailActionBar();
    renderDetailList();
  }

  async function loadOverview({ notifyRoute = false } = {}) {
    activeController?.abort();
    activeController = new AbortController();
    const myToken = ++requestToken;

    let data;
    try {
      data = await api.getTrophies({ signal: activeController.signal });
    } catch (err) {
      if (err?.name === "AbortError") return;
      throw err;
    }
    if (myToken !== requestToken || !containerEl) return;

    renderOverview(data);
    if (notifyRoute) onRouteChange?.(getRouteFragment());
  }

  async function loadDetail({ notifyRoute = false } = {}) {
    activeController?.abort();
    activeController = new AbortController();
    const myToken = ++requestToken;

    // Pick smart initial sort when not explicitly specified by user/URL
    let reqSort = detailSort;
    if (!detailSortExplicit && overviewData?.sets) {
      const meta = overviewData.sets.find((x) => x.np_comm_id === detailSetId);
      if (meta) {
        reqSort = meta.platinum_earned || meta.progress_pct >= 100 ? "default" : "locked_first";
        detailSort = reqSort;
      }
    }

    let data;
    try {
      data = await api.getTrophySet(detailSetId, detailFilter, reqSort, detailGroup, {
        signal: activeController.signal,
      });
    } catch (err) {
      if (err?.name === "AbortError") return;
      throw err;
    }
    if (myToken !== requestToken || !containerEl) return;

    if (!detailSortExplicit) {
      const s = data.set;
      const smartDefault = s.platinum_earned || s.progress_pct >= 100 ? "default" : "locked_first";
      if (smartDefault !== reqSort && detailFilter === "all") {
        // Re-sort once only if overview hadn't loaded before entering directly via deep link
        detailSort = smartDefault;
        try {
          data = await api.getTrophySet(detailSetId, detailFilter, detailSort, detailGroup, {
            signal: activeController.signal,
          });
        } catch (err) {
          if (err?.name === "AbortError") return;
          throw err;
        }
        if (myToken !== requestToken || !containerEl) return;
      }
    }

    renderDetail(data);
    if (notifyRoute) onRouteChange?.(getRouteFragment());
  }

  async function openSet(npCommId, opts = {}) {
    detailSetId = npCommId;
    detailFilter = opts.filter || "all";
    if (opts.sort) {
      detailSort = opts.sort;
      detailSortExplicit = true;
    } else {
      detailSortExplicit = false;
    }
    detailGroup = opts.group || "all";
    detailGrade = "";
    detailQuery = "";
    focusTrophyId = opts.focusTrophyId || null;
    await loadDetail({ notifyRoute: opts.notifyRoute !== false });
  }

  async function mount(container, opts = {}) {
    containerEl = container;
    if (opts.setId) {
      await openSet(opts.setId, {
        filter: opts.filter,
        sort: opts.sort,
        group: opts.group,
        focusTrophyId: opts.focusTrophyId,
        notifyRoute: opts.notifyRoute ?? false,
      });
    } else {
      if (opts.setId === null) detailSetId = null;
      if (detailSetId) {
        await loadDetail({ notifyRoute: false });
      } else {
        await loadOverview({ notifyRoute: opts.notifyRoute ?? false });
      }
    }
  }

  async function refresh() {
    if (!containerEl) return;
    if (detailSetId) {
      await loadDetail({ notifyRoute: false });
    } else {
      await loadOverview({ notifyRoute: false });
    }
  }

  return { mount, refresh, getRouteFragment };
}
