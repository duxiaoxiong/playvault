/** Play (Games) tab: authentic PS5 hero stage, live tile rail, and full searchable library grid. */

import { api } from "../api.js";
import { uiIcons, trophyGradeSvg } from "../icons.js";
import { t } from "../i18n.js";
import { hasActiveOverlay } from "../overlay.js";
import { esc, formatDuration, formatPlaytime, formatRelativeTime, showToast } from "../utils.js";
import { openLightbox } from "../components/lightbox.js";

function heroArtFor(g) {
  return g?.hero_url || g?.icon_url || "";
}

function buildHeroStageHtml(g) {
  const tr = g.trophies;
  const mediaList = g.recent_media || [];
  const pct = tr ? Number(tr.progress_pct || 0) : 0;
  const platEarned = tr?.platinum?.earned ?? 0;
  const goldEarned = tr?.gold?.earned ?? 0;
  const silverEarned = tr?.silver?.earned ?? 0;
  const bronzeEarned = tr?.bronze?.earned ?? 0;

  return `
    <div class="hero-stage">
      <div class="hero-left">
        <div class="hero-tags">
          <span class="pill ps5">${esc((g.platform || "PS5").toUpperCase())}</span>
          ${
            g.is_duplicate_name
              ? `<span class="pill tid-pill">${esc(g.title_id)}</span>`
              : ""
          }
          <span class="pill ${g.is_installed ? "installed" : "archived"}">
            ${esc(g.is_installed ? t("games.installed_tag") : t("games.archived_tag"))}
          </span>
          <button
            type="button"
            class="pill pill-btn ${g.pinned ? "active" : ""}"
            id="btn-hero-pin"
            aria-pressed="${g.pinned ? "true" : "false"}"
            title="${esc(g.pinned ? t("games.unpin_title") : t("games.pin_title"))}"
          >
            ${uiIcons.pin(Boolean(g.pinned))}
          </button>
        </div>

        <h1 class="hero-title">${esc(g.name)}</h1>

        <div class="hero-metrics">
          <div class="metric-item">
            <span>${esc(t("games.playtime"))}</span>
            <span class="metric-val">${esc(formatPlaytime(g.playtime_seconds))}</span>
          </div>
          ${
            g.last_played_at
              ? `<div class="metric-item">
                   <span>${esc(t("games.last_played"))}</span>
                   <span class="metric-val">${esc(formatRelativeTime(g.last_played_at))}</span>
                 </div>`
              : ""
          }
          ${
            g.launches > 0
              ? `<div class="metric-item">
                   <span>${esc(t("games.launches"))}</span>
                   <span class="metric-val">${esc(t("games.launches_val", { count: g.launches }))}</span>
                 </div>`
              : ""
          }
        </div>

        <div class="hero-actions">
          ${
            g.trophy_set_id
              ? `<button type="button" class="btn-primary-ps" id="btn-hero-trophies">
                   ${trophyGradeSvg("platinum", 16)} ${esc(t("games.view_trophies", { pct }))}
                 </button>`
              : `<button type="button" class="btn-glass" disabled style="opacity:0.48">
                   ${esc(t("games.no_trophy_yet"))}
                 </button>`
          }
          <button type="button" class="btn-glass" id="btn-hero-media">
            ${
              g.media_count > 0
                ? esc(t("games.media_count", { count: g.media_count }))
                : esc(t("games.no_media_yet"))
            }
          </button>
        </div>
      </div>

      <div class="hero-right">
        ${
          tr
            ? `<button type="button" class="glass-panel trophy-summary-card clickable" id="card-hero-trophy">
                 <div>
                   <div class="card-head-row" style="margin-bottom:8px">
                     <span>${esc(t("games.trophy_progress"))}</span>
                     <span class="card-chevron">${uiIcons.next}</span>
                   </div>
                   <div class="trophy-grades-row">
                     <span class="grade-chip">${trophyGradeSvg("platinum", 17)} ${platEarned}</span>
                     <span class="grade-chip">${trophyGradeSvg("gold", 17)} ${goldEarned}</span>
                     <span class="grade-chip">${trophyGradeSvg("silver", 17)} ${silverEarned}</span>
                     <span class="grade-chip">${trophyGradeSvg("bronze", 17)} ${bronzeEarned}</span>
                   </div>
                   <div class="progress-bar-track" style="width:210px;max-width:100%;margin-top:10px">
                     <div class="progress-bar-fill" style="width:${pct}%"></div>
                   </div>
                 </div>
                 <div style="text-align:right">
                   <div style="font-size:28px;font-weight:800;line-height:1">${pct}%</div>
                   <div style="font-size:12px;color:var(--text-dim);margin-top:4px">${esc(
                     t("games.unlocked_count", { earned: tr.earned_count, total: tr.total_count })
                   )}</div>
                 </div>
               </button>`
            : ""
        }

        ${
          mediaList.length > 0
            ? `<div class="glass-panel">
                 <div class="captures-strip-head">
                   <span>${esc(t("games.recent_captures"))}</span>
                   <button type="button" class="link-subtle" id="link-all-game-media">
                     ${esc(t("games.see_all", { count: g.media_count }))}
                   </button>
                 </div>
                 <div class="captures-mini-grid">
                   ${mediaList
                     .map((m, idx) => {
                       const thumbSrc = m.thumb_url || (m.kind === "screenshot" ? m.file_url : "");
                       return `
                         <button type="button" class="mini-thumb" data-open-lb="${idx}" aria-label="${esc(m.filename)}">
                           ${
                             thumbSrc
                               ? `<img src="${esc(thumbSrc)}" alt="" loading="lazy" />`
                               : `<div class="mini-thumb-placeholder">${uiIcons.film}</div>`
                           }
                           ${
                             m.kind === "video"
                               ? `<span class="mini-play-badge">${uiIcons.play} ${
                                   m.duration_sec > 0
                                     ? esc(formatDuration(m.duration_sec))
                                     : esc(t("media.duration_unknown"))
                                 }</span>`
                               : ""
                           }
                         </button>`;
                     })
                     .join("")}
                 </div>
               </div>`
            : ""
        }
      </div>
    </div>`;
}

export function createGamesView({
  setHeroBackdrop,
  navigateToTrophySet,
  navigateToMedia,
  onOpenConnection,
  onRouteChange,
}) {
  let games = [];
  let selectedId = null;
  let showLibrary = false;
  let libQuery = "";
  let libFilter = "all";
  let libSort = "recent";
  let latestStatus = null;
  let containerEl = null;
  let mountToken = 0;
  let activeController = null;
  const preloadedUrls = new Set();

  function getRouteFragment() {
    if (showLibrary) return "games/library";
    if (selectedId) return `games/${encodeURIComponent(selectedId)}`;
    return "games";
  }

  function preloadAdjacent(idx) {
    if (idx < 0 || !games.length) return;
    for (const neighbor of [games[idx - 1], games[idx + 1]]) {
      const url = heroArtFor(neighbor);
      if (url && !preloadedUrls.has(url)) {
        preloadedUrls.add(url);
        const im = new Image();
        im.decoding = "async";
        im.src = url;
      }
    }
  }

  function bindHeroHandlers(g) {
    const heroMount = containerEl?.querySelector("#hero-stage-mount");
    if (!heroMount || !g) return;

    heroMount.querySelector("#btn-hero-pin")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      const nextPinned = !g.pinned;
      try {
        await api.pinGame(g.title_id, nextPinned);
        showToast(nextPinned ? t("toast.pinned") : t("toast.unpinned"));
        await mount(containerEl, latestStatus, { selectedTitleId: g.title_id, library: false, notifyRoute: false });
      } catch (err) {
        btn.disabled = false;
        showToast(err.message);
      }
    });

    heroMount.querySelector("#btn-hero-trophies")?.addEventListener("click", () => {
      if (g.trophy_set_id) navigateToTrophySet(g.trophy_set_id);
    });
    heroMount.querySelector("#card-hero-trophy")?.addEventListener("click", () => {
      if (g.trophy_set_id) navigateToTrophySet(g.trophy_set_id);
    });
    heroMount.querySelector("#btn-hero-media")?.addEventListener("click", () => {
      navigateToMedia(g.title_id);
    });
    heroMount.querySelector("#link-all-game-media")?.addEventListener("click", () => {
      navigateToMedia(g.title_id);
    });

    heroMount.querySelectorAll("[data-open-lb]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const idx = Number(btn.dataset.openLb);
        openLightbox(g.recent_media || [], idx, {
          consoleOnline: Boolean(latestStatus?.online),
          loadAll: async () => {
            const res = await api.getMedia({ titleId: g.title_id, limit: 200 });
            return res.items || [];
          },
          onMutated: () => refresh(latestStatus),
        });
      });
    });
  }

  function selectGame(tid, { notifyRoute = true, smoothScroll = true } = {}) {
    const idx = games.findIndex((x) => x.title_id === tid);
    if (idx < 0) return;
    selectedId = tid;
    const g = games[idx];

    if (containerEl) {
      const rail = containerEl.querySelector(".tile-rail");
      if (rail) {
        let activeBtn = null;
        rail.querySelectorAll(".game-tile[data-select-game]").forEach((btn) => {
          const isMatch = btn.dataset.selectGame === tid;
          btn.classList.toggle("selected", isMatch);
          btn.setAttribute("aria-selected", isMatch ? "true" : "false");
          if (isMatch) activeBtn = btn;
        });
        activeBtn?.scrollIntoView({
          behavior: smoothScroll ? "smooth" : "auto",
          inline: "center",
          block: "nearest",
        });
      }

      const heroMount = containerEl.querySelector("#hero-stage-mount");
      if (heroMount) {
        heroMount.innerHTML = buildHeroStageHtml(g);
        bindHeroHandlers(g);
      }
    }

    setHeroBackdrop(heroArtFor(g), false);
    preloadAdjacent(idx);
    if (notifyRoute) onRouteChange?.(getRouteFragment());
  }

  function filterAndSortLibrary() {
    const q = libQuery.trim().toLowerCase();
    let list = games.filter((g) => {
      if (libFilter === "installed" && !g.is_installed) return false;
      if (libFilter === "archived" && g.is_installed) return false;
      if (libFilter === "has_trophy" && !g.trophy_set_id) return false;
      if (libFilter === "has_media" && !(g.media_count > 0)) return false;
      if (q) {
        const hay = `${g.name || ""} ${g.title_id || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });

    list = [...list].sort((a, b) => {
      if (libSort === "name") {
        return (a.name || "").localeCompare(b.name || "");
      }
      if (libSort === "playtime") {
        return (b.playtime_seconds || 0) - (a.playtime_seconds || 0) || (b.last_played_at || 0) - (a.last_played_at || 0);
      }
      if (libSort === "trophy") {
        const ap = a.trophies ? Number(a.trophies.progress_pct || 0) : -1;
        const bp = b.trophies ? Number(b.trophies.progress_pct || 0) : -1;
        return bp - ap || (b.last_played_at || 0) - (a.last_played_at || 0);
      }
      // recent (respects pinned first when sorting recent, just like home)
      return (
        (b.pinned ? 1 : 0) - (a.pinned ? 1 : 0) ||
        (b.last_played_at || 0) - (a.last_played_at || 0) ||
        (b.playtime_seconds || 0) - (a.playtime_seconds || 0)
      );
    });
    return list;
  }

  function renderLibraryCards() {
    if (!containerEl) return;
    const gridMount = containerEl.querySelector("#library-grid-mount");
    const subEl = containerEl.querySelector("#lib-sub-count");
    const list = filterAndSortLibrary();

    if (subEl) {
      subEl.textContent = t("games.lib_sub", { count: games.length, shown: list.length });
    }
    if (!gridMount) return;

    if (!list.length) {
      gridMount.innerHTML = `<div class="empty-state">${esc(t("games.lib_empty_filter"))}</div>`;
      return;
    }

    gridMount.innerHTML = `<div class="library-grid">${list
      .map((g) => {
        const pct = g.trophies ? Number(g.trophies.progress_pct || 0) : null;
        return `
          <div class="library-card" role="button" tabindex="0" data-pick-game="${esc(g.title_id)}">
            <div class="library-card-art">
              ${
                heroArtFor(g)
                  ? `<img class="library-cover" src="${esc(heroArtFor(g))}" alt="${esc(g.name)}" loading="lazy" />`
                  : `<div class="tile-fallback">${esc(g.name)}</div>`
              }
              ${
                g.icon_url
                  ? `<img class="library-card-icon" src="${esc(g.icon_url)}" alt="" loading="lazy" />`
                  : ""
              }
              <button
                type="button"
                class="lib-pin-btn ${g.pinned ? "active" : ""}"
                data-pin-lib="${esc(g.title_id)}"
                aria-pressed="${g.pinned ? "true" : "false"}"
                title="${esc(g.pinned ? t("games.unpin_title") : t("games.pin_title"))}"
              >
                ${uiIcons.pin(Boolean(g.pinned))}
              </button>
              <span class="pill ${g.is_installed ? "installed" : "archived"}" style="position:absolute;top:10px;right:10px">
                ${esc(g.is_installed ? t("games.installed") : t("games.archived"))}
              </span>
            </div>
            <div class="library-card-body">
              <div class="library-card-title" title="${esc(g.name)}">${esc(g.name)}</div>
              <div class="library-card-meta">
                <span>${esc(formatPlaytime(g.playtime_seconds))}</span>
                <span>${
                  g.is_duplicate_name
                    ? esc(g.title_id)
                    : esc(formatRelativeTime(g.last_played_at))
                }</span>
              </div>
              ${
                pct !== null
                  ? `<div class="library-card-progress">
                       <div class="progress-bar-track" style="flex:1;margin-top:0">
                         <div class="progress-bar-fill" style="width:${pct}%"></div>
                       </div>
                       <span class="library-card-pct">${pct}%</span>
                     </div>`
                  : ""
              }
            </div>
          </div>`;
      })
      .join("")}</div>`;

    gridMount.querySelectorAll("[data-pick-game]").forEach((card) => {
      const openCard = () => {
        selectedId = card.dataset.pickGame;
        showLibrary = false;
        render();
        onRouteChange?.(getRouteFragment());
      };
      card.addEventListener("click", openCard);
      card.addEventListener("keydown", (e) => {
        if (e.key === "Enter" || e.key === " ") {
          e.preventDefault();
          openCard();
        }
      });
    });

    gridMount.querySelectorAll("[data-pin-lib]").forEach((btn) => {
      btn.addEventListener("click", async (e) => {
        e.stopPropagation();
        const tid = btn.dataset.pinLib;
        const g = games.find((x) => x.title_id === tid);
        if (!g) return;
        btn.disabled = true;
        const nextPinned = !g.pinned;
        try {
          await api.pinGame(tid, nextPinned);
          g.pinned = nextPinned;
          showToast(nextPinned ? t("toast.pinned") : t("toast.unpinned"));
          renderLibraryCards();
        } catch (err) {
          btn.disabled = false;
          showToast(err.message);
        }
      });
    });
  }

  function renderLibrary() {
    const selected = games.find((g) => g.title_id === selectedId) || games[0];
    setHeroBackdrop(heroArtFor(selected), true);

    containerEl.innerHTML = `
      <div>
        <div class="library-header">
          <div>
            <h2 class="section-title">${esc(t("games.all_library"))}</h2>
            <p class="section-sub" id="lib-sub-count">${esc(
              t("games.lib_sub", { count: games.length, shown: games.length })
            )}</p>
          </div>
          <button type="button" class="btn-glass" id="btn-back-stage">
            ${uiIcons.back} ${esc(t("games.back_stage"))}
          </button>
        </div>

        <div class="view-toolbar">
          <div class="search-field">
            <span class="search-field-icon">${uiIcons.search}</span>
            <input
              type="search"
              class="glass-input search-input"
              id="lib-search-input"
              value="${esc(libQuery)}"
              placeholder="${esc(t("games.search_placeholder"))}"
            />
          </div>
          <div class="filter-pills">
            ${["all", "installed", "archived", "has_trophy", "has_media"]
              .map(
                (f) =>
                  `<button type="button" class="filter-pill ${libFilter === f ? "active" : ""}" data-lib-filter="${f}">${esc(
                    t(`games.filter_${f}`)
                  )}</button>`
              )
              .join("")}
          </div>
          <select class="glass-select toolbar-select" id="lib-sort-select" aria-label="Sort">
            ${["recent", "playtime", "trophy", "name"]
              .map(
                (s) =>
                  `<option value="${s}" ${libSort === s ? "selected" : ""}>${esc(
                    t(`games.sort_${s}`)
                  )}</option>`
              )
              .join("")}
          </select>
        </div>

        <div id="library-grid-mount"></div>
      </div>`;

    containerEl.querySelector("#btn-back-stage")?.addEventListener("click", () => {
      showLibrary = false;
      render();
      onRouteChange?.(getRouteFragment());
    });

    containerEl.querySelector("#lib-search-input")?.addEventListener("input", (e) => {
      libQuery = e.target.value;
      renderLibraryCards();
    });

    containerEl.querySelectorAll("[data-lib-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        libFilter = btn.dataset.libFilter;
        containerEl.querySelectorAll("[data-lib-filter]").forEach((b) => {
          b.classList.toggle("active", b.dataset.libFilter === libFilter);
        });
        renderLibraryCards();
      });
    });

    containerEl.querySelector("#lib-sort-select")?.addEventListener("change", (e) => {
      libSort = e.target.value;
      renderLibraryCards();
    });

    renderLibraryCards();
  }

  function renderHome() {
    const idx = Math.max(0, games.findIndex((x) => x.title_id === selectedId));
    const g = games[idx] || games[0];
    selectedId = g.title_id;
    setHeroBackdrop(heroArtFor(g), false);
    preloadAdjacent(idx);

    containerEl.innerHTML = `
      <div class="ps5-home">
        <div class="tile-rail-wrap">
          <div class="tile-rail" role="listbox" aria-label="${esc(t("games.library_label"))}">
            ${games
              .map(
                (item) => `
                  <button
                    type="button"
                    class="game-tile ${item.title_id === g.title_id ? "selected" : ""} ${
                  item.is_installed ? "" : "uninstalled"
                }"
                    data-select-game="${esc(item.title_id)}"
                    role="option"
                    aria-selected="${item.title_id === g.title_id ? "true" : "false"}"
                    title="${esc(item.name)}"
                  >
                    ${
                      item.icon_url
                        ? `<img src="${esc(item.icon_url)}" alt="${esc(item.name)}" loading="lazy" />`
                        : `<div class="tile-fallback">${esc(item.name)}</div>`
                    }
                    ${
                      item.pinned
                        ? `<span class="tile-pin-dot" aria-hidden="true">${uiIcons.pin(true)}</span>`
                        : ""
                    }
                    <span class="tile-platform-dot">${esc((item.platform || "PS5").toUpperCase())}</span>
                  </button>`
              )
              .join("")}
          </div>
          <button type="button" class="library-toggle-btn" id="btn-open-library">
            ${uiIcons.grid}
            <span>${esc(t("games.library_count", { count: games.length }))}</span>
          </button>
        </div>

        <div id="hero-stage-mount">
          ${buildHeroStageHtml(g)}
        </div>
      </div>`;

    containerEl.querySelectorAll("[data-select-game]").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectGame(btn.dataset.selectGame);
      });
    });

    containerEl.querySelector("#btn-open-library")?.addEventListener("click", () => {
      showLibrary = true;
      render();
      onRouteChange?.(getRouteFragment());
    });

    bindHeroHandlers(g);
    const activeTile = containerEl.querySelector(".game-tile.selected");
    activeTile?.scrollIntoView({ behavior: "auto", inline: "center", block: "nearest" });
  }

  function render() {
    if (!containerEl) return;
    if (!games.length) {
      setHeroBackdrop("", true);
      const unconfigured = latestStatus && latestStatus.configured === false;
      containerEl.innerHTML = `
        <div class="empty-state">
          <p>${esc(unconfigured ? t("games.empty_unconfigured") : t("games.empty_synced"))}</p>
          ${
            unconfigured
              ? `<button type="button" class="btn-primary-ps" id="btn-empty-cfg" style="margin-top:16px">
                   ${esc(t("games.configure_now"))}
                 </button>`
              : ""
          }
        </div>`;
      containerEl.querySelector("#btn-empty-cfg")?.addEventListener("click", () => onOpenConnection?.());
      return;
    }

    if (showLibrary) {
      renderLibrary();
    } else {
      renderHome();
    }
  }

  async function mount(container, statusData, opts = {}) {
    containerEl = container;
    if (statusData) latestStatus = statusData;
    if (typeof opts.library === "boolean") showLibrary = opts.library;

    activeController?.abort();
    activeController = new AbortController();
    const myToken = ++mountToken;

    let data;
    try {
      data = await api.getGames({ signal: activeController.signal });
    } catch (err) {
      if (err?.name === "AbortError") return;
      throw err;
    }
    if (myToken !== mountToken) return;

    games = data.games || [];
    const requestedTid = opts.selectedTitleId;
    if (requestedTid && games.some((g) => g.title_id === requestedTid)) {
      selectedId = requestedTid;
    } else if (!selectedId || !games.some((g) => g.title_id === selectedId)) {
      const playing = latestStatus?.current_title;
      selectedId =
        playing && games.some((g) => g.title_id === playing)
          ? playing
          : games[0]?.title_id || null;
    }
    render();
    if (opts.notifyRoute) onRouteChange?.(getRouteFragment());
  }

  async function refresh(statusData) {
    if (!containerEl) return;
    await mount(containerEl, statusData || latestStatus, { notifyRoute: false });
  }

  function setStatusData(st) {
    latestStatus = st;
  }

  function onKeyDown(e) {
    if (!containerEl || !games.length || showLibrary || hasActiveOverlay()) return;
    if (e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.target?.closest?.("input, textarea, select, [contenteditable]")) return;
    const idx = games.findIndex((g) => g.title_id === selectedId);
    if (idx < 0) return;
    if (e.key === "ArrowRight" && idx < games.length - 1) {
      e.preventDefault();
      selectGame(games[idx + 1].title_id);
    } else if (e.key === "ArrowLeft" && idx > 0) {
      e.preventDefault();
      selectGame(games[idx - 1].title_id);
    }
  }

  return { mount, refresh, setStatusData, onKeyDown, getRouteFragment };
}
