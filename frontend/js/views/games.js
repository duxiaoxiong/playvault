/** 「游玩」View — PS5 Home Screen horizontal dock & full-bleed hero stage. */

import { api } from "../api.js";
import { openLightbox } from "../components/lightbox.js";
import { trophyGradeSvg, uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { esc, formatDuration, formatPlaytime, formatRelativeTime, showToast } from "../utils.js";

export function createGamesView({ setHeroBackdrop, navigateToTrophySet, navigateToMedia, onOpenConnection }) {
  let games = [];
  let selectedId = "";
  let showLibrary = false;
  let online = false;
  let configured = true;
  let canLaunch = false;
  let containerEl = null;

  function selectedGame() {
    return games.find((g) => g.title_id === selectedId) || games[0] || null;
  }

  function syncHero() {
    const g = selectedGame();
    setHeroBackdrop(g ? g.hero_url : "", showLibrary);
  }

  function render() {
    if (!containerEl) return;
    syncHero();

    if (!games.length) {
      containerEl.innerHTML = `
        <div class="empty-state" style="display:flex;flex-direction:column;align-items:center;gap:14px">
          <div>${esc(configured ? t("games.empty_synced") : t("games.empty_unconfigured"))}</div>
          ${!configured ? `<button class="btn-primary-ps" id="btn-empty-connect">${esc(t("games.configure_now"))}</button>` : ""}
        </div>
      `;
      containerEl.querySelector("#btn-empty-connect")?.addEventListener("click", () => onOpenConnection?.());
      return;
    }

    if (showLibrary) {
      containerEl.innerHTML = `
        <section>
          <div class="library-header">
            <div>
              <h2 class="section-title">${esc(t("games.all_library"))}</h2>
              <div class="section-sub tabular">${esc(t("games.lib_sub", { count: games.length }))}</div>
            </div>
            <button class="library-toggle-btn" id="btn-back-stage">${uiIcons.back} ${esc(t("games.back_stage"))}</button>
          </div>
          <div class="library-grid">
            ${games
              .map(
                (g) => `
                <button class="library-card" data-pick-game="${esc(g.title_id)}">
                  <div class="library-card-art">
                    ${g.hero_url || g.icon_url ? `<img src="${esc(g.hero_url || g.icon_url)}" alt="${esc(g.name)}" loading="lazy" />` : ""}
                    ${g.icon_url ? `<img class="library-card-icon" src="${esc(g.icon_url)}" alt="" loading="lazy" />` : ""}
                  </div>
                  <div class="library-card-body">
                    <div class="library-card-name">${esc(g.name)}</div>
                    <div class="library-card-meta tabular">
                      <span>${esc(g.platform)} · ${esc(g.is_installed ? t("games.installed") : t("games.archived"))}</span>
                      <span>${esc(formatPlaytime(g.playtime_seconds))}</span>
                    </div>
                  </div>
                </button>`
              )
              .join("")}
          </div>
        </section>
      `;
      containerEl.querySelector("#btn-back-stage")?.addEventListener("click", () => {
        showLibrary = false;
        render();
      });
      containerEl.querySelectorAll("[data-pick-game]").forEach((btn) => {
        btn.addEventListener("click", () => {
          selectedId = btn.dataset.pickGame;
          showLibrary = false;
          render();
        });
      });
      return;
    }

    const g = selectedGame();
    const tr = g.trophies;
    containerEl.innerHTML = `
      <div class="ps5-home">
        <div class="tile-rail-wrap">
          <div class="tile-rail" id="game-tile-rail">
            ${games
              .map(
                (it) => `
                <button class="game-tile ${it.title_id === g.title_id ? "selected" : ""} ${it.is_installed ? "" : "uninstalled"}"
                        data-tid="${esc(it.title_id)}" title="${esc(it.name)}">
                  ${
                    it.icon_url
                      ? `<img src="${esc(it.icon_url)}" alt="${esc(it.name)}" />`
                      : `<span class="tile-fallback">${esc(it.name)}</span>`
                  }
                  <span class="tile-platform-dot">${esc(it.platform)}</span>
                </button>`
              )
              .join("")}
          </div>
          <button class="library-toggle-btn" id="btn-open-library">${uiIcons.grid} <span>${esc(t("games.library_count", { count: games.length }))}</span></button>
        </div>

        <section class="hero-stage">
          <div class="hero-left">
            <div class="hero-tags">
              <span class="pill ps5">${esc(g.platform)}</span>
              <span class="pill ${g.is_installed ? "installed" : "archived"}">${esc(g.is_installed ? t("games.installed_tag") : t("games.archived_tag"))}</span>
              ${g.content_version ? `<span class="pill tabular">v${esc(g.content_version)}</span>` : ""}
            </div>

            <h1 class="hero-title">${esc(g.name)}</h1>

            <div class="hero-metrics tabular">
              <div class="metric-item"><span>${esc(t("games.playtime"))}</span><span class="metric-val">${esc(formatPlaytime(g.playtime_seconds))}</span></div>
              <div class="metric-item"><span>${esc(t("games.last_played"))}</span><span class="metric-val">${esc(formatRelativeTime(g.last_played_at))}</span></div>
              ${g.launches > 0 ? `<div class="metric-item"><span>${esc(t("games.launches"))}</span><span class="metric-val">${esc(t("games.launches_val", { count: g.launches }))}</span></div>` : ""}
            </div>

            <div class="hero-actions">
              ${
                online && g.is_installed && canLaunch
                  ? `<button class="btn-primary-ps" id="btn-launch-game">${uiIcons.play} <span>${esc(t("games.launch"))}</span></button>`
                  : ""
              }
              ${
                tr
                  ? `<button class="btn-glass" id="btn-go-trophies">${esc(t("games.view_trophies", { pct: tr.progress_pct }))}</button>`
                  : ""
              }
              ${
                g.media_count > 0
                  ? `<button class="btn-glass" id="btn-go-media">${esc(t("games.media_count", { count: g.media_count }))}</button>`
                  : ""
              }
            </div>
          </div>

          <div class="hero-right">
            ${
              tr
                ? `<button class="glass-panel trophy-summary-card clickable" id="card-go-trophies" style="text-align:left;width:100%">
                    <div>
                      <div style="font-size:12px;color:var(--text-dim)">${esc(t("games.trophy_progress"))}</div>
                      <div class="tabular" style="font-size:24px;font-weight:800;margin-top:2px">${tr.progress_pct}%</div>
                      <div class="tabular" style="font-size:12px;color:var(--text-dim)">${esc(t("games.unlocked_count", { earned: tr.earned_count, total: tr.total_count }))}</div>
                    </div>
                    <div class="trophy-grades-row">
                      <span class="grade-chip">${trophyGradeSvg("platinum", 17)} ${tr.platinum.earned}</span>
                      <span class="grade-chip">${trophyGradeSvg("gold", 17)} ${tr.gold.earned}</span>
                      <span class="grade-chip">${trophyGradeSvg("silver", 17)} ${tr.silver.earned}</span>
                      <span class="grade-chip">${trophyGradeSvg("bronze", 17)} ${tr.bronze.earned}</span>
                    </div>
                  </button>`
                : ""
            }

            ${
              g.recent_media.length
                ? `<div class="glass-panel">
                    <div class="captures-strip-head">
                      <span>${esc(t("games.recent_captures"))}</span>
                      <button class="link-subtle" id="strip-see-all">${esc(t("games.see_all", { count: g.media_count }))}</button>
                    </div>
                    <div class="captures-mini-grid">
                      ${g.recent_media
                        .map(
                          (m, idx) => `
                          <button class="mini-thumb" data-open-mini="${idx}" title="${esc(m.filename)}">
                            ${m.thumb_url ? `<img src="${esc(m.thumb_url)}" alt="" loading="lazy" />` : ""}
                            ${m.kind === "video" ? `<span class="mini-play-badge tabular">${esc(formatDuration(m.duration_sec))}</span>` : ""}
                          </button>`
                        )
                        .join("")}
                    </div>
                  </div>`
                : ""
            }
          </div>
        </section>
      </div>
    `;

    containerEl.querySelectorAll(".game-tile").forEach((btn) => {
      btn.addEventListener("click", () => {
        selectedId = btn.dataset.tid;
        render();
      });
    });
    containerEl.querySelector("#btn-open-library")?.addEventListener("click", () => {
      showLibrary = true;
      render();
    });
    containerEl.querySelector("#btn-launch-game")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      try {
        await api.launchGame(g.title_id);
        showToast(t("toast.launch_ok", { name: g.name }));
      } catch (err) {
        showToast(t("toast.launch_fail", { msg: err.message }));
      } finally {
        btn.disabled = false;
      }
    });
    const goTrophies = () => tr && navigateToTrophySet(tr.np_comm_id);
    containerEl.querySelector("#btn-go-trophies")?.addEventListener("click", goTrophies);
    containerEl.querySelector("#card-go-trophies")?.addEventListener("click", goTrophies);
    containerEl.querySelector("#btn-go-media")?.addEventListener("click", () => navigateToMedia(g.title_id));
    containerEl.querySelector("#strip-see-all")?.addEventListener("click", () => navigateToMedia(g.title_id));
    containerEl.querySelectorAll("[data-open-mini]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openLightbox([...g.recent_media], Number(btn.dataset.openMini), {
          onMutated: () => refresh(),
        });
      });
    });
  }

  async function refresh() {
    const res = await api.getGames();
    games = res.games || [];
    if (!selectedId || !games.some((g) => g.title_id === selectedId)) {
      selectedId = games[0]?.title_id || "";
    }
    render();
  }

  return {
    async mount(el, statusData) {
      containerEl = el;
      if (statusData) {
        online = Boolean(statusData.online);
        configured = statusData.configured !== false;
        canLaunch = Boolean(statusData.capabilities?.launch);
      }
      await refresh();
    },
    setStatusData(st) {
      const nextOnline = Boolean(st?.online);
      const nextCfg = st?.configured !== false;
      const nextLaunch = Boolean(st?.capabilities?.launch);
      if (online !== nextOnline || configured !== nextCfg || canLaunch !== nextLaunch) {
        online = nextOnline;
        configured = nextCfg;
        canLaunch = nextLaunch;
        render();
      }
    },
    onKeyDown(e) {
      if (showLibrary || !games.length) return;
      if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
      const idx = games.findIndex((g) => g.title_id === selectedId);
      const next = e.key === "ArrowRight" ? Math.min(games.length - 1, idx + 1) : Math.max(0, idx - 1);
      if (next !== idx) {
        selectedId = games[next].title_id;
        render();
      }
    },
  };
}
