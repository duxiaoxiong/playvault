/** 「媒体」View — PS5 Media Gallery with date grouping, game filter & lightbox. */

import { api } from "../api.js";
import { openLightbox } from "../components/lightbox.js";
import { uiIcons } from "../icons.js";
import { dayLabel, esc, formatBytes, formatDuration } from "../utils.js";

export function createMediaView({ setHeroBackdrop }) {
  let containerEl = null;
  let filterGame = "";
  let filterMode = "all"; // all | screenshot | video | fav
  let items = [];
  let games = [];

  async function render() {
    if (!containerEl) return;
    setHeroBackdrop("", false);

    const kind = filterMode === "screenshot" || filterMode === "video" ? filterMode : "all";
    const favorited = filterMode === "fav" ? 1 : null;
    const data = await api.getMedia({ kind, titleId: filterGame, favorited, sort: "newest" });
    items = data.items || [];
    games = data.games || [];

    // Group by day label preserving order
    const groups = [];
    const byDay = new Map();
    for (const it of items) {
      const label = dayLabel(it.captured_at);
      if (!byDay.has(label)) {
        const arr = [];
        byDay.set(label, arr);
        groups.push([label, arr]);
      }
      byDay.get(label).push(it);
    }

    containerEl.innerHTML = `
      <div class="media-page">
        <div class="media-toolbar">
          <div class="media-games-rail">
            <button class="filter-pill ${filterGame === "" ? "active" : ""}" data-mgame="">全部游戏</button>
            ${games
              .map(
                (g) => `
                <button class="filter-pill ${filterGame === g.title_id ? "active" : ""}" data-mgame="${esc(g.title_id)}">
                  ${g.icon_url ? `<img src="${esc(g.icon_url)}" alt="" />` : ""}
                  <span>${esc(g.name)}</span>
                  <span class="tabular" style="opacity:0.7">${g.count}</span>
                </button>`
              )
              .join("")}
          </div>

          <div class="filter-pills">
            ${[
              { id: "all", label: "全部" },
              { id: "screenshot", label: "截图" },
              { id: "video", label: "录像" },
              { id: "fav", label: "收藏" },
            ]
              .map((m) => `<button class="filter-pill ${filterMode === m.id ? "active" : ""}" data-mmode="${m.id}">${m.label}</button>`)
              .join("")}
          </div>
        </div>

        ${
          groups.length
            ? groups
                .map(
                  ([label, arr]) => `
                  <section class="day-group">
                    <div class="day-heading tabular">${esc(label)} · ${arr.length} 项</div>
                    <div class="media-grid">
                      ${arr
                        .map((it) => {
                          const idx = items.indexOf(it);
                          return `
                            <button class="media-card" data-open-media="${idx}" title="${esc(it.filename)}">
                              ${it.thumb_url ? `<img src="${esc(it.thumb_url)}" alt="${esc(it.filename)}" loading="lazy" />` : ""}
                              <div class="media-card-badges">
                                ${it.favorited ? `<span class="media-badge fav">${uiIcons.star(true)}</span>` : ""}
                                ${!it.archived && it.ps5_exists ? `<span class="media-badge">仅主机</span>` : ""}
                              </div>
                              ${
                                it.kind === "video"
                                  ? `<span class="media-duration-badge tabular">${uiIcons.play} ${esc(formatDuration(it.duration_sec))}</span>`
                                  : ""
                              }
                              <div class="media-card-overlay">
                                <div style="font-size:13px;font-weight:700;text-align:left;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">${esc(it.game_name)}</div>
                                <div class="tabular" style="font-size:11px;color:var(--text-dim);text-align:left">${esc(formatBytes(it.local_size || it.ps5_size))}</div>
                              </div>
                            </button>`;
                        })
                        .join("")}
                    </div>
                  </section>`
                )
                .join("")
            : `<div class="empty-state">当前筛选下没有截图或录像</div>`
        }
      </div>
    `;

    containerEl.querySelectorAll("[data-mgame]").forEach((btn) => {
      btn.addEventListener("click", () => {
        filterGame = btn.dataset.mgame;
        render();
      });
    });
    containerEl.querySelectorAll("[data-mmode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        filterMode = btn.dataset.mmode;
        render();
      });
    });
    containerEl.querySelectorAll("[data-open-media]").forEach((btn) => {
      btn.addEventListener("click", () => {
        openLightbox(items, Number(btn.dataset.openMedia), { onMutated: () => render() });
      });
    });
  }

  return {
    async mount(el, { titleId = "" } = {}) {
      containerEl = el;
      if (titleId !== undefined) filterGame = titleId;
      await render();
    },
    refresh: render,
  };
}
