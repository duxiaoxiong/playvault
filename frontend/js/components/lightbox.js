/** Fullscreen cinematic lightbox: partial controls (zero video reset), swipe, zoom & safe delete. */

import { api } from "../api.js";
import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { esc, formatBytes, formatDateTime, showToast } from "../utils.js";

let activeLightboxClose = null;

export function openLightbox(items, startIndex, { onMutated, loadAll, consoleOnline = true } = {}) {
  const root = document.getElementById("lightbox-root");
  if (!root || !items.length) return;
  if (activeLightboxClose) activeLightboxClose();

  let list = [...items];
  let index = Math.max(0, Math.min(startIndex, list.length - 1));
  let confirmStep = ""; // "" | "scope" | "confirm_both"
  let zoomed = false;
  let closed = false;
  let renderedMediaId = null;
  let swipeTouchStart = null;
  let pushedHistory = false;

  if (typeof loadAll === "function") {
    const curId = list[index]?.id;
    Promise.resolve(loadAll())
      .then((fullItems) => {
        if (closed || !Array.isArray(fullItems) || fullItems.length <= list.length) return;
        const nextIdx = fullItems.findIndex((x) => x.id === curId);
        list = fullItems;
        if (nextIdx >= 0) index = nextIdx;
        updateMetaAndActions();
      })
      .catch(() => {});
  }

  const cleanupDom = () => {
    if (closed) return;
    closed = true;
    activeLightboxClose = null;
    const vid = root.querySelector("video");
    if (vid) {
      try {
        vid.pause();
        vid.removeAttribute("src");
        vid.load();
      } catch {
        // ignore
      }
    }
    window.removeEventListener("popstate", onPopState);
    document.removeEventListener("keydown", onNavKey);
    removeOverlay("lightbox");
    root.innerHTML = "";
  };

  const close = () => {
    if (closed) return;
    if (pushedHistory) {
      pushedHistory = false;
      cleanupDom();
      window.history.back();
    } else {
      cleanupDom();
    }
  };
  activeLightboxClose = close;

  const onPopState = () => {
    if (pushedHistory) {
      pushedHistory = false;
      cleanupDom();
    }
  };

  try {
    window.history.pushState({ playvaultLightbox: true }, "", window.location.href);
    pushedHistory = true;
    window.addEventListener("popstate", onPopState);
  } catch {
    pushedHistory = false;
  }

  const onNavKey = (e) => {
    if (closed) return;
    if (e.target.closest("input, textarea, select")) return;
    const isVideoFocused = document.activeElement?.tagName === "VIDEO";
    if (e.key === "ArrowLeft" && !isVideoFocused && index > 0) {
      e.preventDefault();
      index -= 1;
      confirmStep = "";
      zoomed = false;
      renderMediaStage();
      updateMetaAndActions();
    } else if (e.key === "ArrowRight" && !isVideoFocused && index < list.length - 1) {
      e.preventDefault();
      index += 1;
      confirmStep = "";
      zoomed = false;
      renderMediaStage();
      updateMetaAndActions();
    } else if ((e.key === "f" || e.key === "F") && !e.metaKey && !e.ctrlKey) {
      e.preventDefault();
      toggleFavorite();
    }
  };
  document.addEventListener("keydown", onNavKey);

  const curItem = () => list[index] || null;

  const toggleFavorite = async () => {
    const target = curItem();
    if (!target || closed) return;
    const targetId = target.id;
    const nextFav = !target.favorited;
    try {
      const res = await api.setFavorite(targetId, nextFav);
      if (closed) return;
      target.favorited = res.favorited;
      showToast(t(res.favorited ? "toast.fav_added" : "toast.fav_removed"));
      updateMetaAndActions();
      onMutated?.();
    } catch (err) {
      if (!closed) showToast(err.message);
    }
  };

  const executeDelete = async (scope) => {
    const target = curItem();
    if (!target || closed) return;
    const targetId = target.id;
    root.querySelectorAll("[data-del], #lb-del-confirm-both").forEach((b) => {
      b.disabled = true;
    });
    try {
      await api.deleteMedia(targetId, scope);
      if (closed) return;
      const msgKey =
        scope === "both" ? "toast.deleted_both" : scope === "ps5" ? "toast.deleted_ps5" : "toast.deleted_nas";
      showToast(t(msgKey));

      const targetIdx = list.findIndex((x) => x.id === targetId);
      if (scope === "ps5") {
        if (targetIdx >= 0) {
          list[targetIdx].ps5_exists = false;
          if (!list[targetIdx].archived) {
            list.splice(targetIdx, 1);
          }
        }
      } else if (targetIdx >= 0) {
        list.splice(targetIdx, 1);
      }

      confirmStep = "";
      onMutated?.();
      if (!list.length) {
        close();
        return;
      }
      if (index >= list.length) index = Math.max(0, list.length - 1);
      renderMediaStage();
      updateMetaAndActions();
    } catch (err) {
      if (!closed) {
        showToast(`${t("toast.load_fail", { msg: err.message })}`);
        updateMetaAndActions();
      }
    }
  };

  const renderShell = () => {
    root.innerHTML = `
      <div class="lightbox-backdrop">
        <div class="lightbox-top">
          <div id="lb-top-meta"></div>
          <div style="display:flex;gap:8px;align-items:center">
            <button type="button" class="icon-btn" id="lb-zoom" aria-label="${esc(t("lb.zoom"))}" style="display:none">${uiIcons.zoom}</button>
            <button type="button" class="icon-btn" id="lb-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
        </div>
        <div class="lightbox-stage" id="lb-stage"></div>
        <div class="lightbox-bottom">
          <div id="lb-counter" style="font-size:12px;color:var(--text-dim)" class="tabular"></div>
          <div id="lb-actions" class="lightbox-actions"></div>
        </div>
      </div>
    `;

    pushOverlay({
      id: "lightbox",
      container: root.querySelector(".lightbox-backdrop"),
      isLightbox: true,
      onClose: close,
    });

    root.querySelector("#lb-close")?.addEventListener("click", close);
    root.querySelector("#lb-zoom")?.addEventListener("click", () => {
      const it = curItem();
      if (!it || it.kind === "video") return;
      zoomed = !zoomed;
      root.querySelector(".lightbox-media")?.classList.toggle("zoomed", zoomed);
      root.querySelector("#lb-zoom")?.classList.toggle("active", zoomed);
    });

    const stage = root.querySelector("#lb-stage");
    stage?.addEventListener("click", (e) => {
      if (e.target.id === "lb-stage") close();
    });

    // Touch swipe navigation inside stage (avoiding 24px OS edge-back gestures)
    stage?.addEventListener("touchstart", (e) => {
      if (zoomed || e.touches.length !== 1) return;
      const touch = e.touches[0];
      if (touch.clientX < 24 || touch.clientX > window.innerWidth - 24) return;
      swipeTouchStart = { x: touch.clientX, y: touch.clientY };
    }, { passive: true });

    stage?.addEventListener("touchend", (e) => {
      if (!swipeTouchStart || zoomed || e.changedTouches.length !== 1) return;
      const touch = e.changedTouches[0];
      const dx = touch.clientX - swipeTouchStart.x;
      const dy = touch.clientY - swipeTouchStart.y;
      swipeTouchStart = null;
      if (Math.abs(dx) < 56 || Math.abs(dx) < Math.abs(dy) * 1.4) return;
      if (dx < 0 && index < list.length - 1) {
        index += 1;
        confirmStep = "";
        zoomed = false;
        renderMediaStage();
        updateMetaAndActions();
      } else if (dx > 0 && index > 0) {
        index -= 1;
        confirmStep = "";
        zoomed = false;
        renderMediaStage();
        updateMetaAndActions();
      }
    }, { passive: true });
  };

  const renderMediaStage = () => {
    const it = curItem();
    const stage = root.querySelector("#lb-stage");
    if (!it || !stage) {
      close();
      return;
    }
    renderedMediaId = it.id;
    const isVideo = it.kind === "video";
    const zoomBtn = root.querySelector("#lb-zoom");
    if (zoomBtn) {
      zoomBtn.style.display = isVideo ? "none" : "inline-flex";
      zoomBtn.classList.toggle("active", zoomed);
    }

    const consoleOffline = !it.archived && it.ps5_exists && !consoleOnline;

    stage.innerHTML = `
      ${index > 0 ? `<button type="button" class="lightbox-nav prev" id="lb-prev" aria-label="${esc(t("lb.prev"))}">${uiIcons.back}</button>` : ""}
      <div class="lb-media-wrap">
        <div class="lb-loader" id="lb-loader" style="${consoleOffline ? "display:none" : ""}">
          <span class="spinner-ring"></span>
          <span>${esc(isVideo && !it.archived ? t("lb.loading_video") : t("common.loading"))}</span>
        </div>
        <div class="lb-error-box" id="lb-error" style="${consoleOffline ? "display:flex" : "display:none"}">
          <div>${esc(consoleOffline ? t("lb.load_err_offline") : t("lb.load_err_generic"))}</div>
          <button type="button" class="btn-glass btn-xs" id="lb-retry">${esc(t("lb.retry"))}</button>
        </div>
        ${
          isVideo
            ? `<video class="lightbox-media" id="lb-media-el" src="${consoleOffline ? "" : esc(it.file_url)}" poster="${esc(it.thumb_url)}" controls playsinline autoplay style="${consoleOffline ? "display:none" : ""}"></video>`
            : `<img class="lightbox-media ${zoomed ? "zoomed" : ""}" id="lb-media-el" src="${esc(it.file_url)}" alt="${esc(it.filename)}" />`
        }
      </div>
      ${index < list.length - 1 ? `<button type="button" class="lightbox-nav next" id="lb-next" aria-label="${esc(t("lb.next"))}">${uiIcons.next}</button>` : ""}
    `;

    stage.querySelector("#lb-prev")?.addEventListener("click", () => {
      index -= 1;
      confirmStep = "";
      zoomed = false;
      renderMediaStage();
      updateMetaAndActions();
    });
    stage.querySelector("#lb-next")?.addEventListener("click", () => {
      index += 1;
      confirmStep = "";
      zoomed = false;
      renderMediaStage();
      updateMetaAndActions();
    });

    const loader = stage.querySelector("#lb-loader");
    const errBox = stage.querySelector("#lb-error");
    const mediaEl = stage.querySelector("#lb-media-el");

    const hideLoader = () => {
      if (loader) loader.style.display = "none";
    };
    const showError = () => {
      hideLoader();
      if (errBox) errBox.style.display = "flex";
    };

    if (mediaEl) {
      if (isVideo) {
        mediaEl.addEventListener("loadeddata", hideLoader);
        mediaEl.addEventListener("canplay", hideLoader);
        mediaEl.addEventListener("waiting", () => {
          if (loader && errBox?.style.display === "none") loader.style.display = "flex";
        });
        mediaEl.addEventListener("playing", hideLoader);
        mediaEl.addEventListener("error", showError);
      } else {
        if (mediaEl.complete && mediaEl.naturalWidth > 0) hideLoader();
        mediaEl.addEventListener("load", hideLoader);
        mediaEl.addEventListener("error", showError);
        mediaEl.addEventListener("dblclick", () => {
          zoomed = !zoomed;
          mediaEl.classList.toggle("zoomed", zoomed);
          zoomBtn?.classList.toggle("active", zoomed);
        });
      }
    }

    stage.querySelector("#lb-retry")?.addEventListener("click", () => {
      if (errBox) errBox.style.display = "none";
      if (loader) loader.style.display = "flex";
      if (mediaEl) {
        mediaEl.style.display = "";
        mediaEl.src = it.file_url + `?t=${Date.now()}`;
        if (isVideo) mediaEl.load();
      }
    });
  };

  const updateMetaAndActions = () => {
    const it = curItem();
    if (!it || closed) return;
    if (renderedMediaId !== it.id) {
      renderMediaStage();
    }

    const metaEl = root.querySelector("#lb-top-meta");
    const counterEl = root.querySelector("#lb-counter");
    const actEl = root.querySelector("#lb-actions");

    const sizeInfo = it.width && it.height ? `${it.width}×${it.height} · ` : "";
    const bytesInfo = formatBytes(it.local_size || it.ps5_size);
    const consoleHint = !it.archived && it.ps5_exists
      ? ` · ${consoleOnline ? t("lb.console_only_hint") : t("lb.console_offline_hint")}`
      : "";

    if (metaEl) {
      metaEl.innerHTML = `
        <div style="font-weight:700;font-size:15px">${esc(it.game_name)}</div>
        <div class="tabular" style="font-size:12px;color:var(--text-dim);margin-top:2px">
          ${esc(formatDateTime(it.captured_at))} · ${esc(sizeInfo)}${esc(bytesInfo)}${esc(consoleHint)}
        </div>
      `;
    }

    if (counterEl) {
      counterEl.textContent = `${index + 1} / ${list.length}`;
    }

    if (!actEl) return;
    if (confirmStep === "confirm_both") {
      actEl.innerHTML = `
        <div class="delete-menu">
          <button type="button" class="btn-danger-solid btn-xs" id="lb-del-confirm-both">${esc(t("lb.del_confirm_both"))}</button>
          <button type="button" class="btn-glass btn-xs" id="lb-del-cancel">${esc(t("lb.del_cancel"))}</button>
        </div>
      `;
    } else if (confirmStep === "scope") {
      actEl.innerHTML = `
        <div class="delete-menu">
          <span style="font-size:12px;color:#ffb4bc">${esc(t("lb.del_scope"))}</span>
          ${it.archived ? `<button type="button" class="btn-glass btn-xs" data-del="nas">${esc(t("lb.del_nas"))}</button>` : ""}
          ${it.ps5_exists ? `<button type="button" class="btn-danger-ghost btn-xs" data-del="ps5" ${!consoleOnline ? "disabled" : ""}>${esc(t("lb.del_ps5"))}</button>` : ""}
          ${it.ps5_exists ? `<button type="button" class="btn-danger-ghost btn-xs" id="lb-ask-both" ${!consoleOnline ? "disabled" : ""}>${esc(t("lb.del_both"))}</button>` : ""}
          <button type="button" class="btn-glass btn-xs" id="lb-del-cancel">${esc(t("lb.del_cancel"))}</button>
        </div>
      `;
    } else {
      actEl.innerHTML = `
        <button type="button" class="btn-glass" id="lb-fav">${uiIcons.star(it.favorited)} <span>${esc(it.favorited ? t("lb.faved") : t("lb.fav"))}</span></button>
        <a class="btn-glass" style="text-decoration:none" href="${esc(it.download_url)}" download>${uiIcons.download} <span>${esc(t("lb.download"))}</span></a>
        <button type="button" class="btn-danger-ghost" id="lb-del-toggle">${uiIcons.trash} <span>${esc(t("lb.delete"))}</span></button>
      `;
    }

    actEl.querySelector("#lb-fav")?.addEventListener("click", toggleFavorite);
    actEl.querySelector("#lb-del-toggle")?.addEventListener("click", () => {
      confirmStep = "scope";
      updateMetaAndActions();
    });
    actEl.querySelector("#lb-ask-both")?.addEventListener("click", () => {
      confirmStep = "confirm_both";
      updateMetaAndActions();
    });
    actEl.querySelector("#lb-del-cancel")?.addEventListener("click", () => {
      confirmStep = "";
      updateMetaAndActions();
    });
    actEl.querySelectorAll("[data-del]").forEach((btn) => {
      btn.addEventListener("click", () => executeDelete(btn.dataset.del));
    });
    actEl.querySelector("#lb-del-confirm-both")?.addEventListener("click", () => executeDelete("both"));
  };

  renderShell();
  renderMediaStage();
  updateMetaAndActions();
}
