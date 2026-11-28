/** Shared fullscreen cinematic lightbox for screenshots and Range-streamed videos. */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { esc, formatBytes, formatDateTime, showToast } from "../utils.js";

export function openLightbox(items, startIndex, { onMutated } = {}) {
  const root = document.getElementById("lightbox-root");
  if (!root || !items.length) return;

  let index = Math.max(0, Math.min(startIndex, items.length - 1));
  let confirmScope = false;

  const close = () => {
    const vid = root.querySelector("video");
    if (vid) vid.pause();
    document.removeEventListener("keydown", onKey);
    root.innerHTML = "";
  };

  const onKey = (e) => {
    if (e.key === "Escape") close();
    else if (e.key === "ArrowLeft" && index > 0) {
      index -= 1;
      confirmScope = false;
      render();
    } else if (e.key === "ArrowRight" && index < items.length - 1) {
      index += 1;
      confirmScope = false;
      render();
    }
  };
  document.addEventListener("keydown", onKey);

  const render = () => {
    const it = items[index];
    if (!it) {
      close();
      return;
    }
    const sizeInfo = it.width && it.height ? `${it.width}×${it.height} · ` : "";
    const bytesInfo = formatBytes(it.local_size || it.ps5_size);

    root.innerHTML = `
      <div class="lightbox-backdrop">
        <div class="lightbox-top">
          <div>
            <div style="font-weight:700;font-size:15px">${esc(it.game_name)}</div>
            <div class="tabular" style="font-size:12px;color:var(--text-dim);margin-top:2px">
              ${esc(formatDateTime(it.captured_at))} · ${esc(sizeInfo)}${esc(bytesInfo)}
              ${!it.archived && it.ps5_exists ? " · 仅主机（播放时将临时拉取）" : ""}
            </div>
          </div>
          <button class="icon-btn" id="lb-close" aria-label="关闭">${uiIcons.close}</button>
        </div>

        <div class="lightbox-stage">
          ${index > 0 ? `<button class="lightbox-nav prev" id="lb-prev" aria-label="上一张">${uiIcons.back}</button>` : ""}
          ${
            it.kind === "video"
              ? `<video class="lightbox-media" src="${esc(it.file_url)}" poster="${esc(it.thumb_url)}" controls playsinline autoplay></video>`
              : `<img class="lightbox-media" src="${esc(it.file_url)}" alt="${esc(it.filename)}" />`
          }
          ${index < items.length - 1 ? `<button class="lightbox-nav next" id="lb-next" aria-label="下一张">${uiIcons.next}</button>` : ""}
        </div>

        <div class="lightbox-bottom">
          <div style="font-size:12px;color:var(--text-dim)" class="tabular">${index + 1} / ${items.length}</div>
          <div class="lightbox-actions">
            ${
              confirmScope
                ? `<div class="delete-menu">
                    <span style="font-size:12px;color:#ffb4bc">选择删除范围：</span>
                    ${it.archived ? `<button class="btn-glass" style="padding:6px 12px;font-size:12px" data-del="nas">仅删 NAS</button>` : ""}
                    ${it.ps5_exists ? `<button class="btn-danger-ghost" style="padding:6px 12px;font-size:12px" data-del="ps5">仅删 PS5</button>` : ""}
                    <button class="btn-danger-ghost" style="padding:6px 12px;font-size:12px" data-del="both">两边都删</button>
                    <button class="btn-glass" style="padding:6px 10px;font-size:12px" id="lb-del-cancel">取消</button>
                  </div>`
                : `<button class="btn-glass" id="lb-fav">${uiIcons.star(it.favorited)} <span>${it.favorited ? "已收藏" : "收藏"}</span></button>
                   <a class="btn-glass" style="text-decoration:none" href="${esc(it.download_url)}" download>${uiIcons.download} <span>下载</span></a>
                   <button class="btn-danger-ghost" id="lb-del-toggle">${uiIcons.trash} <span>删除</span></button>`
            }
          </div>
        </div>
      </div>
    `;

    root.querySelector("#lb-close")?.addEventListener("click", close);
    root.querySelector(".lightbox-backdrop")?.addEventListener("click", (e) => {
      if (e.target.classList.contains("lightbox-backdrop") || e.target.classList.contains("lightbox-stage")) close();
    });
    root.querySelector("#lb-prev")?.addEventListener("click", () => {
      index -= 1;
      confirmScope = false;
      render();
    });
    root.querySelector("#lb-next")?.addEventListener("click", () => {
      index += 1;
      confirmScope = false;
      render();
    });
    root.querySelector("#lb-fav")?.addEventListener("click", async () => {
      try {
        const res = await api.setFavorite(it.id, !it.favorited);
        it.favorited = res.favorited;
        render();
        onMutated?.();
      } catch (err) {
        showToast(err.message);
      }
    });
    root.querySelector("#lb-del-toggle")?.addEventListener("click", () => {
      confirmScope = true;
      render();
    });
    root.querySelector("#lb-del-cancel")?.addEventListener("click", () => {
      confirmScope = false;
      render();
    });
    root.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", async () => {
        const scope = btn.dataset.del;
        btn.disabled = true;
        try {
          await api.deleteMedia(it.id, scope);
          showToast("已删除");
          if (scope === "ps5") {
            it.ps5_exists = false;
          } else {
            items.splice(index, 1);
            if (index >= items.length) index = Math.max(0, items.length - 1);
          }
          confirmScope = false;
          onMutated?.();
          if (!items.length) close();
          else render();
        } catch (err) {
          showToast(`删除失败：${err.message}`);
          btn.disabled = false;
        }
      });
    });
  };

  render();
}
