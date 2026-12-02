/** Media gallery tab: game rail, availability/sort/search, batch actions, & cursor-safe lightbox. */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { dayLabel, esc, formatDuration, showToast } from "../utils.js";
import { openFilterSheet } from "../components/filter_sheet.js";
import { openLightbox } from "../components/lightbox.js";

const PAGE_SIZE = 90;

export function createMediaView({ setHeroBackdrop, onRouteChange, getStatusData }) {
  let mode = "all"; // all | screenshot | video | fav
  let avail = "all"; // all | local | console
  let sort = "newest"; // newest | oldest | size
  let searchQ = "";
  let titleId = "";

  let batchMode = false;
  let batchConfirmScope = ""; // "" | "nas" | "ps5" | "both"
  let mobileSearchOpen = false;
  const selectedIds = new Set();

  let items = [];
  let games = [];
  let total = 0;
  let hasMore = false;
  let containerEl = null;
  let requestToken = 0;
  let activeController = null;
  let searchDebounce = null;
  let shellMounted = false;

  function getRouteFragment() {
    const p = new URLSearchParams();
    if (titleId) p.set("title", titleId);
    if (mode && mode !== "all") p.set("mode", mode);
    if (avail && avail !== "all") p.set("avail", avail);
    if (sort && sort !== "newest") p.set("sort", sort);
    if (searchQ.trim()) p.set("q", searchQ.trim());
    const qs = p.toString();
    return `media${qs ? `?${qs}` : ""}`;
  }

  function queryParams(offset = 0) {
    return {
      kind: mode === "screenshot" || mode === "video" ? mode : "all",
      favorited: mode === "fav" ? 1 : null,
      archived: avail === "local" ? 1 : avail === "console" ? 0 : null,
      q: searchQ.trim(),
      sort,
      titleId,
      limit: PAGE_SIZE,
      offset,
    };
  }

  function buildCardHtml(item, idx) {
    const isSelected = selectedIds.has(item.id);
    const thumb = item.thumb_url || (item.kind === "screenshot" ? item.file_url : "");
    const isConsoleOnly = item.availability === "console_only";
    const isLiteShot = item.kind === "screenshot" && item.archive_quality === "lite" && item.archived;
    const tags = [];
    if (isConsoleOnly) tags.push(t("media.badge_console"));
    if (isLiteShot) tags.push(t("media.badge_lite_shot"));
    const showName = !titleId && item.game_name;
    const showFoot = showName || item.favorited || tags.length > 0;

    return `
      <div
        class="media-tile ${batchMode ? "batch-selectable" : ""} ${isSelected ? "batch-selected" : ""}"
        role="button"
        tabindex="0"
        data-media-idx="${idx}"
        data-media-id="${esc(item.id)}"
        aria-label="${esc(item.filename)}"
      >
        <div class="media-card ${batchMode ? "batch-selectable" : ""} ${isSelected ? "batch-selected" : ""}">
          ${
            thumb
              ? `<img src="${esc(thumb)}" alt="${esc(item.filename)}" loading="lazy" />`
              : `<div class="media-thumb-placeholder">
                   ${uiIcons.film}
                   <span>${esc(item.game_name || item.filename)}</span>
                 </div>`
          }
          ${
            batchMode
              ? `<span class="media-select-check ${isSelected ? "checked" : ""}" aria-hidden="true">${
                  isSelected ? uiIcons.check : ""
                }</span>`
              : ""
          }
          ${
            item.kind === "video"
              ? `<span class="media-duration-badge">${uiIcons.play} ${
                  item.duration_sec > 0
                    ? esc(formatDuration(item.duration_sec))
                    : esc(t("media.duration_unknown"))
                }</span>`
              : ""
          }
        </div>
        ${
          showFoot
            ? `<div class="media-tile-foot">
                 <span class="media-tile-name">${esc(showName ? item.game_name : "")}</span>
                 <span class="media-tile-meta">
                   ${tags.length ? `<span class="media-tile-tag">${esc(tags.join(" · "))}</span>` : ""}
                   ${item.favorited ? `<span class="media-tile-star" aria-label="${esc(t("lb.faved"))}">${uiIcons.star(true)}</span>` : ""}
                 </span>
               </div>`
            : ""
        }
      </div>`;
  }

  function renderGamesRail() {
    if (!containerEl) return;
    renderActionBar();
  }

  function activeGameName() {
    if (!titleId) return "";
    return games.find((g) => g.title_id === titleId)?.name || titleId;
  }

  function renderActionBar() {
    const mount = containerEl?.querySelector("#media-action-mount");
    if (!mount) return;

    if (mobileSearchOpen) {
      mount.innerHTML = `
        <div class="pv-action-bar is-searching">
          <div class="pv-search-inline-full">
            <span class="pv-search-ico">${uiIcons.search}</span>
            <input type="search" id="media-search-input" class="pv-search-field"
                   value="${esc(searchQ)}" placeholder="${esc(t("media.search_placeholder"))}" enterkeyhint="search" />
            <button type="button" class="pv-icon-action" id="btn-media-close-search" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
        </div>`;
      bindActionBarEvents();
      mount.querySelector("#media-search-input")?.focus();
      return;
    }

    const filterParts = [];
    if (titleId) filterParts.push(activeGameName());
    if (avail !== "all") filterParts.push(t(`media.avail_${avail}`));
    if (sort !== "newest") filterParts.push(t(`media.sort_${sort}`));
    const hasFilter = filterParts.length > 0;

    mount.innerHTML = `
      <div class="pv-action-bar">
        <div class="pv-action-left">
          ${
            hasFilter
              ? `<button type="button" class="pv-active-tag" id="btn-media-clear-filter">
                   <span>${esc(filterParts.join(" · "))}</span>
                   <span class="pv-active-tag-x" aria-hidden="true">×</span>
                 </button>`
              : `<span class="pv-bar-count">${esc(t("media.all_games"))}</span>`
          }
        </div>
        <div class="pv-action-right">
          <div class="pv-search-desktop">
            <span class="pv-search-ico">${uiIcons.search}</span>
            <input type="search" id="media-search-input" class="pv-search-field"
                   value="${esc(searchQ)}" placeholder="${esc(t("media.search_placeholder"))}" enterkeyhint="search" />
          </div>
          <button type="button" class="pv-icon-action pv-mobile-only ${searchQ ? "has-dot" : ""}" id="btn-media-open-search" aria-label="${esc(t("media.search_placeholder"))}">
            ${uiIcons.search}
          </button>
          <button type="button" class="pv-filter-btn ${hasFilter ? "has-active" : ""}" id="btn-media-open-filter">
            ${uiIcons.filter}
            <span>${esc(t("progress.filter_btn"))}</span>
            ${hasFilter ? `<span class="pv-active-dot" aria-hidden="true"></span>` : ""}
          </button>
          <button type="button" class="pv-icon-action ${batchMode ? "is-active-icon" : ""}" id="btn-media-batch"
                  title="${esc(batchMode ? t("media.batch_exit") : t("media.batch_enter"))}"
                  aria-label="${esc(batchMode ? t("media.batch_exit") : t("media.batch_enter"))}">
            ${uiIcons.checkSquare}
          </button>
        </div>
      </div>`;
    bindActionBarEvents();
  }

  function exitBatchOnFilterChange() {
    if (batchMode) {
      batchMode = false;
      batchConfirmScope = "";
      selectedIds.clear();
    }
  }

  function bindActionBarEvents() {
    const mount = containerEl?.querySelector("#media-action-mount");
    if (!mount) return;

    mount.querySelector("#btn-media-open-search")?.addEventListener("click", () => {
      mobileSearchOpen = true;
      renderActionBar();
    });
    mount.querySelector("#btn-media-close-search")?.addEventListener("click", () => {
      mobileSearchOpen = false;
      if (searchQ) {
        searchQ = "";
        loadMedia({ reset: true, notifyRoute: true });
      } else {
        renderActionBar();
      }
    });
    mount.querySelector("#media-search-input")?.addEventListener("input", (e) => {
      searchQ = e.target.value;
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(() => {
        loadMedia({ reset: true, notifyRoute: true });
      }, 220);
    });
    mount.querySelector("#btn-media-clear-filter")?.addEventListener("click", () => {
      titleId = "";
      avail = "all";
      sort = "newest";
      exitBatchOnFilterChange();
      loadMedia({ reset: true, notifyRoute: true });
    });
    mount.querySelector("#btn-media-open-filter")?.addEventListener("click", () => {
      openFilterSheet({
        title: t("progress.filter_title"),
        groups: [
          {
            key: "titleId",
            label: t("nav.games"),
            options: [
              { id: "", label: t("media.all_games") },
              ...games.map((g) => ({ id: g.title_id, label: g.name, meta: String(g.count) })),
            ],
          },
          {
            key: "avail",
            label: t("media.avail_all"),
            options: ["all", "local", "console"].map((a) => ({ id: a, label: t(`media.avail_${a}`) })),
          },
          {
            key: "sort",
            label: t("media.sort_newest"),
            options: ["newest", "oldest", "size"].map((s) => ({ id: s, label: t(`media.sort_${s}`) })),
          },
        ],
        initial: { titleId, avail, sort },
        defaults: { titleId: "", avail: "all", sort: "newest" },
        onApply: (vals) => {
          titleId = vals.titleId || "";
          avail = vals.avail || "all";
          sort = vals.sort || "newest";
          exitBatchOnFilterChange();
          loadMedia({ reset: true, notifyRoute: true });
        },
      });
    });
    mount.querySelector("#btn-media-batch")?.addEventListener("click", () => {
      batchMode = !batchMode;
      batchConfirmScope = "";
      if (!batchMode) selectedIds.clear();
      renderActionBar();
      renderBatchBar();
      renderGrid();
    });
  }

  function renderBatchBar() {
    if (!containerEl) return;
    const bar = containerEl.querySelector("#media-batch-bar");
    const toggleBtn = containerEl.querySelector("#btn-media-batch");
    if (toggleBtn) {
      toggleBtn.classList.toggle("is-active-icon", batchMode);
      toggleBtn.setAttribute("title", batchMode ? t("media.batch_exit") : t("media.batch_enter"));
    }
    if (!bar) return;
    if (!batchMode) {
      bar.style.display = "none";
      bar.innerHTML = "";
      return;
    }

    const cnt = selectedIds.size;
    bar.style.display = "flex";
    const actionLabelMap = {
      nas: t("media.batch_del_nas"),
      ps5: t("media.batch_del_ps5"),
      both: t("media.batch_del_both"),
    };

    bar.innerHTML = `
      <div class="batch-bar-left">
        <strong>${esc(t("media.batch_selected", { count: cnt }))}</strong>
        <button type="button" class="btn-glass btn-xs" id="batch-select-all">${esc(
          t("media.batch_select_all")
        )}</button>
        <button type="button" class="btn-glass btn-xs" id="batch-clear" ${cnt ? "" : "disabled"}>${esc(
      t("media.batch_clear")
    )}</button>
      </div>
      <div class="batch-bar-right">
        ${
          batchConfirmScope
            ? `<span class="batch-confirm-msg">${esc(
                t("media.batch_confirm_del", {
                  action: actionLabelMap[batchConfirmScope] || batchConfirmScope,
                  count: cnt,
                })
              )}</span>
               <button type="button" class="btn-danger-ghost btn-xs" id="batch-del-confirm">${esc(
                 t("common.confirm")
               )}</button>
               <button type="button" class="btn-glass btn-xs" id="batch-del-cancel">${esc(
                 t("common.cancel")
               )}</button>`
            : `<button type="button" class="btn-glass btn-xs" id="batch-fav" ${cnt ? "" : "disabled"}>${esc(
                 t("media.batch_fav")
               )}</button>
               <button type="button" class="btn-glass btn-xs" id="batch-unfav" ${cnt ? "" : "disabled"}>${esc(
                 t("media.batch_unfav")
               )}</button>
               <button type="button" class="btn-danger-ghost btn-xs" data-batch-del="nas" ${cnt ? "" : "disabled"}>${esc(
                 t("media.batch_del_nas")
               )}</button>
               <button type="button" class="btn-danger-ghost btn-xs" data-batch-del="ps5" ${cnt ? "" : "disabled"}>${esc(
                 t("media.batch_del_ps5")
               )}</button>
               <button type="button" class="btn-danger-ghost btn-xs" data-batch-del="both" ${cnt ? "" : "disabled"}>${esc(
                 t("media.batch_del_both")
               )}</button>`
        }
      </div>`;

    bar.querySelector("#batch-select-all")?.addEventListener("click", () => {
      for (const it of items) selectedIds.add(it.id);
      renderBatchBar();
      syncGridSelections();
    });
    bar.querySelector("#batch-clear")?.addEventListener("click", () => {
      selectedIds.clear();
      batchConfirmScope = "";
      renderBatchBar();
      syncGridSelections();
    });
    bar.querySelector("#batch-fav")?.addEventListener("click", () => runBatchFavorite(true));
    bar.querySelector("#batch-unfav")?.addEventListener("click", () => runBatchFavorite(false));
    bar.querySelectorAll("[data-batch-del]").forEach((btn) => {
      btn.addEventListener("click", () => {
        if (!selectedIds.size) return;
        batchConfirmScope = btn.dataset.batchDel;
        renderBatchBar();
      });
    });
    bar.querySelector("#batch-del-cancel")?.addEventListener("click", () => {
      batchConfirmScope = "";
      renderBatchBar();
    });
    bar.querySelector("#batch-del-confirm")?.addEventListener("click", runBatchDelete);
  }

  function syncGridSelections() {
    if (!containerEl) return;
    containerEl.querySelectorAll(".media-tile[data-media-id]").forEach((tile) => {
      const id = tile.dataset.mediaId;
      const isSel = selectedIds.has(id);
      tile.classList.toggle("batch-selected", isSel);
      tile.querySelector(".media-card")?.classList.toggle("batch-selected", isSel);
      const chk = tile.querySelector(".media-select-check");
      if (chk) {
        chk.classList.toggle("checked", isSel);
        chk.innerHTML = isSel ? uiIcons.check : "";
      }
    });
  }

  async function runBatchFavorite(favorited) {
    const ids = Array.from(selectedIds);
    if (!ids.length) return;
    try {
      const res = await api.batchFavorite(ids, favorited);
      showToast(t("toast.batch_fav_ok", { count: res.updated ?? ids.length }));
      selectedIds.clear();
      batchConfirmScope = "";
      await refresh();
    } catch (err) {
      showToast(err.message);
    }
  }

  async function runBatchDelete() {
    const ids = Array.from(selectedIds);
    const scope = batchConfirmScope;
    if (!ids.length || !scope) return;
    const confirmBtn = containerEl?.querySelector("#batch-del-confirm");
    if (confirmBtn) confirmBtn.disabled = true;
    try {
      const res = await api.batchDeleteMedia(ids, scope);
      if (res.errors?.length) {
        showToast(
          t("toast.batch_del_err", {
            deleted: res.deleted || 0,
            errCount: res.errors.length,
          })
        );
      } else {
        showToast(t("toast.batch_del_ok", { count: res.deleted ?? ids.length }));
      }
      selectedIds.clear();
      batchConfirmScope = "";
      batchMode = false;
      await refresh();
    } catch (err) {
      if (confirmBtn) confirmBtn.disabled = false;
      showToast(err.message);
    }
  }

  function renderGrid() {
    if (!containerEl) return;
    const countEl = containerEl.querySelector("#media-total-count");
    const gridMount = containerEl.querySelector("#media-grid-mount");
    if (countEl) countEl.textContent = t("media.count_short", { count: total });
    if (!gridMount) return;

    if (!items.length) {
      gridMount.innerHTML = `<div class="empty-state">${esc(t("media.empty"))}</div>`;
      return;
    }

    let html = "";
    if (sort === "size") {
      html = `<div class="media-grid">${items.map((it, idx) => buildCardHtml(it, idx)).join("")}</div>`;
    } else {
      const groups = new Map();
      items.forEach((it, idx) => {
        const lbl = dayLabel(it.captured_at);
        if (!groups.has(lbl)) groups.set(lbl, []);
        groups.get(lbl).push({ it, idx });
      });
      html = Array.from(groups.entries())
        .map(
          ([label, list]) => `
            <div class="media-day-group">
              <div class="media-day-title">${esc(t("media.day_items", { label, count: list.length }))}</div>
              <div class="media-grid">
                ${list.map(({ it, idx }) => buildCardHtml(it, idx)).join("")}
              </div>
            </div>`
        )
        .join("");
    }

    if (hasMore) {
      html += `
        <div style="display:flex;justify-content:center;padding-top:8px">
          <button type="button" class="btn-glass" id="btn-media-load-more">
            ${esc(t("trophies.recent_more"))} (${items.length}/${total})
          </button>
        </div>`;
    }

    gridMount.innerHTML = html;

    gridMount.querySelectorAll(".media-tile[data-media-idx]").forEach((card) => {
      const activate = () => {
        const idx = Number(card.dataset.mediaIdx);
        const item = items[idx];
        if (!item) return;
        if (batchMode) {
          if (selectedIds.has(item.id)) selectedIds.delete(item.id);
          else selectedIds.add(item.id);
          batchConfirmScope = "";
          renderBatchBar();
          syncGridSelections();
          return;
        }
        openLightbox(items, idx, {
          consoleOnline: Boolean(getStatusData?.()?.online),
          loadAll: hasMore
            ? async () => {
                const full = await api.getMedia({ ...queryParams(0), limit: 500, offset: 0 });
                return full.items || items;
              }
            : null,
          onMutated: () => refresh(),
        });
      };

      card.addEventListener("click", activate);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          activate();
        }
      });
    });

    gridMount.querySelector("#btn-media-load-more")?.addEventListener("click", async (e) => {
      e.currentTarget.disabled = true;
      await loadMedia({ reset: false, notifyRoute: false });
    });
  }

  function renderShell() {
    if (!containerEl) return;
    shellMounted = true;
    containerEl.innerHTML = `
      <div class="ed-page">
        <div class="ed-sticky-head">
          <div class="ed-tabs-row">
            <nav class="ed-tabs" id="media-mode-pills" role="tablist">
              ${["all", "screenshot", "video", "fav"]
                .map(
                  (m) =>
                    `<button type="button" role="tab" aria-selected="${mode === m ? "true" : "false"}"
                             class="ed-tab ${mode === m ? "active" : ""}" data-mmode="${m}">${esc(
                      t(`media.mode_${m}`)
                    )}</button>`
                )
                .join("")}
            </nav>
            <span class="section-sub tabular-num" id="media-total-count"></span>
          </div>

          <div id="media-action-mount"></div>
          <div class="media-batch-bar" id="media-batch-bar" style="display:none"></div>
        </div>
        <div id="media-grid-mount"></div>
      </div>`;

    containerEl.querySelectorAll("[data-mmode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextM = btn.dataset.mmode;
        if (nextM === mode) return;
        mode = nextM;
        exitBatchOnFilterChange();
        containerEl.querySelectorAll("[data-mmode]").forEach((b) => {
          const isAct = b.dataset.mmode === mode;
          b.classList.toggle("active", isAct);
          b.setAttribute("aria-selected", isAct ? "true" : "false");
        });
        loadMedia({ reset: true, notifyRoute: true });
      });
    });

    renderActionBar();
  }

  async function loadMedia({ reset = true, notifyRoute = false } = {}) {
    activeController?.abort();
    activeController = new AbortController();
    const myToken = ++requestToken;

    const offset = reset ? 0 : items.length;
    let data;
    try {
      data = await api.getMedia({
        ...queryParams(offset),
        signal: activeController.signal,
      });
    } catch (err) {
      if (err?.name === "AbortError") return;
      throw err;
    }
    if (myToken !== requestToken || !containerEl) return;

    const newItems = data.items || [];
    items = reset ? newItems : [...items, ...newItems];
    games = data.games || [];
    total = Number(data.total ?? items.length);
    hasMore = Boolean(data.has_more);

    if (reset) {
      // Prune stale selections that no longer match dataset
      const validIds = new Set(items.map((x) => x.id));
      for (const sid of Array.from(selectedIds)) {
        if (!validIds.has(sid)) selectedIds.delete(sid);
      }
    }

    setHeroBackdrop("", true);
    if (!shellMounted || !containerEl.querySelector("#media-grid-mount")) {
      renderShell();
    }
    renderGamesRail();
    renderBatchBar();
    renderGrid();

    if (notifyRoute) onRouteChange?.(getRouteFragment());
  }

  async function mount(container, opts = {}) {
    if (containerEl !== container) {
      shellMounted = false;
    }
    containerEl = container;
    if (opts.titleId !== undefined) titleId = opts.titleId;
    if (opts.mode !== undefined) mode = opts.mode || "all";
    if (opts.avail !== undefined) avail = opts.avail || "all";
    if (opts.sort !== undefined) sort = opts.sort || "newest";
    if (opts.q !== undefined) searchQ = opts.q || "";

    // Force fresh shell when params arrived via deep-link/tab navigation
    shellMounted = false;
    await loadMedia({ reset: true, notifyRoute: opts.notifyRoute ?? false });
  }

  async function refresh() {
    if (!containerEl) return;
    await loadMedia({ reset: true, notifyRoute: false });
  }

  return { mount, refresh, getRouteFragment };
}
