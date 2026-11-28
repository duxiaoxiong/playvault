/** PlayVault SPA router, status header, i18n chrome, multi-user switcher, and onboarding. */

import { api } from "./api.js";
import { openConnectionModal } from "./components/connection_modal.js";
import { openStorageDrawer } from "./components/storage_drawer.js";
import { brandLogoSvg, navIconSvg, uiIcons } from "./icons.js";
import { getResolvedLang, onLangChange, t } from "./i18n.js";
import { applyTheme, getTheme, syncThemeFromServer } from "./theme.js";
import { esc, formatRelativeTime, showToast } from "./utils.js";
import { createGamesView } from "./views/games.js";
import { createMediaView } from "./views/media.js";
import { createTrophiesView } from "./views/trophies.js";

const mainEl = document.getElementById("main-content");
const backdropEl = document.getElementById("hero-backdrop");
const imgA = document.getElementById("hero-img-a");
const imgB = document.getElementById("hero-img-b");
let activeImgLayer = 0;
let currentHeroUrl = "";

function setHeroBackdrop(url, dimmed = false) {
  backdropEl.classList.toggle("dimmed", Boolean(dimmed));
  if (!url) {
    imgA.classList.remove("visible");
    imgB.classList.remove("visible");
    currentHeroUrl = "";
    return;
  }
  if (url === currentHeroUrl) return;
  currentHeroUrl = url;
  const next = activeImgLayer === 0 ? imgB : imgA;
  const prev = activeImgLayer === 0 ? imgA : imgB;
  activeImgLayer = activeImgLayer === 0 ? 1 : 0;
  next.onload = () => {
    next.classList.add("visible");
    prev.classList.remove("visible");
  };
  next.src = url;
}

// Inject crisp SVGs into static chrome
document.getElementById("brand-mark").innerHTML = brandLogoSvg();
document.getElementById("btn-sync").innerHTML = uiIcons.sync;
document.getElementById("btn-storage").innerHTML = uiIcons.storage;
document.querySelectorAll(".dock-icon").forEach((el) => {
  el.innerHTML = navIconSvg(el.dataset.icon);
});

let currentTab = "games";
let latestStatus = null;
let wasSyncing = false;
let onboardingShown = false;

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
  onOpenConnection: openConn,
});
const trophiesView = createTrophiesView({ setHeroBackdrop });
const mediaView = createMediaView({ setHeroBackdrop });

function updateNavIndicators() {
  document.querySelectorAll("[data-tab]").forEach((btn) => {
    btn.classList.toggle("active", btn.dataset.tab === currentTab);
  });
}

async function switchTab(tab, opts = {}) {
  currentTab = tab;
  updateNavIndicators();
  window.history.replaceState(null, "", `#${tab}`);
  try {
    if (tab === "games") await gamesView.mount(mainEl, latestStatus);
    else if (tab === "trophies") await trophiesView.mount(mainEl, opts);
    else await mediaView.mount(mainEl, opts);
  } catch (err) {
    mainEl.innerHTML = `<div class="empty-state">${esc(t("toast.load_fail", { msg: err.message }))}</div>`;
  }
}

function updateTopbarStatus(st) {
  latestStatus = st;
  if (st.ui_theme) syncThemeFromServer(st.ui_theme);
  const pill = document.getElementById("console-status-pill");
  const txt = pill.querySelector(".status-text");
  const isConfigured = st.configured !== false;
  pill.classList.toggle("online", Boolean(st.online));
  pill.classList.toggle("playing", Boolean(st.online && st.current_title));

  if (!isConfigured) {
    txt.textContent = t("status.unconfigured");
  } else if (st.online && st.current_game_name) {
    txt.textContent = t("status.playing", { game: st.current_game_name });
  } else if (st.online) {
    txt.textContent = t("status.online");
  } else {
    txt.textContent = st.last_sync_at
      ? t("status.offline_synced", { time: formatRelativeTime(st.last_sync_at) })
      : t("status.offline");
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

  if (!isConfigured && !onboardingShown) {
    onboardingShown = true;
    openConn();
  }

  if (wasSyncing && !st.syncing) {
    refreshActiveView();
  }
  wasSyncing = Boolean(st.syncing);
}

async function refreshActiveView() {
  try {
    if (currentTab === "games") await gamesView.mount(mainEl, latestStatus);
    else if (currentTab === "trophies") await trophiesView.refresh();
    else await mediaView.refresh();
  } catch {
    // keep current DOM if transient poll fails
  }
}

async function pollStatus() {
  try {
    const st = await api.getStatus();
    updateTopbarStatus(st);
  } catch {
    // quiet retry
  }
}

function closeProfilePopover() {
  const root = document.getElementById("profile-popover-root");
  if (root) root.innerHTML = "";
}

function openProfilePopover() {
  const root = document.getElementById("profile-popover-root");
  const profiles = latestStatus?.profiles || [];
  if (!root || profiles.length <= 1) {
    switchTab("trophies");
    return;
  }
  if (root.innerHTML) {
    closeProfilePopover();
    return;
  }
  const activeUid = latestStatus?.profile?.uid;
  root.innerHTML = `
    <div class="profile-popover" role="menu">
      <div class="profile-popover-title">${esc(t("profile.menu_title"))}</div>
      <div class="profile-popover-list">
        ${profiles
          .map(
            (pr) => `
            <div class="profile-popover-item ${pr.uid === activeUid ? "active" : ""}">
              <button type="button" class="profile-switch-btn" data-select-uid="${pr.uid}">
                <span class="profile-mini-av">${
                  pr.avatar_url
                    ? `<img src="${esc(pr.avatar_url)}" alt="" />`
                    : esc((pr.username || "P").slice(0, 1).toUpperCase())
                }</span>
                <span class="profile-switch-name">${esc(pr.username || "Player")}</span>
              </button>
              <button type="button" class="btn-glass btn-xs" data-rename-uid="${pr.uid}" data-cur-name="${esc(pr.username || "")}">
                ${esc(t("profile.rename"))}
              </button>
            </div>`
          )
          .join("")}
      </div>
      <button type="button" class="btn-glass" id="popover-go-trophies" style="width:100%;justify-content:center;padding:7px 10px;font-size:12px">
        ${esc(t("profile.go_trophies"))}
      </button>
    </div>
  `;

  root.querySelectorAll("[data-select-uid]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = Number(btn.dataset.selectUid);
      closeProfilePopover();
      try {
        await api.selectProfile(uid);
        const picked = profiles.find((x) => x.uid === uid);
        showToast(t("toast.profile_switched", { name: picked?.username || uid }));
        await pollStatus();
        await refreshActiveView();
      } catch (err) {
        showToast(err.message);
      }
    });
  });

  root.querySelectorAll("[data-rename-uid]").forEach((btn) => {
    btn.addEventListener("click", async () => {
      const uid = Number(btn.dataset.renameUid);
      const next = window.prompt(t("profile.rename_prompt"), btn.dataset.curName || "");
      if (!next || !next.trim()) return;
      closeProfilePopover();
      try {
        await api.renameProfile(uid, next.trim());
        showToast(t("toast.profile_renamed"));
        await pollStatus();
      } catch (err) {
        showToast(err.message);
      }
    });
  });

  root.querySelector("#popover-go-trophies")?.addEventListener("click", () => {
    closeProfilePopover();
    switchTab("trophies");
  });
}

document.addEventListener("click", (e) => {
  if (!e.target.closest(".profile-anchor")) closeProfilePopover();
});

document.querySelectorAll("[data-tab]").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.getElementById("brand-link").addEventListener("click", (e) => {
  e.preventDefault();
  switchTab("games");
});

document.getElementById("console-status-pill").addEventListener("click", () => {
  if (latestStatus && latestStatus.configured === false) openConn();
  else openStorageDrawer({ onChanged: async () => { await pollStatus(); await refreshActiveView(); } });
});

document.getElementById("profile-pill").addEventListener("click", (e) => {
  e.stopPropagation();
  openProfilePopover();
});

document.getElementById("btn-sync").addEventListener("click", async () => {
  if (latestStatus && latestStatus.configured === false) {
    openConn();
    return;
  }
  try {
    const res = await api.triggerSync();
    showToast(res.started ? t("toast.sync_started") : t("toast.sync_running"));
    pollStatus();
  } catch (err) {
    showToast(err.message);
  }
});

document.getElementById("btn-storage").addEventListener("click", () => {
  openStorageDrawer({
    onChanged: async () => {
      await pollStatus();
      await refreshActiveView();
    },
  });
});

document.addEventListener("keydown", (e) => {
  if (document.getElementById("lightbox-root").innerHTML) return;
  if (document.getElementById("modal-root").innerHTML) return;
  if (document.getElementById("pin-modal-root").innerHTML) return;
  if (currentTab === "games") gamesView.onKeyDown(e);
});

onLangChange(() => {
  applyChromeI18n();
  refreshActiveView();
});

(async function init() {
  applyTheme(getTheme(), { persistLocal: false });
  applyChromeI18n();
  const hash = (window.location.hash || "").replace("#", "");
  const initialTab = ["games", "trophies", "media"].includes(hash) ? hash : "games";
  await pollStatus();
  await switchTab(initialTab);
  setInterval(pollStatus, 8000);
})();
