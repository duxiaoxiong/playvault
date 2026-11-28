/** PlayVault SPA router, status header, and module orchestrator. */

import { api } from "./api.js";
import { openStorageDrawer } from "./components/storage_drawer.js";
import { brandLogoSvg, navIconSvg, uiIcons } from "./icons.js";
import { formatRelativeTime, showToast } from "./utils.js";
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

const gamesView = createGamesView({
  setHeroBackdrop,
  navigateToTrophySet: (setId) => switchTab("trophies", { setId }),
  navigateToMedia: (titleId) => switchTab("media", { titleId }),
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
    mainEl.innerHTML = `<div class="empty-state">加载失败：${err.message}</div>`;
  }
}

function updateTopbarStatus(st) {
  latestStatus = st;
  const pill = document.getElementById("console-status-pill");
  const txt = pill.querySelector(".status-text");
  pill.classList.toggle("online", Boolean(st.online));
  pill.classList.toggle("playing", Boolean(st.online && st.current_title));

  if (st.online && st.current_game_name) {
    txt.textContent = `游玩中 · ${st.current_game_name}`;
  } else if (st.online) {
    txt.textContent = "PS5 在线";
  } else {
    txt.textContent = st.last_sync_at ? `离线 · 同步于 ${formatRelativeTime(st.last_sync_at)}` : "PS5 离线";
  }

  const syncBtn = document.getElementById("btn-sync");
  syncBtn.classList.toggle("spinning", Boolean(st.syncing));

  const p = st.profile || {};
  document.getElementById("profile-name").textContent = p.username || "Player";
  const avEl = document.getElementById("profile-avatar");
  if (p.avatar_url) {
    avEl.innerHTML = `<img src="${p.avatar_url}" alt="${p.username}" />`;
  } else {
    avEl.textContent = (p.username || "P").slice(0, 1).toUpperCase();
  }

  const lv = st.trophy_level || { level: 1, tier: "bronze" };
  const lvEl = document.getElementById("profile-level");
  lvEl.textContent = `Lv.${lv.level}`;
  lvEl.className = `level-badge tier-${lv.tier}`;

  gamesView.setOnline(Boolean(st.online));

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

document.querySelectorAll("[data-tab]").forEach((btn) => {
  btn.addEventListener("click", () => switchTab(btn.dataset.tab));
});

document.getElementById("brand-link").addEventListener("click", (e) => {
  e.preventDefault();
  switchTab("games");
});

document.getElementById("profile-pill").addEventListener("click", () => switchTab("trophies"));

document.getElementById("btn-sync").addEventListener("click", async () => {
  try {
    const res = await api.triggerSync();
    showToast(res.started ? "正在从 PS5 增量同步…" : "同步已在运行中");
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
  if (currentTab === "games") gamesView.onKeyDown(e);
});

(async function init() {
  const hash = (window.location.hash || "").replace("#", "");
  const initialTab = ["games", "trophies", "media"].includes(hash) ? hash : "games";
  await pollStatus();
  await switchTab(initialTab);
  setInterval(pollStatus, 8000);
})();
