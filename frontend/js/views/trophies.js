/** Trophies tab: PS5 level, pinned chase targets, recent feed, DLC groups, in-place spoiler reveal & unlock moments. */

import { api, getViewUid } from "../api.js";
import { trophyGradeSvg, uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { esc, formatDateTime, formatRelativeTime, showToast } from "../utils.js";
import { openLightbox } from "../components/lightbox.js";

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
      class="trophy-row-action-link"
      data-role="guide-slot"
      href="${esc(guideSearchUrl(setName, item.name))}"
      target="_blank"
      rel="noopener noreferrer"
    >
      ${uiIcons.external}
      <span>${esc(t("trophies.guide_btn"))}</span>
    </a>`;
}

export function createTrophiesView({
  setHeroBackdrop,
  navigateToGame,
  navigateToMedia,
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

  let recentExpanded = false;
  let setQuery = "";
  let setFilter = "all";
  let setSort = "recent";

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

    containerEl.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:24px">
        <div class="glass-panel" style="display:flex;align-items:center;justify-content:space-between;flex-wrap:wrap;gap:22px">
          <div class="level-ring-wrap">
            <div class="ring-box">
              <svg viewBox="0 0 86 86" width="86" height="86">
                <circle cx="43" cy="43" r="${r}" stroke="rgba(255,255,255,0.12)" stroke-width="6" fill="none"/>
                <circle cx="43" cy="43" r="${r}" stroke="var(--ps-glow)" stroke-width="6" fill="none"
                  stroke-dasharray="${c.toFixed(1)}" stroke-dashoffset="${offset.toFixed(1)}" stroke-linecap="round"/>
              </svg>
              <div class="ring-label">
                <div class="ring-level">${lv.level}</div>
                <div class="ring-pct">${lv.progress_pct}%</div>
              </div>
            </div>
            <div>
              <div style="font-size:12px;color:var(--text-dim);letter-spacing:0.06em;text-transform:uppercase">${esc(
                t("trophies.level_label")
              )}</div>
              <div style="font-size:24px;font-weight:800">Lv.${lv.level}</div>
              <div style="font-size:13px;color:var(--text-dim)">${esc(
                t("trophies.points_summary", {
                  earned: tot.earned || 0,
                  total: tot.total || 0,
                  points: lv.points || 0,
                })
              )}</div>
              <div style="font-size:12px;color:var(--text-muted);margin-top:2px">${esc(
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
                ${trophyGradeSvg(g, 24)}
                <div>
                  <div class="grade-stat-val">${tot[g] || 0}</div>
                  <div class="grade-stat-lbl">${esc(t(`trophies.grade_${g}`))}</div>
                </div>
              </div>`
            ).join("")}
          </div>
        </div>

        ${
          pinned.length > 0
            ? `<section>
                 <div class="section-head-line">
                   <h3 class="section-title" style="font-size:18px;display:inline-flex;align-items:center;gap:7px">
                     ${uiIcons.pin(true)} ${esc(t("trophies.pinned_section"))}
                   </h3>
                 </div>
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
                             <div style="font-weight:700;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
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
            : ""
        }

        ${
          recent.length > 0
            ? `<section>
                 <div class="section-head-line">
                   <h3 class="section-title" style="font-size:18px">${esc(t("trophies.recent_section"))}</h3>
                   ${
                     allRecent.length > 12
                       ? `<button type="button" class="link-subtle" id="btn-toggle-recent">${esc(
                           recentExpanded ? t("trophies.recent_less") : t("trophies.recent_more")
                         )}</button>`
                       : ""
                   }
                 </div>
                 <div class="recent-trophies-strip">
                   ${recent
                     .map(
                       (rItem) => `
                       <button type="button" class="recent-trophy-card" data-jump-set="${esc(rItem.np_comm_id)}" data-jump-trophy="${rItem.trophy_id}">
                         ${
                           rItem.icon_url
                             ? `<img src="${esc(rItem.icon_url)}" alt="${esc(rItem.name)}" loading="lazy" />`
                             : `<div style="width:48px;height:48px;display:grid;place-items:center">${trophyGradeSvg(rItem.grade, 24)}</div>`
                         }
                         <div style="min-width:0;flex:1">
                           <div style="font-weight:700;font-size:14px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
                             rItem.name
                           )}</div>
                           <div style="font-size:12px;color:var(--text-dim);white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
                             rItem.set_name
                           )}</div>
                           <div style="font-size:11px;color:var(--text-muted);margin-top:2px;display:flex;align-items:center;gap:6px">
                             ${trophyGradeSvg(rItem.grade, 13)}
                             <span>${esc(formatRelativeTime(rItem.earned_at))}</span>
                           </div>
                         </div>
                       </button>`
                     )
                     .join("")}
                 </div>
               </section>`
            : ""
        }

        <section>
          <div class="library-header" style="margin-bottom:12px">
            <h3 class="section-title" style="font-size:18px">${esc(t("trophies.sets_section"))}</h3>
            <span class="section-sub" id="trophies-sets-count"></span>
          </div>

          <div class="view-toolbar">
            <div class="search-field">
              <span class="search-field-icon">${uiIcons.search}</span>
              <input
                type="search"
                class="glass-input search-input"
                id="sets-search-input"
                value="${esc(setQuery)}"
                placeholder="${esc(t("trophies.search_sets"))}"
              />
            </div>
            <div class="filter-pills">
              ${["all", "chase", "plat", "inprog", "zero"]
                .map(
                  (f) =>
                    `<button type="button" class="filter-pill ${setFilter === f ? "active" : ""}" data-set-filter="${f}">${esc(
                      t(`trophies.sfilter_${f}`)
                    )}</button>`
                )
                .join("")}
            </div>
            <select class="glass-select toolbar-select" id="sets-sort-select" aria-label="Sort sets">
              ${["recent", "pct", "name"]
                .map(
                  (s) =>
                    `<option value="${s}" ${setSort === s ? "selected" : ""}>${esc(
                      t(`trophies.ssort_${s}`)
                    )}</option>`
                )
                .join("")}
            </select>
          </div>

          <div id="trophies-sets-list"></div>
        </section>
      </div>`;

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

    containerEl.querySelector("#sets-search-input")?.addEventListener("input", (e) => {
      setQuery = e.target.value;
      renderSetsRows();
    });

    containerEl.querySelectorAll("[data-set-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        setFilter = btn.dataset.setFilter;
        containerEl.querySelectorAll("[data-set-filter]").forEach((b) => {
          b.classList.toggle("active", b.dataset.setFilter === setFilter);
        });
        renderSetsRows();
      });
    });

    containerEl.querySelector("#sets-sort-select")?.addEventListener("change", (e) => {
      setSort = e.target.value;
      renderSetsRows();
    });

    renderSetsRows();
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
    if (oldIcon) {
      oldIcon.outerHTML = iconSlotHtml(item, revealed);
    }

    const titleEl = rowEl.querySelector('[data-role="title-slot"]');
    if (titleEl) {
      titleEl.textContent = revealed ? item.name : t("trophies.hidden_title");
    }

    const detailEl = rowEl.querySelector('[data-role="detail-slot"]');
    if (detailEl) {
      if (revealed) {
        const desc = item.detail || "—";
        const targetHtml = item.target_value
          ? ` <span class="trophy-target-chip">${esc(item.target_value)}</span>`
          : "";
        detailEl.innerHTML = `${esc(desc)}${targetHtml}`;
      } else {
        detailEl.textContent = t("trophies.hidden_reveal_btn");
      }
    }

    const toggleBtn = rowEl.querySelector("[data-toggle-reveal]");
    if (toggleBtn) {
      toggleBtn.innerHTML = `${revealed ? uiIcons.eyeOff : uiIcons.eye} <span>${esc(
        revealed ? t("trophies.hidden_hide_btn") : t("trophies.hidden_reveal_btn")
      )}</span>`;
      toggleBtn.setAttribute("aria-expanded", revealed ? "true" : "false");
    }

    const guideSlot = rowEl.querySelector('[data-role="guide-slot"]');
    if (guideSlot) {
      guideSlot.outerHTML = guideSlotHtml(setName, item, revealed);
    }
  }

  function renderDetailList() {
    if (!containerEl || !detailData) return;
    const mountEl = containerEl.querySelector("#detail-list-mount");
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
        if (!rev) return false; // Never leak unrevealed spoilers via search hits
        const hay = `${item.name || ""} ${item.detail || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    if (!items.length) {
      mountEl.innerHTML = `<div class="empty-state">${esc(t("trophies.empty_items"))}</div>`;
      updateBulkRevealButton();
      return;
    }

    mountEl.innerHTML = `<div class="trophy-list">${items
      .map((item) => {
        const rev = isTrophyRevealed(item, revSet);
        const grp = groupsById.get(item.group_id);
        const dlcPill =
          s.has_dlc && detailGroup === "all" && item.group_id !== "0000" && grp?.name
            ? `<span class="mini-pill">${esc(grp.name)}</span>`
            : "";
        const moments = item.matched_media || [];
        return `
          <div class="trophy-row ${item.earned ? "earned" : "locked"} ${
            focusTrophyId === item.trophy_id ? "is-focused" : ""
          }" data-trophy-id="${item.trophy_id}">
            ${iconSlotHtml(item, rev)}

            <div style="min-width:0">
              <div class="trophy-row-title">
                <span data-role="title-slot">${esc(rev ? item.name : t("trophies.hidden_title"))}</span>
                ${trophyGradeSvg(item.grade, 16)}
                ${dlcPill}
                ${
                  !item.earned && item.pinned
                    ? `<span class="mini-pill pin-tag">${uiIcons.pin(true)}</span>`
                    : ""
                }
              </div>

              <div class="trophy-row-detail" data-role="detail-slot">
                ${
                  rev
                    ? `${esc(item.detail || "—")}${
                        item.target_value
                          ? ` <span class="trophy-target-chip">${esc(item.target_value)}</span>`
                          : ""
                      }`
                    : esc(t("trophies.hidden_reveal_btn"))
                }
              </div>

              <div class="trophy-row-actions">
                ${
                  item.hidden && !item.earned
                    ? `<button
                         type="button"
                         class="trophy-row-action-btn"
                         data-toggle-reveal="${item.trophy_id}"
                         aria-expanded="${rev ? "true" : "false"}"
                       >
                         ${rev ? uiIcons.eyeOff : uiIcons.eye}
                         <span>${esc(rev ? t("trophies.hidden_hide_btn") : t("trophies.hidden_reveal_btn"))}</span>
                       </button>`
                    : ""
                }
                ${
                  !item.earned
                    ? `<button
                         type="button"
                         class="trophy-row-action-btn ${item.pinned ? "active" : ""}"
                         data-pin-trophy="${item.trophy_id}"
                         aria-pressed="${item.pinned ? "true" : "false"}"
                       >
                         ${uiIcons.pin(Boolean(item.pinned))}
                         <span>${esc(item.pinned ? t("trophies.pinned_btn") : t("trophies.pin_btn"))}</span>
                       </button>`
                    : ""
                }
                ${guideSlotHtml(s.name, item, rev)}
              </div>

              ${
                moments.length > 0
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

            <div class="trophy-row-right">
              <span class="pill ${item.earned ? "installed" : "archived"}">
                ${esc(item.earned ? t("trophies.earned_badge") : t("trophies.locked_badge"))}
              </span>
              ${
                item.earned && item.earned_at
                  ? `<div style="margin-top:6px">${esc(formatDateTime(item.earned_at))}</div>`
                  : ""
              }
            </div>
          </div>`;
      })
      .join("")}</div>`;

    updateBulkRevealButton();

    mountEl.querySelectorAll("[data-toggle-reveal]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tid = Number(btn.dataset.toggleReveal);
        const item = (detailData.trophies || []).find((x) => x.trophy_id === tid);
        if (!item) return;
        const nextSet = loadRevealedSet(uid, s.np_comm_id);
        const nextRev = !nextSet.has(tid);
        if (nextRev) nextSet.add(tid);
        else nextSet.delete(tid);
        saveRevealedSet(uid, s.np_comm_id, nextSet);
        const rowEl = btn.closest(".trophy-row");
        patchRowRevealInPlace(rowEl, item, nextRev);
        updateBulkRevealButton();
      });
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
    detailData = data;
    const s = data.set;
    const lockedHiddenCount = (data.trophies || []).filter((x) => x.hidden && !x.earned).length;
    setHeroBackdrop(s.hero_url || s.icon_url || "", true);

    containerEl.innerHTML = `
      <div style="display:flex;flex-direction:column;gap:18px">
        <div class="detail-topbar detail-topbar-sticky">
          <div style="display:flex;align-items:center;gap:10px;flex-wrap:wrap">
            <button type="button" class="btn-glass" id="btn-trophies-back">
              ${uiIcons.back} ${esc(t("trophies.back_list"))}
            </button>
            ${
              s.title_id
                ? `<button type="button" class="btn-glass btn-xs-nav" id="btn-goto-game">
                     ${esc(t("trophies.goto_game"))}
                   </button>`
                : ""
            }
            ${
              s.title_id && s.media_count > 0
                ? `<button type="button" class="btn-glass btn-xs-nav" id="btn-goto-media">
                     ${esc(t("trophies.goto_media", { count: s.media_count }))}
                   </button>`
                : ""
            }
          </div>
          <div style="font-size:13px;color:var(--text-dim);font-weight:600">
            ${esc(
              t("trophies.detail_summary", {
                pct: s.progress_pct,
                earned: s.earned_count,
                total: s.total_count,
              })
            )}
          </div>
        </div>

        <div class="glass-panel detail-header-card">
          ${
            s.icon_url
              ? `<img class="trophy-set-icon" src="${esc(s.icon_url)}" alt="${esc(s.name)}" style="width:76px;height:76px;border-radius:16px" />`
              : ""
          }
          <div style="flex:1;min-width:220px">
            <div class="trophy-set-title-row">
              <h2 class="section-title" style="font-size:22px">${esc(s.name)}</h2>
              ${
                s.platinum_earned
                  ? `<span class="mini-pill plat-done">${trophyGradeSvg("platinum", 14)} ${esc(t("trophies.plat_done"))}</span>`
                  : s.has_platinum && s.remaining_to_platinum > 0
                  ? `<span class="mini-pill plat-chase">${esc(t("trophies.plat_left", { n: s.remaining_to_platinum }))}</span>`
                  : ""
              }
            </div>
            ${
              s.has_dlc
                ? `<div style="font-size:12px;color:var(--text-dim);margin-top:4px">${esc(
                    t("trophies.base_pct", { pct: s.base_progress_pct })
                  )} · ${esc(t("trophies.all_pct", { pct: s.progress_pct }))}</div>`
                : ""
            }
            <div class="progress-bar-track" style="max-width:440px;margin-top:8px">
              <div class="progress-bar-fill" style="width:${s.progress_pct}%"></div>
            </div>
          </div>

          <div class="trophy-grades-row">
            ${GRADES.map(
              (g) => `
              <button
                type="button"
                class="grade-chip grade-filter-chip ${detailGrade === g ? "active" : ""}"
                data-grade-filter="${g}"
                aria-pressed="${detailGrade === g ? "true" : "false"}"
                title="${esc(t(`trophies.grade_${g}`))}"
              >
                ${trophyGradeSvg(g, 18)}
                <span>${s.counts?.[g]?.earned || 0}/${s.counts?.[g]?.total || 0}</span>
              </button>`
            ).join("")}
          </div>
        </div>

        ${
          s.has_dlc && Array.isArray(s.groups) && s.groups.length > 1
            ? `<div class="group-tabs-row" role="tablist" aria-label="Trophy Groups">
                 <button
                   type="button"
                   class="filter-pill ${detailGroup === "all" ? "active" : ""}"
                   data-group="all"
                   role="tab"
                   aria-selected="${detailGroup === "all" ? "true" : "false"}"
                 >
                   ${esc(t("trophies.group_all"))} · ${s.progress_pct}%
                 </button>
                 ${s.groups
                   .map(
                     (grp) => `
                     <button
                       type="button"
                       class="filter-pill ${detailGroup === grp.id ? "active" : ""}"
                       data-group="${esc(grp.id)}"
                       role="tab"
                       aria-selected="${detailGroup === grp.id ? "true" : "false"}"
                     >
                       ${grp.icon_url ? `<img src="${esc(grp.icon_url)}" alt="" />` : ""}
                       <span>${esc(grp.is_base ? t("trophies.group_base") : grp.name || grp.id)}</span>
                       <span class="group-tab-pct">${grp.earned_count}/${grp.total_count}</span>
                     </button>`
                   )
                   .join("")}
               </div>`
            : ""
        }

        <div class="view-toolbar">
          <div class="search-field">
            <span class="search-field-icon">${uiIcons.search}</span>
            <input
              type="search"
              class="glass-input search-input"
              id="detail-search-input"
              value="${esc(detailQuery)}"
              placeholder="${esc(t("trophies.search_items"))}"
            />
          </div>

          <div class="filter-pills">
            ${["all", "locked", "earned", "hidden", "pinned"]
              .map(
                (f) =>
                  `<button type="button" class="filter-pill ${detailFilter === f ? "active" : ""}" data-filter="${f}">
                     ${esc(t(`trophies.filter_${f}`))}${
                    f === "pinned" && s.pinned_count > 0 ? ` (${s.pinned_count})` : ""
                  }
                   </button>`
              )
              .join("")}
          </div>

          <select class="glass-select toolbar-select" id="detail-sort-select" aria-label="Sort trophies">
            ${["locked_first", "default", "earned", "grade"]
              .map(
                (so) =>
                  `<option value="${so}" ${detailSort === so ? "selected" : ""}>${esc(
                    t(`trophies.sort_${so}`)
                  )}</option>`
              )
              .join("")}
          </select>

          ${
            lockedHiddenCount > 0
              ? `<button type="button" class="btn-glass btn-xs-nav" id="btn-bulk-reveal"></button>`
              : ""
          }
        </div>

        <div id="detail-list-mount"></div>
      </div>`;

    containerEl.querySelector("#btn-trophies-back")?.addEventListener("click", () => {
      detailSetId = null;
      detailData = null;
      detailGrade = "";
      detailQuery = "";
      detailFilter = "all";
      detailGroup = "all";
      detailSortExplicit = false;
      loadOverview({ notifyRoute: true });
    });

    containerEl.querySelector("#btn-goto-game")?.addEventListener("click", () => {
      if (s.title_id) navigateToGame?.(s.title_id);
    });

    containerEl.querySelector("#btn-goto-media")?.addEventListener("click", () => {
      if (s.title_id) navigateToMedia?.(s.title_id);
    });

    containerEl.querySelectorAll("[data-grade-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const g = btn.dataset.gradeFilter;
        detailGrade = detailGrade === g ? "" : g;
        containerEl.querySelectorAll("[data-grade-filter]").forEach((b) => {
          const on = b.dataset.gradeFilter === detailGrade;
          b.classList.toggle("active", on);
          b.setAttribute("aria-pressed", on ? "true" : "false");
        });
        renderDetailList();
      });
    });

    containerEl.querySelectorAll("[data-group]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextGrp = btn.dataset.group;
        if (nextGrp === detailGroup) return;
        detailGroup = nextGrp;
        loadDetail({ notifyRoute: true });
      });
    });

    containerEl.querySelector("#detail-search-input")?.addEventListener("input", (e) => {
      detailQuery = e.target.value;
      renderDetailList();
    });

    containerEl.querySelectorAll("[data-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextF = btn.dataset.filter;
        if (nextF === detailFilter) return;
        detailFilter = nextF;
        loadDetail({ notifyRoute: true });
      });
    });

    containerEl.querySelector("#detail-sort-select")?.addEventListener("change", (e) => {
      detailSort = e.target.value;
      detailSortExplicit = true;
      loadDetail({ notifyRoute: true });
    });

    containerEl.querySelector("#btn-bulk-reveal")?.addEventListener("click", () => {
      const uid = activeUid();
      const lockedHidden = (detailData.trophies || []).filter((x) => x.hidden && !x.earned);
      const revSet = loadRevealedSet(uid, s.np_comm_id);
      const revealAll = lockedHidden.some((x) => !revSet.has(Number(x.trophy_id)));
      for (const item of lockedHidden) {
        if (revealAll) revSet.add(Number(item.trophy_id));
        else revSet.delete(Number(item.trophy_id));
      }
      saveRevealedSet(uid, s.np_comm_id, revSet);

      const listMount = containerEl.querySelector("#detail-list-mount");
      if (listMount) {
        for (const item of lockedHidden) {
          const rowEl = listMount.querySelector(`.trophy-row[data-trophy-id="${item.trophy_id}"]`);
          if (rowEl) patchRowRevealInPlace(rowEl, item, revealAll);
        }
      }
      updateBulkRevealButton();
    });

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
