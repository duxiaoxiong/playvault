/** PlayVault SPA hash router, status/profile popovers, adaptive polling, and keyboard orchestration. */

import { api, getViewUid, setViewUid } from "./api.js";
import { openConnectionModal } from "./components/connection_modal.js";
import { openStorageDrawer } from "./components/storage_drawer.js";
import { brandLogoSvg, navIconSvg, uiIcons } from "./icons.js";
import { getResolvedLang, onLangChange, t } from "./i18n.js";
import { hasActiveOverlay, pushOverlay, removeOverlay } from "./overlay.js";
import { applyTheme, getTheme, syncThemeFromServer } from "./theme.js";
import { esc, formatRelativeTime, showToast } from "./utils.js";
import { createGamesView } from "./views/games.js";
import { createMediaView } from "./views/media.js";
import { createProgressView } from "./views/progress.js";
import { createTrophiesView } from "./views/trophies.js";

const mainEl = document.getElementById("main-content");
const backdropEl = document.getElementById("hero-backdrop");
const imgA = document.getElementById("hero-img-a");
const imgB = document.getElementById("hero-img-b");
let activeImgLayer = 0;
let currentHeroUrl = "";
let heroGen = 0;

function setHeroBackdrop(url, dimmed = false) {
  backdropEl.classList.toggle("dimmed", Boolean(dimmed));
  if (!url) {
    heroGen += 1;
    imgA.classList.remove("visible");
    imgB.classList.remove("visible");
    currentHeroUrl = "";
    return;
  }
  if (url === currentHeroUrl) return;
  currentHeroUrl = url;
  heroGen += 1;
  const myGen = heroGen;
  const next = activeImgLayer === 0 ? imgB : imgA;
  const prev = activeImgLayer === 0 ? imgA : imgB;
  activeImgLayer = activeImgLayer === 0 ? 1 : 0;

  next.onload = () => {
    if (myGen !== heroGen) return;
    next.classList.add("visible");
    prev.classList.remove("visible");
  };
  next.onerror = () => {
    if (myGen !== heroGen) return;
    next.classList.remove("visible");
  };
  next.src = url;
  if (next.complete && next.naturalWidth > 0) {
    next.classList.add("visible");
    prev.classList.remove("visible");
  }
}

// Static chrome SVG injection
document.getElementById("brand-mark").innerHTML = brandLogoSvg();
document.getElementById("btn-sync").innerHTML = uiIcons.sync;
document.getElementById("btn-storage").innerHTML = uiIcons.storage;
document.querySelectorAll(".dock-icon").forEach((el) => {
  el.innerHTML = navIconSvg(el.dataset.icon);
});

// Keep exact sticky topbar height synced to CSS variable (zero gap/overlap across notch & desktop)
const topbarEl = document.querySelector(".topbar");
function syncTopbarHeight() {
  if (!topbarEl) return;
  const h = Math.round(topbarEl.getBoundingClientRect().height);
  if (h > 0) document.documentElement.style.setProperty("--pv-topbar-h", `${h}px`);
}
syncTopbarHeight();
if (topbarEl && typeof ResizeObserver !== "undefined") {
  new ResizeObserver(syncTopbarHeight).observe(topbarEl);
}
window.addEventListener("resize", syncTopbarHeight, { passive: true });

let currentTab = "games";
let currentRouteKey = "games";
let latestStatus = null;
let nasReachable = true;
let wasSyncing = false;
let lastDataRev = null;
let lastSyncId = null;
let onboardingShown = false;
let pollTimer = null;
let pollInFlight = false;
let statusPopoverOpen = false;
const scrollByRoute = new Map();

function stageLabel(stage) {
  if (!stage) return "";
  const key = `status.stage_${stage}`;
  const translated = t(key);
  return translated === key ? stage : translated;
}

function parseRoute(hashStr) {
  const raw = String(hashStr || "").replace(/^#/, "").trim();
  if (!raw) return { tab: "games", opts: { library: false } };
  const qIdx = raw.indexOf("?");
  const pathPart = qIdx >= 0 ? raw.slice(0, qIdx) : raw;
  const queryPart = qIdx >= 0 ? raw.slice(qIdx + 1) : "";
  const params = new URLSearchParams(queryPart);
  const segs = pathPart.split("/").filter(Boolean);
  const head = segs[0] || "games";

  if (head === "trophies") {
    const setId = segs[1] ? decodeURIComponent(segs[1]) : null;
    const focusRaw = Number(params.get("focus") || 0);
    return {
      tab: "trophies",
      opts: {
        setId,
        filter: params.get("filter") || undefined,
        sort: params.get("sort") || undefined,
        group: params.get("group") || undefined,
        focusTrophyId: focusRaw > 0 ? focusRaw : null,
      },
    };
  }

  if (head === "media") {
    return {
      tab: "media",
      opts: {
        titleId: params.get("title") || "",
        mode: params.get("mode") || "all",
        avail: params.get("avail") || "all",
        sort: params.get("sort") || "newest",
        q: params.get("q") || "",
      },
    };
  }

  if (head === "progress") {
    const titleId = segs[1] ? decodeURIComponent(segs[1]) : "";
    if (!titleId) return { tab: "games", opts: { library: false } };
    return {
      tab: "progress",
      opts: {
        titleId,
        tab: params.get("tab") || undefined,
        cat: params.get("cat") || "all",
        status: params.get("status") || "all",
      },
    };
  }

  if (head === "games") {
    const sub = segs[1] ? decodeURIComponent(segs[1]) : "";
    if (sub === "library") {
      return { tab: "games", opts: { library: true } };
    }
    return {
      tab: "games",
      opts: { library: false, selectedTitleId: sub || undefined },
    };
  }

  return { tab: "games", opts: { library: false } };
}

function commitRouteHash(fragment, { replace = false } = {}) {
  const clean = String(fragment || "games").replace(/^#/, "");
  const nextHash = `#${clean}`;
  if (clean === currentRouteKey && window.location.hash === nextHash) return;
  scrollByRoute.set(currentRouteKey, window.scrollY);
  currentRouteKey = clean;
  if (window.location.hash === nextHash) return;
  try {
    if (replace) {
      window.history.replaceState({ playvaultRoute: clean }, "", nextHash);
    } else {
      window.history.pushState({ playvaultRoute: clean }, "", nextHash);
    }
  } catch {
    window.location.hash = nextHash;
  }
}

function applyChromeI18n() {
  document.documentElement.lang = getResolvedLang() === "zh" ? "zh-CN" : "en";
  document.querySelectorAll("[data-i18n]").forEach((el) => {
    el.textContent = t(el.dataset.i18n);
  });
  document.querySelectorAll("[data-i18n-aria]").forEach((el) => {
    const label = t(el.dataset.i18nAria);
    el.setAttribute("aria-label", label);
    el.title = label;
  });
  const syncBtn = document.getElementById("btn-sync");
  if (syncBtn) {
    syncBtn.title = t("nav.sync_title");
    syncBtn.setAttribute("aria-label", t("nav.sync_title"));
  }
  const storageBtn = document.getElementById("btn-storage");
  if (storageBtn) {
    storageBtn.title = t("nav.storage_title");
    storageBtn.setAttribute("aria-label", t("nav.storage_title"));
  }
  const profBtn = document.getElementById("profile-pill");
  if (profBtn) profBtn.title = t("nav.profile_title");
  if (latestStatus) updateTopbarStatus(latestStatus);
}

const openConn = () =>
  openConnectionModal({
    onSaved: async () => {
      await pollStatus();
      await refreshActiveView();
    },
  });

const gamesView = createGamesView({
  setHeroBackdrop,
  navigateToTrophySet: (setId) => switchTab("trophies", { setId }),
  navigateToMedia: (titleId) => switchTab("media", { titleId }),
  navigateToProgress: (titleId) => switchTab("progress", { titleId }),
  onOpenConnection: openConn,
  onRouteChange: (frag) => {
    if (currentTab === "games") commitRouteHash(frag, { replace: false });
  },
});

const trophiesView = createTrophiesView({
  setHeroBackdrop,
  navigateToGame: (tid) => switchTab("games", { library: false, selectedTitleId: tid }),
  navigateToMedia: (tid) => switchTab("media", { titleId: tid }),
  navigateToProgress: (tid) => switchTab("progress", { titleId: tid }),
  getStatusData: () => latestStatus,
  onRouteChange: (frag) => {
    if (currentTab === "trophies") commitRouteHash(frag, { replace: false });
  },
});

const progressView = createProgressView({
  setHeroBackdrop,
  navigateToGames: (tid) => switchTab("games", { library: false, selectedTitleId: tid }),
  navigateToTrophySet: (setId, extra = {}) => switchTab("trophies", { setId, ...extra }),
  navigateToMedia: (tid) => switchTab("media", { titleId: tid }),
  getStatusData: () => latestStatus,
  onRouteChange: (frag) => {
    if (currentTab === "progress") commitRouteHash(frag, { replace: false });
  },
});

const mediaView = createMediaView({
  setHeroBackdrop,
  getStatusData: () => latestStatus,
  onRouteChange: (frag) => {
    if (currentTab === "media") commitRouteHash(frag, { replace: false });
  },
});

function updateNavIndicators() {
  const navTab = currentTab === "progress" ? "games" : currentTab;
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === navTab);
  });
}

function renderSkeletonHtml() {
  return `
    <div class="skeleton-wrap" aria-busy="true">
      <div class="skeleton-bar skeleton-w-lg"></div>
      <div class="skeleton-grid">
        <div class="skeleton-card"></div>
        <div class="skeleton-card"></div>
        <div class="skeleton-card"></div>
      </div>
    </div>`;
}

async function switchTab(tab, opts = {}, { historyMode = "push", restoreScroll = false } = {}) {
  closeAllPopovers();
  scrollByRoute.set(currentRouteKey, window.scrollY);
  currentTab = tab;
  document.body.dataset.view = tab;
  document.body.classList.toggle("is-progress-view", tab === "progress");
  if (tab !== "progress") {
    document.body.classList.remove("is-gta6-theme", "pv-sub-hidden");
    delete document.body.dataset.gta6Tone;
  }
  document.body.classList.toggle("is-editorial-view", tab === "progress" || tab === "trophies" || tab === "media");
  updateNavIndicators();

  let skelTimer = setTimeout(() => {
    if (currentTab === tab) mainEl.innerHTML = renderSkeletonHtml();
  }, 130);

  try {
    if (tab === "games") {
      await gamesView.mount(mainEl, latestStatus, opts);
      const frag = gamesView.getRouteFragment();
      commitRouteHash(frag, { replace: historyMode === "replace" });
    } else if (tab === "progress") {
      await progressView.mount(mainEl, opts);
      const frag = progressView.getRouteFragment();
      commitRouteHash(frag, { replace: historyMode === "replace" });
    } else if (tab === "trophies") {
      await trophiesView.mount(mainEl, opts);
      const frag = trophiesView.getRouteFragment();
      commitRouteHash(frag, { replace: historyMode === "replace" });
    } else {
      await mediaView.mount(mainEl, opts);
      const frag = mediaView.getRouteFragment();
      commitRouteHash(frag, { replace: historyMode === "replace" });
    }

    if (restoreScroll && scrollByRoute.has(currentRouteKey)) {
      window.scrollTo({ top: scrollByRoute.get(currentRouteKey), behavior: "instant" });
    } else if (historyMode !== "replace") {
      window.scrollTo({ top: 0, behavior: "instant" });
    }
  } catch (err) {
    if (err?.name === "AbortError") return;
    mainEl.innerHTML = `
      <div class="empty-state">
        <p>${esc(t("toast.load_fail", { msg: err.message }))}</p>
        <button type="button" class="btn-glass" id="btn-view-retry" style="margin-top:14px">${esc(
          t("common.retry")
        )}</button>
      </div>`;
    mainEl.querySelector("#btn-view-retry")?.addEventListener("click", () => {
      switchTab(tab, opts, { historyMode: "replace", restoreScroll: false });
    });
  } finally {
    clearTimeout(skelTimer);
  }
}

async function doTriggerSync() {
  if (latestStatus && latestStatus.configured === false) {
    openConn();
    return;
  }
  if (latestStatus && !latestStatus.online) {
    showToast(t("toast.sync_offline"));
    return;
  }
  try {
    const res = await api.triggerSync();
    if (res.started) {
      showToast(t("toast.sync_started"));
    } else if (res.reason === "console_offline") {
      showToast(t("toast.sync_offline"));
    } else {
      showToast(t("toast.sync_running"));
    }
    await pollStatus();
  } catch (err) {
    showToast(err.message);
  }
}

function closeStatusPopover() {
  statusPopoverOpen = false;
  const root = document.getElementById("status-popover-root");
  const pill = document.getElementById("console-status-pill");
  if (root) root.innerHTML = "";
  if (pill) pill.setAttribute("aria-expanded", "false");
}

function renderStatusPopover() {
  const root = document.getElementById("status-popover-root");
  const pill = document.getElementById("console-status-pill");
  if (!root || !statusPopoverOpen) return;
  const st = latestStatus || {};
  const run = st.last_sync;
  let warnCount = 0;
  if (run?.summary_json) {
    try {
      const parsed = JSON.parse(run.summary_json);
      warnCount = Array.isArray(parsed?.warnings) ? parsed.warnings.length : 0;
    } catch {
      warnCount = 0;
    }
  }
  const runStatusKey = run?.status ? `status.run_${run.status}` : "";
  const runStatusText = run?.status
    ? t(runStatusKey) === runStatusKey
      ? run.status
      : t(runStatusKey)
    : t("fmt.none");
  const usesHelper = st.capabilities?.provider === "ava1";
  const modeLabel = t(usesHelper ? "conn.mode_ava1" : "conn.mode_ftp");
  const helper = st.helper;
  const helperText = (() => {
    if (!helper) return "";
    if (helper.state === "reachable") return t("status.helper_reachable", { ver: helper.version || "?" });
    if (helper.state === "not_paired") return t("status.helper_not_paired");
    if (helper.state === "pairing_required") return t("status.helper_pairing_required");
    if (helper.state === "identity_mismatch") return t("status.helper_identity_mismatch");
    if (helper.state === "protocol_incompatible") return t("status.helper_protocol_incompatible");
    if (helper.state === "probe_missing") return t("status.helper_probe_missing");
    if (helper.state === "invalid_address") return t("status.helper_invalid_address");
    return t("status.helper_unreachable");
  })();
  const helperColor =
    helper?.state === "reachable"
      ? "var(--ok)"
      : helper?.state === "identity_mismatch" || helper?.state === "protocol_incompatible"
        ? "var(--danger)"
        : "var(--warn)";

  if (pill) pill.setAttribute("aria-expanded", "true");
  root.innerHTML = `
    <div class="header-popover status-popover" role="dialog" aria-label="${esc(t("status.pop_title"))}">
      <div class="header-popover-title">${esc(t("status.pop_title"))}</div>
      <div class="status-pop-rows">
        <div class="status-pop-row">
          <span>${esc(t("status.pop_service"))}</span>
          <strong style="color:${nasReachable ? "var(--ok)" : "var(--danger)"}">${esc(
    nasReachable ? t("status.pop_service_ok") : t("status.service_unreachable")
  )}</strong>
        </div>
        <div class="status-pop-row">
          <span>${esc(t("status.pop_ps5"))}</span>
          <strong>${esc(
            st.online && st.current_game_name
              ? t("status.playing", { game: st.current_game_name })
              : st.online
              ? t("status.online")
              : t("status.offline")
          )}</strong>
        </div>
        ${
          helper && (!usesHelper || helper.state !== "reachable" || !st.online)
            ? `<div class="status-pop-row">
                <span>${esc(t("status.pop_helper"))}</span>
                <strong style="color:${helperColor}">${esc(helperText)}</strong>
              </div>`
            : ""
        }
        <div class="status-pop-row">
          <span>${esc(t("status.pop_provider"))}</span>
          <span>${esc(modeLabel)}</span>
        </div>
        <div class="status-pop-row">
          <span>${esc(t("status.pop_last_ok"))}</span>
          <span>${esc(st.last_success_sync_at ? formatRelativeTime(st.last_success_sync_at) : t("fmt.none"))}</span>
        </div>
        <div class="status-pop-row">
          <span>${esc(t("status.pop_last_run"))}</span>
          <span>${esc(runStatusText)}</span>
        </div>
      </div>

      ${
        st.syncing && st.sync_stage
          ? `<div class="status-pop-note syncing">${esc(
              t("status.pop_stage", { stage: stageLabel(st.sync_stage) })
            )}</div>`
          : ""
      }
      ${
        st.last_error
          ? `<div class="status-pop-note error">${esc(t("status.pop_error", { msg: st.last_error }))}</div>`
          : ""
      }
      ${
        warnCount > 0
          ? `<div class="status-pop-note warn">${esc(t("status.pop_warnings", { count: warnCount }))}</div>`
          : ""
      }

      <div class="status-pop-actions">
        <button type="button" class="btn-primary-ps" id="spop-sync" ${
          st.syncing ? "disabled" : ""
        } style="flex:1;padding:8px 12px;font-size:12px">
          ${esc(st.syncing ? t("drawer.syncing") : t("drawer.sync_now"))}
        </button>
        <button type="button" class="btn-glass" id="spop-conn" style="padding:8px 12px;font-size:12px">
          ${esc(t("status.pop_conn_btn"))}
        </button>
      </div>
    </div>`;

  root.querySelector("#spop-sync")?.addEventListener("click", async () => {
    closeStatusPopover();
    await doTriggerSync();
  });
  root.querySelector("#spop-conn")?.addEventListener("click", () => {
    closeStatusPopover();
    openConn();
  });
}

function toggleStatusPopover() {
  if (!latestStatus) {
    pollStatus();
    return;
  }
  if (latestStatus.configured === false) {
    openConn();
    return;
  }
  closeProfilePopover();
  if (statusPopoverOpen) {
    closeStatusPopover();
  } else {
    statusPopoverOpen = true;
    renderStatusPopover();
  }
}

function updateTopbarStatus(st) {
  nasReachable = true;
  const prevSyncing = wasSyncing;
  const prevRev = lastDataRev;
  const prevSyncId = lastSyncId;

  latestStatus = st;
  if (st.ui_theme) syncThemeFromServer(st.ui_theme);

  const pill = document.getElementById("console-status-pill");
  const txt = pill.querySelector(".status-text");
  const isConfigured = st.configured !== false;
  pill.classList.remove("nas-down");
  pill.classList.toggle("online", Boolean(st.online));
  pill.classList.toggle("playing", Boolean(st.online && st.current_title));
  pill.classList.toggle("syncing", Boolean(st.syncing));

  if (!isConfigured) {
    txt.textContent = t("status.unconfigured");
    pill.dataset.short = t("status.short_offline");
  } else if (st.syncing) {
    const stg = stageLabel(st.sync_stage);
    txt.textContent = stg || t("drawer.syncing");
    pill.dataset.short = t("status.short_syncing");
  } else if (st.online && st.current_game_name) {
    txt.textContent = t("status.playing", { game: st.current_game_name });
    pill.dataset.short = t("status.short_online");
  } else if (st.online) {
    txt.textContent = t("status.online");
    pill.dataset.short = t("status.short_online");
  } else {
    txt.textContent = st.last_sync_at
      ? t("status.offline_synced", { time: formatRelativeTime(st.last_sync_at) })
      : t("status.offline");
    pill.dataset.short = t("status.short_offline");
  }

  const syncBtn = document.getElementById("btn-sync");
  syncBtn.classList.toggle("spinning", Boolean(st.syncing));

  const p = st.profile || {};
  document.getElementById("profile-name").textContent = p.username || "Player";
  const avEl = document.getElementById("profile-avatar");
  if (p.avatar_url) {
    avEl.innerHTML = `<img src="${esc(p.avatar_url)}" alt="${esc(p.username)}" />`;
  } else {
    avEl.textContent = (p.username || "P").slice(0, 1).toUpperCase();
  }

  const lv = st.trophy_level || { level: 1, tier: "bronze" };
  const lvEl = document.getElementById("profile-level");
  lvEl.textContent = `Lv.${lv.level}`;
  lvEl.className = `level-badge tier-${lv.tier}`;

  gamesView.setStatusData(st);

  if (statusPopoverOpen) renderStatusPopover();

  if (!isConfigured && !onboardingShown) {
    onboardingShown = true;
    openConn();
  }

  const finishedSync = prevSyncing && !st.syncing;
  const revChanged = prevRev !== null && st.data_rev !== prevRev;
  const syncIdChanged = prevSyncId !== null && st.last_sync?.id && st.last_sync.id !== prevSyncId && !st.syncing;

  wasSyncing = Boolean(st.syncing);
  lastDataRev = st.data_rev ?? null;
  lastSyncId = st.last_sync?.id ?? null;

  if (finishedSync) {
    if (st.last_sync?.status === "error") {
      showToast(t("toast.sync_failed", { msg: st.last_error || st.last_sync?.error || "" }));
    } else if (st.last_sync?.summary_json) {
      try {
        const s = JSON.parse(st.last_sync.summary_json);
        if (s?.warnings?.length) {
          showToast(t("toast.sync_done_warn", { count: s.warnings.length }));
        } else {
          showToast(t("toast.sync_done"));
        }
      } catch {
        showToast(t("toast.sync_done"));
      }
    } else {
      showToast(t("toast.sync_done"));
    }
    refreshActiveView();
  } else if (revChanged || syncIdChanged) {
    refreshActiveView();
  }
}

async function refreshActiveView() {
  try {
    if (currentTab === "games") await gamesView.refresh(latestStatus);
    else if (currentTab === "progress") await progressView.refresh();
    else if (currentTab === "trophies") await trophiesView.refresh();
    else await mediaView.refresh();
  } catch {
    // keep current DOM if transient refresh fails
  }
}

function scheduleNextPoll(delayMs) {
  clearTimeout(pollTimer);
  pollTimer = setTimeout(pollStatus, delayMs);
}

async function pollStatus() {
  if (pollInFlight) return;
  pollInFlight = true;
  try {
    const st = await api.getStatus();
    updateTopbarStatus(st);
    scheduleNextPoll(st.syncing ? 1500 : 8000);
  } catch {
    nasReachable = false;
    const pill = document.getElementById("console-status-pill");
    if (pill) {
      pill.classList.add("nas-down");
      pill.classList.remove("online", "playing", "syncing");
      const txt = pill.querySelector(".status-text");
      if (txt) txt.textContent = t("status.service_unreachable");
      pill.dataset.short = t("status.short_service_unreachable");
    }
    if (statusPopoverOpen) renderStatusPopover();
    scheduleNextPoll(8000);
  } finally {
    pollInFlight = false;
  }
}

function openRenameModal(uid, currentName) {
  const modalRoot = document.getElementById("modal-root");
  if (!modalRoot) return;
  const close = () => {
    removeOverlay("rename-profile");
    modalRoot.innerHTML = "";
  };
  modalRoot.innerHTML = `
    <div class="modal-backdrop">
      <div class="modal-card modal-card-sm" role="dialog" aria-modal="true" aria-labelledby="rename-title">
        <h3 id="rename-title" style="font-size:18px;font-weight:800;margin-bottom:6px">${esc(
          t("profile.rename_title")
        )}</h3>
        <p style="font-size:13px;color:var(--text-dim);margin-bottom:14px">${esc(t("profile.rename_desc"))}</p>
        <form id="rename-form">
          <input
            type="text"
            class="glass-input"
            id="rename-input"
            value="${esc(currentName)}"
            placeholder="${esc(t("profile.rename_placeholder"))}"
            maxlength="40"
            style="width:100%"
            autofocus
          />
          <div id="rename-err" style="display:none;color:var(--danger);font-size:12px;margin-top:8px"></div>
          <div class="modal-footer" style="margin-top:16px">
            <button type="button" class="btn-glass" id="rename-cancel">${esc(t("common.cancel"))}</button>
            <button type="submit" class="btn-primary-ps" id="rename-save">${esc(t("common.save"))}</button>
          </div>
        </form>
      </div>
    </div>`;

  pushOverlay({
    id: "rename-profile",
    container: modalRoot.querySelector(".modal-card"),
    onClose: close,
  });

  const inp = modalRoot.querySelector("#rename-input");
  const errEl = modalRoot.querySelector("#rename-err");
  const saveBtn = modalRoot.querySelector("#rename-save");
  inp?.focus();
  inp?.select();

  modalRoot.querySelector("#rename-cancel")?.addEventListener("click", close);
  modalRoot.querySelector(".modal-backdrop")?.addEventListener("click", (e) => {
    if (e.target.classList.contains("modal-backdrop")) close();
  });

  modalRoot.querySelector("#rename-form")?.addEventListener("submit", async (e) => {
    e.preventDefault();
    const val = (inp?.value || "").trim();
    if (!val) {
      if (errEl) {
        errEl.textContent = t("profile.rename_empty");
        errEl.style.display = "block";
      }
      inp?.focus();
      return;
    }
    if (saveBtn) saveBtn.disabled = true;
    try {
      await api.renameProfile(uid, val);
      close();
      showToast(t("toast.profile_renamed"));
      await pollStatus();
    } catch (err) {
      if (saveBtn) saveBtn.disabled = false;
      if (errEl) {
        errEl.textContent = err.message;
        errEl.style.display = "block";
      }
    }
  });
}

function closeProfilePopover() {
  const root = document.getElementById("profile-popover-root");
  const pill = document.getElementById("profile-pill");
  if (root) root.innerHTML = "";
  if (pill) pill.setAttribute("aria-expanded", "false");
}

function openProfilePopover() {
  const root = document.getElementById("profile-popover-root");
  const pill = document.getElementById("profile-pill");
  const profiles = latestStatus?.profiles || [];
  if (!root || !profiles.length) {
    switchTab("trophies");
    return;
  }
  if (root.innerHTML) {
    closeProfilePopover();
    return;
  }
  closeStatusPopover();
  if (pill) pill.setAttribute("aria-expanded", "true");

  const activeUid = getViewUid() ?? latestStatus?.profile?.uid;
  root.innerHTML = `
    <div class="header-popover profile-popover" role="menu">
      <div class="header-popover-title">${esc(t("profile.menu_title"))}</div>
      <div class="profile-popover-list">
        ${profiles
          .map(
            (pr) => `
            <div class="profile-popover-item ${Number(pr.uid) === Number(activeUid) ? "active" : ""}">
              <button type="button" class="profile-switch-btn" data-select-uid="${pr.uid}">
                <span class="profile-mini-av">${
                  pr.avatar_url
                    ? `<img src="${esc(pr.avatar_url)}" alt="" />`
                    : esc((pr.username || "P").slice(0, 1).toUpperCase())
                }</span>
                <span class="profile-switch-name">${esc(pr.username || "Player")}</span>
              </button>
              <button type="button" class="btn-glass btn-xs" data-rename-uid="${pr.uid}" data-cur-name="${esc(
              pr.username || ""
            )}">
                ${esc(t("profile.rename"))}
              </button>
            </div>`
          )
          .join("")}
      </div>
      <button type="button" class="btn-glass" id="popover-go-trophies" style="width:100%;justify-content:center;padding:7px 10px;font-size:12px">
        ${esc(t("profile.go_trophies"))}
      </button>
    </div>`;

  root.querySelectorAll("[data-select-uid]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = Number(btn.dataset.selectUid);
      closeProfilePopover();
      setViewUid(uid);
      const picked = profiles.find((x) => Number(x.uid) === uid);
      showToast(t("toast.profile_switched", { name: picked?.username || uid }));
      await pollStatus();
      await refreshActiveView();
    });
  });

  root.querySelectorAll("[data-rename-uid]").forEach((btn) => {
    btn.addEventListener("click", () => {
      const uid = Number(btn.dataset.renameUid);
      const curName = btn.dataset.curName || "";
      closeProfilePopover();
      openRenameModal(uid, curName);
    });
  });

  root.querySelector("#popover-go-trophies")?.addEventListener("click", () => {
    closeProfilePopover();
    switchTab("trophies", { setId: null });
  });
}

function closeAllPopovers() {
  closeStatusPopover();
  closeProfilePopover();
}

document.addEventListener("click", (e) => {
  if (!e.target.closest(".profile-anchor")) closeProfilePopover();
  if (!e.target.closest(".status-anchor")) closeStatusPopover();
});

document.querySelectorAll("[data-tab]").forEach((btn) => {
  btn.addEventListener("click", () => {
    const tab = btn.dataset.tab;
    if (tab === "trophies") switchTab("trophies", { setId: null });
    else if (tab === "games") switchTab("games", { library: false });
    else switchTab(tab);
  });
});

document.getElementById("brand-link").addEventListener("click", (e) => {
  e.preventDefault();
  switchTab("games", { library: false });
});

document.getElementById("console-status-pill").addEventListener("click", (e) => {
  e.stopPropagation();
  toggleStatusPopover();
});

document.getElementById("profile-pill").addEventListener("click", (e) => {
  e.stopPropagation();
  openProfilePopover();
});

document.getElementById("btn-sync").addEventListener("click", doTriggerSync);

document.getElementById("btn-storage").addEventListener("click", () => {
  closeAllPopovers();
  openStorageDrawer({
    onChanged: async () => {
      await pollStatus();
      await refreshActiveView();
    },
  });
});

document.addEventListener("keydown", (e) => {
  if (hasActiveOverlay()) return;
  if (statusPopoverOpen || document.getElementById("profile-popover-root")?.innerHTML) {
    if (e.key === "Escape") {
      e.preventDefault();
      closeAllPopovers();
    }
    return;
  }
  if (e.target?.closest?.("input, textarea, select, [contenteditable]")) return;
  if (currentTab === "games") gamesView.onKeyDown(e);
});

function syncFromLocation() {
  if (hasActiveOverlay()) return;
  const targetHash = String(window.location.hash || "").replace(/^#/, "") || "games";
  if (targetHash === currentRouteKey) return;
  const parsed = parseRoute(window.location.hash);
  switchTab(parsed.tab, parsed.opts, { historyMode: "replace", restoreScroll: true });
}

window.addEventListener("popstate", syncFromLocation);
window.addEventListener("hashchange", syncFromLocation);

document.addEventListener("visibilitychange", () => {
  if (document.visibilityState === "visible") {
    pollStatus();
  }
});

onLangChange(() => {
  applyChromeI18n();
  refreshActiveView();
});

(async function init() {
  applyTheme(getTheme(), { persistLocal: false });
  applyChromeI18n();
  const parsed = parseRoute(window.location.hash);
  await pollStatus();
  await switchTab(parsed.tab, parsed.opts, { historyMode: "replace", restoreScroll: false });
})();
