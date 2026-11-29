/** Media gallery tab: game rail, availability/sort/search, batch actions, & cursor-safe lightbox. */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { dayLabel, esc, formatDuration, showToast } from "../utils.js";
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

    return `
      <div
        class="media-card ${batchMode ? "batch-selectable" : ""} ${isSelected ? "batch-selected" : ""}"
        role="button"
        tabindex="0"
        data-media-idx="${idx}"
        data-media-id="${esc(item.id)}"
        aria-label="${esc(item.filename)}"
      >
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
        <div class="media-badges-tl">
          ${
            item.favorited
              ? `<span class="media-badge fav">${uiIcons.star(true)}</span>`
              : ""
          }
          ${
            isConsoleOnly
              ? `<span class="media-badge console-only">${esc(t("media.badge_console"))}</span>`
              : ""
          }
          ${
            isLiteShot
              ? `<span class="media-badge lite-shot">${esc(t("media.badge_lite_shot"))}</span>`
              : ""
          }
        </div>
        ${
          item.kind === "video"
            ? `<span class="media-duration-badge">${uiIcons.play} ${
                item.duration_sec > 0
                  ? esc(formatDuration(item.duration_sec))
                  : esc(t("media.duration_unknown"))
              }</span>`
            : ""
        }
        <div class="media-caption">
          <div style="font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(
            item.game_name
          )}</div>
        </div>
      </div>`;
  }

  function renderGamesRail() {
    if (!containerEl) return;
    const rail = containerEl.querySelector("#media-games-rail");
    if (!rail) return;
    const keepLeft = rail.scrollLeft;

    rail.innerHTML = `
      <button type="button" class="filter-pill ${titleId === "" ? "active" : ""}" data-mgame="">
        ${esc(t("media.all_games"))}
      </button>
      ${games
        .map(
          (g) => `
          <button type="button" class="filter-pill ${titleId === g.title_id ? "active" : ""}" data-mgame="${esc(
            g.title_id
          )}">
            ${g.icon_url ? `<img src="${esc(g.icon_url)}" alt="" />` : ""}
            <span>${esc(g.name)}</span>
            <span style="opacity:0.6;font-size:11px">${g.count}</span>
          </button>`
        )
        .join("")}`;

    rail.scrollLeft = keepLeft;
    rail.querySelectorAll("[data-mgame]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTid = btn.dataset.mgame;
        if (nextTid === titleId) return;
        titleId = nextTid;
        loadMedia({ reset: true, notifyRoute: true });
      });
    });
  }

  function renderBatchBar() {
    if (!containerEl) return;
    const bar = containerEl.querySelector("#media-batch-bar");
    const toggleBtn = containerEl.querySelector("#btn-media-batch");
    if (toggleBtn) {
      toggleBtn.classList.toggle("active", batchMode);
      toggleBtn.innerHTML = `${uiIcons.checkSquare} <span>${esc(
        batchMode ? t("media.batch_exit") : t("media.batch_enter")
      )}</span>`;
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
    containerEl.querySelectorAll(".media-card[data-media-id]").forEach((card) => {
      const id = card.dataset.mediaId;
      const isSel = selectedIds.has(id);
      card.classList.toggle("batch-selected", isSel);
      const chk = card.querySelector(".media-select-check");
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

    gridMount.querySelectorAll(".media-card[data-media-idx]").forEach((card) => {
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
      <div style="display:flex;flex-direction:column;gap:16px">
        <div class="media-toolbar-top">
          <div class="filter-pills" id="media-mode-pills">
            ${["all", "screenshot", "video", "fav"]
              .map(
                (m) =>
                  `<button type="button" class="filter-pill ${mode === m ? "active" : ""}" data-mmode="${m}">${esc(
                    t(`media.mode_${m}`)
                  )}</button>`
              )
              .join("")}
          </div>

          <div class="media-controls-right">
            <div class="search-field search-field-sm">
              <span class="search-field-icon">${uiIcons.search}</span>
              <input
                type="search"
                class="glass-input search-input"
                id="media-search-input"
                value="${esc(searchQ)}"
                placeholder="${esc(t("media.search_placeholder"))}"
              />
            </div>

            <select class="glass-select toolbar-select" id="media-avail-select" aria-label="Availability">
              ${["all", "local", "console"]
                .map(
                  (a) =>
                    `<option value="${a}" ${avail === a ? "selected" : ""}>${esc(
                      t(`media.avail_${a}`)
                    )}</option>`
                )
                .join("")}
            </select>

            <select class="glass-select toolbar-select" id="media-sort-select" aria-label="Sort media">
              ${["newest", "oldest", "size"]
                .map(
                  (so) =>
                    `<option value="${so}" ${sort === so ? "selected" : ""}>${esc(
                      t(`media.sort_${so}`)
                    )}</option>`
                )
                .join("")}
            </select>

            <button type="button" class="filter-pill ${batchMode ? "active" : ""}" id="btn-media-batch">
              ${uiIcons.checkSquare}
              <span>${esc(batchMode ? t("media.batch_exit") : t("media.batch_enter"))}</span>
            </button>

            <div style="font-size:13px;color:var(--text-dim);font-weight:600" id="media-total-count"></div>
          </div>
        </div>

        <div class="media-games-rail" id="media-games-rail"></div>
        <div class="media-batch-bar" id="media-batch-bar" style="display:none"></div>
        <div id="media-grid-mount"></div>
      </div>`;

    containerEl.querySelectorAll("[data-mmode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextM = btn.dataset.mmode;
        if (nextM === mode) return;
        mode = nextM;
        containerEl.querySelectorAll("[data-mmode]").forEach((b) => {
          b.classList.toggle("active", b.dataset.mmode === mode);
        });
        loadMedia({ reset: true, notifyRoute: true });
      });
    });

    containerEl.querySelector("#media-search-input")?.addEventListener("input", (e) => {
      searchQ = e.target.value;
      clearTimeout(searchDebounce);
      searchDebounce = setTimeout(() => {
        loadMedia({ reset: true, notifyRoute: true });
      }, 220);
    });

    containerEl.querySelector("#media-avail-select")?.addEventListener("change", (e) => {
      avail = e.target.value;
      loadMedia({ reset: true, notifyRoute: true });
    });

    containerEl.querySelector("#media-sort-select")?.addEventListener("change", (e) => {
      sort = e.target.value;
      loadMedia({ reset: true, notifyRoute: true });
    });

    containerEl.querySelector("#btn-media-batch")?.addEventListener("click", () => {
      batchMode = !batchMode;
      batchConfirmScope = "";
      if (!batchMode) selectedIds.clear();
      renderBatchBar();
      renderGrid();
    });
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
