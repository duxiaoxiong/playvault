/** Game Progress Hub view: crisp editorial GTA VI compendium (2-row chrome, unified Filter Sheet, tailored density) + universal PS5 goals. */

import { api } from "../api.js";
import { copyShareCardToClipboard, downloadShareCard, renderGta6ShareCard } from "../gta6_share_card.js";
import { trophyGradeSvg, uiIcons } from "../icons.js";
import { getResolvedLang, t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { esc, formatDateTime, formatDuration, formatPlaytime, formatRelativeTime, showToast } from "../utils.js";

const CAT_ICON = {
  vehicles: () => uiIcons.car,
  world: () => uiIcons.mapPin,
  economy: () => uiIcons.dollar,
  activities: () => uiIcons.bolt,
  progress: () => uiIcons.progress,
};

const VALID_TABS = new Set(["overview", "compendium", "tasks", "cheats"]);
const SPOILER_STORAGE_PREFIX = "playvault_spoiler_shield_";
const GTA6_TONE_KEY = "playvault_gta6_tone";

function loadGta6Tone() {
  try {
    return localStorage.getItem(GTA6_TONE_KEY) === "daylight" ? "daylight" : "dusk";
  } catch {
    return "dusk";
  }
}

function saveGta6Tone(tone) {
  try {
    localStorage.setItem(GTA6_TONE_KEY, tone);
  } catch {
    // ignore storage failures
  }
}

const SUN_ICON = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="4"/><path d="M12 2v2m0 16v2M4.93 4.93l1.41 1.41m11.32 11.32 1.41 1.41M2 12h2m16 0h2M4.93 19.07l1.41-1.41m11.32-11.32 1.41-1.41"/></svg>`;
const MOON_ICON = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M21 12.79A9 9 0 1 1 11.21 3 7 7 0 0 0 21 12.79z"/></svg>`;
const SHARE_POSTER_ICON = `<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="3" width="18" height="18" rx="3"/><circle cx="8.5" cy="8.5" r="1.5"/><path d="m21 15-4.5-4.5L7 20"/></svg>`;
const COPY_ICON = `<svg viewBox="0 0 24 24" width="15" height="15" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>`;

function isZh() {
  return String(getResolvedLang() || "").toLowerCase().startsWith("zh");
}

function fmtVal(val, unit = "") {
  const n = Number(val || 0);
  const formatted = n.toLocaleString();
  return unit === "$" ? `$${formatted}` : formatted;
}

function fmtMoney(val) {
  const n = Math.round(Number(val || 0));
  return `${n < 0 ? "-" : ""}$${Math.abs(n).toLocaleString()}`;
}

function fmtPct(val) {
  if (val === null || val === undefined || Number.isNaN(Number(val))) return "—";
  const n = Number(val);
  return `${Number.isInteger(n) ? n : n.toFixed(2).replace(/\.?0+$/, "")}%`;
}

function fmtShortDate(ts) {
  if (!ts) return "—";
  const d = new Date(Number(ts) * 1000);
  const mm = String(d.getMonth() + 1).padStart(2, "0");
  const dd = String(d.getDate()).padStart(2, "0");
  const hh = String(d.getHours()).padStart(2, "0");
  const mi = String(d.getMinutes()).padStart(2, "0");
  return `${mm}/${dd} ${hh}:${mi}`;
}

function fmtGameClock(clk) {
  if (!clk || !clk.year) return "";
  const mm = String(clk.month || 1).padStart(2, "0");
  const dd = String(clk.day || 1).padStart(2, "0");
  const hh = String(clk.hour || 0).padStart(2, "0");
  const mi = String(clk.minute || 0).padStart(2, "0");
  return `${clk.year}/${mm}/${dd} ${hh}:${mi}`;
}

function vehPageLabel(page) {
  const key = `progress.veh_page_${page}`;
  const tr = t(key);
  if (tr !== key) return tr;
  const clsKey = `progress.veh_class_${page}`;
  const clsTr = t(clsKey);
  return clsTr === clsKey ? page : clsTr;
}

function colCatLabel(cat) {
  const key = `progress.col_cat_${cat}`;
  const tr = t(key);
  return tr === key ? cat : tr;
}

function collectibleName(item, category) {
  if (category === "magazines") {
    const key = `progress.col_${item.name}`;
    const label = t(key);
    if (label !== key) return label;
  }
  if (category === "Wyman's cars") {
    const model = item.name.replace(/^wyman|vehicle$/g, "");
    if (model) return model === "kitcar" ? t("progress.col_kit_car") : model[0].toUpperCase() + model.slice(1);
  }
  if (item.number) {
    const prefix = item.name.replace(/\d+[a-z]?$/, "");
    const key = `progress.col_${prefix}`;
    const label = t(key);
    return `${label === key ? colCatLabel(category) : label} #${item.number}`;
  }
  return colCatLabel(category);
}

function weaponCatalog(sd) {
  return [...(sd?.weapons || []), ...(sd?.weapon_variants || [])];
}

function discoveryCount(items, label = t("progress.veh_status_discovered")) {
  return `${label} ${items.filter((item) => item.discovered).length} / ${items.length}`;
}

function wepTypeLabel(wt) {
  if (!wt) return "";
  const key = `progress.wep_type_${wt}`;
  const tr = t(key);
  return tr === key ? wt : tr;
}

function wepCalLabel(cal) {
  if (!cal) return "";
  const key = `progress.wep_cal_${cal}`;
  const tr = t(key);
  return tr === key ? cal : tr;
}

function loadSpoilerPref(titleId) {
  try {
    return localStorage.getItem(`${SPOILER_STORAGE_PREFIX}${titleId}`) === "1";
  } catch {
    return false;
  }
}

function saveSpoilerPref(titleId, enabled) {
  try {
    localStorage.setItem(`${SPOILER_STORAGE_PREFIX}${titleId}`, enabled ? "1" : "0");
  } catch {
    // ignore storage errors
  }
}

export function createProgressView({
  setHeroBackdrop,
  navigateToGames,
  navigateToTrophySet,
  onRouteChange,
}) {
  let containerEl = null;
  let currentTitleId = "";
  let progressData = null;
  let wikiBundle = null;
  let wikiIndex = null;
  let wikiTitleId = null;

  function _wikiNorm(s) {
    return String(s || "")
      .normalize("NFKD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^a-z0-9]+/g, " ")
      .trim();
  }

  function buildWikiIndex(bundle) {
    const idx = {};
    const buckets = bundle?.buckets || {};
    for (const [bname, list] of Object.entries(buckets)) {
      const exact = new Map();
      const firstWord = new Map();
      const firstWordCounts = new Map();
      for (const ent of list || []) {
        const nk = _wikiNorm(ent.name);
        if (!nk) continue;
        exact.set(nk, ent);
        if (ent.slug) exact.set(_wikiNorm(ent.slug), ent);
        const fw = nk.split(" ")[0];
        if (fw && fw.length >= 3) {
          firstWordCounts.set(fw, (firstWordCounts.get(fw) || 0) + 1);
          firstWord.set(fw, ent);
        }
      }
      idx[bname] = { exact, firstWord, firstWordCounts, list: list || [] };
    }
    return idx;
  }

  const CHAR_ALIASES = {
    "parole officer": "joe",
    ricky: "ricardo ricky",
    "dre quan": "dre quan priest",
    drequan: "dre quan priest",
  };

  function lookupWiki(bucket, name) {
    if (!wikiIndex || !wikiIndex[bucket] || !name) return null;
    const b = wikiIndex[bucket];
    const nk = _wikiNorm(name);
    if (!nk) return null;
    if (b.exact.has(nk)) return b.exact.get(nk);
    if (bucket === "characters" && CHAR_ALIASES[nk]) {
      const ak = CHAR_ALIASES[nk];
      if (b.exact.has(ak)) return b.exact.get(ak);
    }
    // For characters, allow unique first-name match (e.g. "Brian" -> "Brian Heder", never ambiguous)
    if (bucket === "characters" && !nk.includes(" ") && b.firstWordCounts.get(nk) === 1) {
      return b.firstWord.get(nk);
    }
    return null;
  }

  function renderWikiBlockHtml(entry, showEn = false) {
    if (!entry) return "";
    const zh = isZh();
    const hasZh = Boolean(entry.summary_zh);
    const useZh = zh && hasZh && !showEn;
    const summaryText = useZh ? entry.summary_zh : entry.summary;
    const detailText = !useZh && entry.detail ? entry.detail : "";
    const facts = Array.isArray(entry.facts) ? entry.facts : [];
    return `
      <div class="dossier-block pv-wiki-block" id="pv-wiki-block">
        <div class="pv-wiki-head">
          <div class="dossier-block-title" style="margin-bottom:0">${esc(t("progress.wiki_title"))}</div>
          ${
            zh && hasZh
              ? `<button type="button" class="pv-wiki-lang-btn" id="btn-pv-wiki-lang">${esc(t(showEn ? "progress.wiki_show_zh" : "progress.wiki_show_en"))}</button>`
              : !hasZh && zh
                ? `<span class="pv-wiki-lang-tag">${esc(t("progress.wiki_en_only"))}</span>`
                : ""
          }
        </div>
        <p class="pv-wiki-summary">${esc(summaryText)}</p>
        ${detailText ? `<p class="pv-wiki-detail">${esc(detailText)}</p>` : ""}
        ${
          facts.length
            ? `<dl class="dossier-kv-list" style="margin-top:8px">
                 ${facts
                   .map(
                     (f) => `
                     <div class="dossier-kv-row">
                       <dt>${esc(f.k)}</dt>
                       <dd>${esc(f.v)}</dd>
                     </div>`
                   )
                   .join("")}
               </dl>`
            : ""
        }
        <div class="pv-wiki-foot">${esc(t("progress.wiki_source_note"))}</div>
      </div>`;
  }

  function bindWikiToggle(rootEl, entry) {
    if (!rootEl || !entry || !entry.summary_zh) return;
    let showEn = false;
    const wire = () => {
      rootEl.querySelector("#btn-pv-wiki-lang")?.addEventListener("click", () => {
        showEn = !showEn;
        const blk = rootEl.querySelector("#pv-wiki-block");
        if (blk) {
          blk.outerHTML = renderWikiBlockHtml(entry, showEn);
          wire();
        }
      });
    };
    wire();
  }

  async function ensureWikiLoaded(titleId) {
    if (!titleId || wikiTitleId === titleId) return;
    wikiTitleId = titleId;
    try {
      const data = await api.getGameWiki(titleId);
      if (wikiTitleId !== titleId) return;
      wikiBundle = data;
      wikiIndex = buildWikiIndex(data);
      if (effectiveTab() === "compendium" && compendiumSub === "people") {
        renderTabSection();
      }
    } catch {
      // Wiki is optional enhancement; ignore load failure
    }
  }
  let activeTab = "overview";

  // Per-tab persistent filter state
  let selectedCat = "all";
  let statusFilter = "all";
  let searchQuery = "";
  let weaponCat = "all";
  let weaponStatus = "all"; // all | owned | unowned
  let weaponQuery = "";
  let vehPageFilter = "all";
  let vehStatus = "all"; // all | discovered | undiscovered
  let vehQuery = "";
  let wildlifeSub = "animals"; // animals | collectibles
  let animalCat = "all"; // all | aquatic | birds | mammals | pets | reptiles | rare
  let animalStatus = "all"; // all | discovered | undiscovered
  let animalQuery = "";
  let gangFilter = "raided"; // raided | unraided | all
  let gangExpanded = false;
  let missionQuery = "";
  let compendiumSub = "weapons"; // weapons | vehicles | animals | collectibles | people
  let tasksSub = "missions"; // missions | goals
  let cheatsHubSub = "challenges"; // challenges | cheats
  let challengeStatusFilter = "all"; // all | todo | done
  let cheatCat = "all"; // all | player | vehicles | world | filters
  let cheatOnlyUnlocked = false;
  let cheatQuery = "";
  let ledgerExpanded = false;
  let overviewCharMode = "both"; // both | jason | lucia

  // UI chrome state
  let mobileSearchOpen = false;
  let spoilerShield = false;
  let selectedSaveId = null; // null = follow latest save
  let moreMenuOpen = false;
  let scanningSaves = false;
  let importingSave = false;
  let mountToken = 0;
  let activeController = null;
  let moreOutsideHandler = null;
  let moreEscHandler = null;

  function getActiveSave() {
    const saves = progressData?.saves || [];
    if (!saves.length) return { save: null, isHistory: false };
    if (!selectedSaveId) return { save: saves[0], isHistory: false };
    const idx = saves.findIndex((s) => s.id === selectedSaveId);
    if (idx <= 0) return { save: saves[0], isHistory: false };
    return { save: saves[idx], isHistory: true };
  }

  function hasDecodedSave() {
    const { save } = getActiveSave();
    return Boolean(save?.save_detail);
  }

  function effectiveTab() {
    if (!hasDecodedSave()) return "tasks";
    return VALID_TABS.has(activeTab) ? activeTab : "overview";
  }

  function activeFilterScope() {
    const tab = effectiveTab();
    if (tab === "compendium") {
      if (compendiumSub === "weapons") return "weapons";
      if (compendiumSub === "vehicles") return "vehicles";
      if (compendiumSub === "animals") return "wildlife";
      return compendiumSub;
    }
    if (tab === "tasks") return tasksSub;
    return tab;
  }

  function applyLegacyTab(rawTab) {
    if (!rawTab) return;
    if (VALID_TABS.has(rawTab)) {
      activeTab = rawTab;
    } else if (rawTab === "weapons" || rawTab === "vehicles") {
      activeTab = "compendium";
      compendiumSub = rawTab;
    } else if (rawTab === "wildlife") {
      activeTab = "compendium";
      compendiumSub = "animals";
    } else if (rawTab === "missions" || rawTab === "goals") {
      activeTab = "tasks";
      tasksSub = rawTab;
    } else if (rawTab === "challenges") {
      activeTab = "cheats";
      cheatsHubSub = "challenges";
    }
  }

  function getRouteFragment() {
    if (!currentTitleId) return "games";
    const params = new URLSearchParams();
    const curTab = effectiveTab();
    if (hasDecodedSave() && curTab !== "overview") params.set("tab", curTab);
    if (curTab === "goals") {
      if (selectedCat && selectedCat !== "all") params.set("cat", selectedCat);
      if (statusFilter && statusFilter !== "all") params.set("status", statusFilter);
    }
    const qs = params.toString();
    return `progress/${encodeURIComponent(currentTitleId)}${qs ? `?${qs}` : ""}`;
  }

  function closeMoreMenu() {
    if (!moreMenuOpen) return;
    moreMenuOpen = false;
    if (moreOutsideHandler) {
      document.removeEventListener("click", moreOutsideHandler, true);
      moreOutsideHandler = null;
    }
    if (moreEscHandler) {
      document.removeEventListener("keydown", moreEscHandler, true);
      moreEscHandler = null;
    }
    containerEl?.querySelector("#pv-more-popover")?.remove();
    containerEl?.querySelector("#btn-pv-more")?.setAttribute("aria-expanded", "false");
  }

  let activeDossierNav = null;
  let desktopKeysBound = false;

  function makeDossierNav(list, idx, openItem) {
    if (!Array.isArray(list) || list.length <= 1 || idx < 0) return null;
    return {
      prev: idx > 0 ? () => openItem(list[idx - 1], idx - 1) : null,
      next: idx < list.length - 1 ? () => openItem(list[idx + 1], idx + 1) : null,
    };
  }

  function renderDossierHeadActions(nav) {
    const zh = isZh();
    const prevLbl = zh ? "上一个 (←)" : "Previous (←)";
    const nextLbl = zh ? "下一个 (→)" : "Next (→)";
    return `<div class="dossier-head-actions">
      ${
        nav
          ? `<button type="button" class="dossier-nav-btn" id="btn-dossier-prev" ${nav.prev ? "" : "disabled"} aria-label="${esc(prevLbl)}" title="${esc(prevLbl)}">‹</button>
             <button type="button" class="dossier-nav-btn" id="btn-dossier-next" ${nav.next ? "" : "disabled"} aria-label="${esc(nextLbl)}" title="${esc(nextLbl)}">›</button>`
          : ""
      }
      <button type="button" class="icon-btn" id="btn-dossier-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
    </div>`;
  }

  function bindDossierNav(root, nav) {
    activeDossierNav = nav || null;
    if (!nav || !root) return;
    root.querySelector("#btn-dossier-prev")?.addEventListener("click", () => nav.prev?.());
    root.querySelector("#btn-dossier-next")?.addEventListener("click", () => nav.next?.());
  }

  function ensureDesktopKeysBound() {
    if (desktopKeysBound) return;
    desktopKeysBound = true;
    document.addEventListener("keydown", (e) => {
      if (!document.body.classList.contains("is-progress-view")) return;
      const tag = (e.target?.tagName || "").toLowerCase();
      const editing = tag === "input" || tag === "textarea" || tag === "select" || e.target?.isContentEditable;
      if (activeDossierNav && !editing) {
        if (e.key === "ArrowLeft" && activeDossierNav.prev) {
          e.preventDefault();
          activeDossierNav.prev();
          return;
        }
        if (e.key === "ArrowRight" && activeDossierNav.next) {
          e.preventDefault();
          activeDossierNav.next();
          return;
        }
      }
      if (e.key === "/" && !editing && !activeDossierNav && !e.ctrlKey && !e.metaKey && !e.altKey) {
        const input = containerEl?.querySelector(
          "#pv-weapon-search, #pv-veh-search, #pv-animal-search, #pv-mission-search, #pv-search-input, #pv-cheat-search"
        );
        if (input && input.offsetParent !== null) {
          e.preventDefault();
          input.focus();
          input.select?.();
        }
      }
    });
  }

  function closeOverlayDrawer() {
    activeDossierNav = null;
    removeOverlay("progress-dossier");
    removeOverlay("progress-filter");
    removeOverlay("progress-share");
    const root = document.getElementById("drawer-root");
    if (root) root.innerHTML = "";
  }

  /* ---------------- GTA VI Share Poster Modal ---------------- */

  function openShareCardModal(sd, initialMode = "duo") {
    const root = document.getElementById("drawer-root");
    if (!root || !sd) return;
    closeMoreMenu();
    const zh = isZh();
    const { save: activeSave } = getActiveSave();
    let mode = initialMode === "jason" || initialMode === "lucia" ? initialMode : "duo";
    let theme = loadGta6Tone();
    let hideMoney = false;
    let currentCanvas = null;
    let renderSeq = 0;

    const playerName =
      document.querySelector(".profile-pill .profile-name")?.textContent?.trim() ||
      document.querySelector(".profile-pill")?.textContent?.trim().split(/\s+/)[0] ||
      "";

    const modeMeta = [
      ["duo", zh ? "双人长图" : "Duo Poster"],
      ["jason", zh ? "杰森·杜瓦" : "Jason"],
      ["lucia", zh ? "露西娅·卡米诺斯" : "Lucia"],
    ];

    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop theme-gta6 pv-share-backdrop" id="pv-share-backdrop">
        <div class="pv-share-modal" role="dialog" aria-modal="true" aria-label="${esc(zh ? "生成 GTA VI 玩家档案海报" : "GTA VI Dossier Poster")}">
          <div class="pv-share-head">
            <div>
              <h2 class="pv-share-title">${esc(zh ? "GTA VI 玩家档案海报" : "GTA VI Dossier Poster")}</h2>
              <p class="pv-share-sub">${esc(zh ? "本地高清 Canvas 渲染，适合发论坛或朋友圈晒图" : "Local high-res PNG poster rendered offline")}</p>
            </div>
            <button type="button" class="icon-btn" id="btn-share-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
          <div class="pv-share-controls">
            <div class="pv-share-seg" role="tablist" aria-label="${esc(zh ? "海报板式" : "Poster layout")}">
              ${modeMeta
                .map(
                  ([id, label]) => `
                <button type="button" role="tab" class="pv-share-seg-btn ${mode === id ? "active" : ""}" data-share-mode="${id}" aria-selected="${mode === id}">${esc(label)}</button>`
                )
                .join("")}
            </div>
            <div class="pv-share-opts">
              <div class="pv-share-seg compact" role="group" aria-label="${esc(zh ? "海报主题" : "Poster theme")}">
                <button type="button" class="pv-share-seg-btn ${theme === "dusk" ? "active" : ""}" data-share-theme="dusk">${esc(zh ? "丝绒梅紫" : "Dusk")}</button>
                <button type="button" class="pv-share-seg-btn ${theme === "daylight" ? "active" : ""}" data-share-theme="daylight">${esc(zh ? "迈阿密暖昼" : "Daylight")}</button>
              </div>
              <label class="pv-share-check">
                <input type="checkbox" id="chk-share-hide-money" />
                <span>${esc(zh ? "隐藏金额" : "Hide cash")}</span>
              </label>
            </div>
          </div>
          <div class="pv-share-stage" id="pv-share-stage">
            <div class="pv-share-loading">${esc(zh ? "正在渲染高清海报…" : "Rendering poster…")}</div>
          </div>
          <div class="pv-share-foot">
            <span class="pv-share-dim tabular-num" id="pv-share-dim">—</span>
            <div class="pv-share-actions">
              <button type="button" class="pv-btn-ghost" id="btn-share-copy">${COPY_ICON} <span>${esc(zh ? "复制图片" : "Copy PNG")}</span></button>
              <button type="button" class="pv-btn-primary" id="btn-share-download">${uiIcons.download} <span>${esc(zh ? "下载高清 PNG" : "Download PNG")}</span></button>
            </div>
          </div>
        </div>
      </div>`;

    const modalEl = root.querySelector(".pv-share-modal");
    const stageEl = root.querySelector("#pv-share-stage");
    const dimEl = root.querySelector("#pv-share-dim");
    const copyBtn = root.querySelector("#btn-share-copy");
    const dlBtn = root.querySelector("#btn-share-download");

    pushOverlay({ id: "progress-share", container: modalEl, onClose: closeOverlayDrawer });

    const refreshPoster = async () => {
      const seq = ++renderSeq;
      if (stageEl) stageEl.classList.add("is-rendering");
      try {
        const canvas = await renderGta6ShareCard({
          progressData,
          saveDetail: sd,
          activeSave,
          mode,
          theme,
          hideMoney,
          zh,
          playerName,
        });
        if (seq !== renderSeq) return;
        currentCanvas = canvas;
        canvas.className = `pv-share-canvas ${mode === "duo" ? "is-duo" : "is-solo"}`;
        if (stageEl) {
          stageEl.innerHTML = "";
          stageEl.appendChild(canvas);
          stageEl.classList.remove("is-rendering");
        }
        if (dimEl) dimEl.textContent = `${canvas.width} × ${canvas.height} px · PNG`;
      } catch (err) {
        if (seq !== renderSeq) return;
        if (stageEl) {
          stageEl.innerHTML = `<div class="pv-share-loading">${esc(zh ? "海报渲染失败，请重试" : "Failed to render poster")}</div>`;
          stageEl.classList.remove("is-rendering");
        }
      }
    };

    root.querySelector("#btn-share-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-share-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-share-backdrop") closeOverlayDrawer();
    });

    root.querySelectorAll("[data-share-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.shareMode || "duo";
        if (next === mode) return;
        mode = next;
        root.querySelectorAll("[data-share-mode]").forEach((b) => {
          const act = b.dataset.shareMode === mode;
          b.classList.toggle("active", act);
          b.setAttribute("aria-selected", act ? "true" : "false");
        });
        refreshPoster();
      });
    });

    root.querySelectorAll("[data-share-theme]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.shareTheme || "dusk";
        if (next === theme) return;
        theme = next;
        root.querySelectorAll("[data-share-theme]").forEach((b) => {
          b.classList.toggle("active", b.dataset.shareTheme === theme);
        });
        refreshPoster();
      });
    });

    root.querySelector("#chk-share-hide-money")?.addEventListener("change", (e) => {
      hideMoney = Boolean(e.target.checked);
      refreshPoster();
    });

    dlBtn?.addEventListener("click", async () => {
      if (!currentCanvas) return;
      const d = new Date();
      const stamp = `${d.getFullYear()}${String(d.getMonth() + 1).padStart(2, "0")}${String(d.getDate()).padStart(2, "0")}`;
      const tag = mode === "jason" ? "jason" : mode === "lucia" ? "lucia" : "duo";
      try {
        await downloadShareCard(currentCanvas, `PlayVault-GTA6-${tag}-${stamp}.png`);
        showToast(zh ? "高清档案海报已开始下载" : "Poster PNG downloaded");
      } catch {
        showToast(zh ? "下载失败，请右键画布另存为" : "Download failed");
      }
    });

    copyBtn?.addEventListener("click", async () => {
      if (!currentCanvas) return;
      try {
        await copyShareCardToClipboard(currentCanvas);
        showToast(zh ? "已复制高清图片到剪贴板，可直接粘贴分享" : "Poster copied to clipboard");
      } catch {
        showToast(zh ? "当前非 HTTPS 环境不支持剪贴板写图，请点右侧「下载高清 PNG」" : "Clipboard image requires HTTPS — use Download PNG");
      }
    });

    refreshPoster();
  }

  /* ---------------- Spoiler-Safe Dossier Drawers ---------------- */

  function renderSpoilerLockedDrawer(eyebrow, onReveal) {
    const root = document.getElementById("drawer-root");
    if (!root) return;
    const isGta6 = progressData?.profile === "gta6";
    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop ${isGta6 ? "theme-gta6" : ""}" id="pv-dossier-backdrop">
        <aside class="drawer-panel progress-dossier-panel" role="dialog" aria-modal="true" aria-label="${esc(eyebrow)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <span class="dossier-eyebrow">${esc(eyebrow)}</span>
              <h2 class="drawer-title">${esc(t("progress.spoiler_pref_title"))}</h2>
            </div>
            <button type="button" class="icon-btn" id="btn-dossier-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
          <div class="drawer-body dossier-body">
            <div class="pv-spoiler-gate">
              <span class="pv-spoiler-gate-icon">${uiIcons.eyeOff}</span>
              <p>${esc(t("progress.spoiler_locked_note"))}</p>
              <button type="button" class="pv-btn-outline" id="btn-dossier-reveal">${uiIcons.eye} ${esc(t("progress.spoiler_reveal_once"))}</button>
            </div>
          </div>
        </aside>
      </div>`;
    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
    root.querySelector("#btn-dossier-reveal")?.addEventListener("click", () => {
      onReveal();
    });
  }

  function openTrackerDossier(tr, forceReveal = false) {
    const root = document.getElementById("drawer-root");
    if (!root || !tr || !progressData) return;
    closeMoreMenu();
    if (spoilerShield && tr.status === "locked" && !forceReveal) {
      renderSpoilerLockedDrawer(t(`progress.cat_${tr.category}`), () => openTrackerDossier(tr, true));
      return;
    }

    const isGta6 = progressData.profile === "gta6";
    const setId = progressData.game?.trophy_set_id || "";
    const curLabel = tr.is_milestone
      ? tr.earned
        ? t("progress.status_done")
        : t("progress.status_locked")
      : `${fmtVal(tr.current, tr.unit)} / ${fmtVal(tr.target, tr.unit)}`;

    const remaining = tr.is_milestone ? 0 : Math.max(0, Number(tr.target || 0) - Number(tr.current || 0));
    let remainingHint = "";
    if (tr.status === "done") remainingHint = t("progress.dossier_done_hint");
    else if (tr.is_milestone) remainingHint = t("progress.status_locked");
    else if (tr.status === "active") remainingHint = t("progress.dossier_remaining", { rem: fmtVal(remaining, tr.unit) });
    else remainingHint = t("progress.dossier_not_started_hint");

    const timeLabel = tr.earned && tr.earned_at ? t("progress.dossier_earned_at") : t("progress.dossier_updated");
    const timeVal =
      tr.earned && tr.earned_at
        ? formatDateTime(tr.earned_at)
        : tr.updated_at
          ? formatDateTime(tr.updated_at)
          : t("fmt.none");

    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop ${isGta6 ? "theme-gta6" : ""}" id="pv-dossier-backdrop">
        <aside class="drawer-panel progress-dossier-panel" role="dialog" aria-modal="true" aria-label="${esc(tr.name)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <span class="dossier-eyebrow">${esc(t(`progress.cat_${tr.category}`))}</span>
              <h2 class="drawer-title">${esc(tr.name)}</h2>
            </div>
            <button type="button" class="icon-btn" id="btn-dossier-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
          <div class="drawer-body dossier-body">
            <div class="dossier-hero-row">
              ${
                tr.icon_url
                  ? `<img class="dossier-icon" src="${esc(tr.icon_url)}" alt="" />`
                  : `<div class="dossier-icon dossier-icon-fallback">${(CAT_ICON[tr.category] || CAT_ICON.progress)()}</div>`
              }
              <div class="dossier-hero-info">
                <div class="dossier-meta-line">
                  <span class="pv-state-text ${esc(tr.status)}">${esc(t(`progress.status_${tr.status}`))}</span>
                  <span class="pv-sep" aria-hidden="true">·</span>
                  <span class="dossier-grade">${trophyGradeSvg(tr.grade, 14)} ${esc(t(`trophies.grade_${tr.grade}`))}</span>
                </div>
                <p class="dossier-detail-text">${esc(tr.detail || "—")}</p>
              </div>
            </div>

            <div class="dossier-meter-box">
              <div class="dossier-meter-head">
                <span>${esc(remainingHint)}</span>
                <strong class="tabular-num">${esc(curLabel)}${tr.is_milestone ? "" : ` · ${esc(fmtPct(tr.pct))}`}</strong>
              </div>
              <div class="pv-line-track">
                <div class="pv-line-fill ${tr.status === "done" ? "done" : ""}" style="width:${Math.min(100, tr.pct)}%"></div>
              </div>
            </div>

            <dl class="dossier-kv-list">
              <div class="dossier-kv-row">
                <dt>${esc(t("progress.dossier_target"))}</dt>
                <dd class="tabular-num">${esc(tr.is_milestone ? t("progress.milestone_once") : fmtVal(tr.target, tr.unit))}</dd>
              </div>
              <div class="dossier-kv-row">
                <dt>${esc(timeLabel)}</dt>
                <dd>${esc(timeVal)}</dd>
              </div>
            </dl>

            ${
              setId
                ? `<div class="dossier-actions">
                     ${
                       !tr.earned
                         ? `<button type="button" class="pv-btn-outline ${tr.pinned ? "is-pinned" : ""}" id="btn-dossier-pin">
                              ${uiIcons.pin(tr.pinned)} ${esc(tr.pinned ? t("trophies.pinned_btn") : t("trophies.pin_btn"))}
                            </button>`
                         : ""
                     }
                     <button type="button" class="pv-btn-primary" id="btn-dossier-jump-trophy">
                       ${trophyGradeSvg(tr.grade, 15)} ${esc(t("progress.dossier_jump_trophy"))}
                     </button>
                   </div>`
                : ""
            }
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
    root.querySelector("#btn-dossier-pin")?.addEventListener("click", async (e) => {
      const btn = e.currentTarget;
      btn.disabled = true;
      const nextPinned = !tr.pinned;
      try {
        await api.pinTrophy(setId, tr.trophy_id, nextPinned);
        tr.pinned = nextPinned;
        showToast(nextPinned ? t("toast.pinned") : t("toast.unpinned"));
        updateActiveListInPlace();
        openTrackerDossier(tr, true);
      } catch (err) {
        showToast(err.message);
        btn.disabled = false;
      }
    });
    root.querySelector("#btn-dossier-jump-trophy")?.addEventListener("click", () => {
      closeOverlayDrawer();
      navigateToTrophySet(setId, { focusTrophyId: tr.trophy_id });
    });
  }

  function openWeaponDossier(w, forceReveal = false, nav = null) {
    const root = document.getElementById("drawer-root");
    if (!root || !w || !progressData) return;
    closeMoreMenu();
    const isDiscovered = Boolean(w.discovered);
    if (spoilerShield && !isDiscovered && !forceReveal) {
      renderSpoilerLockedDrawer(t(`progress.wep_${w.category}`), () => openWeaponDossier(w, true, nav));
      return;
    }

    const sp = w.specs || {};
    const owners = [];
    if (w.owned_jason) owners.push(t("progress.char_jason"));
    if (w.owned_lucia) owners.push(t("progress.char_lucia"));

    const specItems = [];
    if (sp.weapon_type) specItems.push([t("progress.wep_spec_type"), wepTypeLabel(sp.weapon_type)]);
    if (sp.clip_size > 0) specItems.push([t("progress.wep_spec_clip"), t("progress.wep_clip_short", { n: sp.clip_size })]);
    if (sp.caliber) specItems.push([t("progress.wep_spec_caliber"), wepCalLabel(sp.caliber)]);
    if (sp.range_m > 0) specItems.push([t("progress.wep_spec_range"), `${sp.range_m} m`]);
    if (sp.lock_on_m > 0) specItems.push([t("progress.wep_spec_lock"), `${sp.lock_on_m} m`]);
    if (sp.force > 0) specItems.push([t("progress.wep_spec_force"), String(sp.force)]);

    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop theme-gta6" id="pv-dossier-backdrop">
        <aside class="drawer-panel progress-dossier-panel" role="dialog" aria-modal="true" aria-label="${esc(w.name)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <span class="dossier-eyebrow">${esc(t(w.variant ? "progress.wep_variants" : `progress.wep_${w.category}`))}</span>
              <h2 class="drawer-title">${esc(w.name)}</h2>
            </div>
            ${renderDossierHeadActions(nav)}
          </div>
          <div class="drawer-body dossier-body">
            ${
              w.image_url
                ? `<div class="dossier-art-stage weapon">
                     <img src="${esc(w.image_url)}" alt="${esc(w.name)}" decoding="async" />
                     ${w.image_kind === "representative" ? `<span class="pv-img-rep-badge">${esc(isZh() ? "基础款示意" : "Base model")}</span>` : ""}
                   </div>`
                : ""
            }
            <div class="dossier-meta-line">
              <span class="pv-state-text ${w.reference_only ? "locked" : isDiscovered ? "done" : "locked"}">${esc(
                w.reference_only
                  ? isZh()
                    ? "仅图鉴参考 · 暂不支持存档核验"
                    : "Community reference · Not save-tracked"
                  : t(isDiscovered ? "progress.wep_filter_owned" : "progress.wep_unowned_tag")
              )}</span>
              ${
                owners.length
                  ? `<span class="pv-sep" aria-hidden="true">·</span>
                     <span class="dossier-owners">${esc(owners.join(" / "))}</span>`
                  : ""
              }
            </div>

            ${
              specItems.length
                ? `<div class="dossier-block">
                     <div class="dossier-block-title">${esc(t("progress.wep_spec_title"))}</div>
                     <dl class="dossier-kv-list">
                       ${specItems
                         .map(
                           ([k, v]) => `
                           <div class="dossier-kv-row">
                             <dt>${esc(k)}</dt>
                             <dd class="tabular-num">${esc(v)}</dd>
                           </div>`
                         )
                         .join("")}
                     </dl>
                   </div>`
                : ""
            }
            ${renderWikiBlockHtml(lookupWiki("weapons", w.name))}

            ${
              !w.variant && (w.kills || w.shots || w.furthest_kill_m)
                ? `<div class="dossier-block">
                     <div class="dossier-block-title">${esc(t("progress.wep_combat_title"))}</div>
                     <dl class="dossier-kv-list">
                       <div class="dossier-kv-row">
                         <dt>${esc(t("progress.char_kills"))}</dt>
                         <dd class="tabular-num">${Number(w.kills || 0).toLocaleString()}</dd>
                       </div>
                       <div class="dossier-kv-row">
                         <dt>${esc(t("progress.char_headshots"))}</dt>
                         <dd class="tabular-num">${Number(w.headshots || 0).toLocaleString()}${w.kills ? ` (${fmtPct(w.headshot_pct)})` : ""}</dd>
                       </div>
                       <div class="dossier-kv-row">
                         <dt>${esc(t("progress.wep_shots", { n: "" }).trim())}</dt>
                         <dd class="tabular-num">${Number(w.shots || 0).toLocaleString()}</dd>
                       </div>
                       <div class="dossier-kv-row">
                         <dt>${esc(t("progress.char_furthest"))}</dt>
                         <dd class="tabular-num">${w.furthest_kill_m > 0 ? `${w.furthest_kill_m} m` : "—"}</dd>
                       </div>
                     </dl>
                   </div>`
                : ""
            }
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
    bindDossierNav(root, nav);
    bindWikiToggle(root, lookupWiki("weapons", w.name));
  }

  function openVehicleDossier(v, forceReveal = false, nav = null) {
    const root = document.getElementById("drawer-root");
    if (!root || !v || !progressData) return;
    closeMoreMenu();
    if (spoilerShield && !v.discovered && !forceReveal) {
      renderSpoilerLockedDrawer(vehPageLabel(v.page), () => openVehicleDossier(v, true, nav));
      return;
    }

    const sp = v.specs || {};
    const specItems = [
      [t("progress.veh_spec_page"), vehPageLabel(v.page)],
      ...(sp.make ? [[t("progress.veh_spec_make"), sp.make]] : []),
      ...(sp.year > 0 ? [[t("progress.veh_spec_year"), String(sp.year)]] : []),
      ...(sp.vclass ? [[t("progress.veh_spec_class"), sp.vclass]] : []),
    ];

    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop theme-gta6" id="pv-dossier-backdrop">
        <aside class="drawer-panel progress-dossier-panel" role="dialog" aria-modal="true" aria-label="${esc(v.name)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <span class="dossier-eyebrow">${esc(vehPageLabel(v.page))}</span>
              <h2 class="drawer-title">${esc(v.name)}</h2>
            </div>
            ${renderDossierHeadActions(nav)}
          </div>
          <div class="drawer-body dossier-body">
            ${
              v.image_url
                ? `<div class="dossier-art-stage vehicle">
                     <img src="${esc(v.image_url)}" alt="${esc(v.name)}" decoding="async" />
                   </div>`
                : ""
            }
            <div class="dossier-meta-line">
              <span class="pv-state-text ${v.discovered ? "done" : "locked"}">${esc(
                t(v.discovered ? "progress.veh_status_discovered" : "progress.veh_status_undiscovered")
              )}</span>
            </div>
            <dl class="dossier-kv-list">
              ${specItems
                .map(
                  ([k, val]) => `
                  <div class="dossier-kv-row">
                    <dt>${esc(k)}</dt>
                    <dd class="tabular-num">${esc(val)}</dd>
                  </div>`
                )
                .join("")}
            </dl>
            ${renderWikiBlockHtml(lookupWiki("vehicles", v.name))}
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
    bindDossierNav(root, nav);
    bindWikiToggle(root, lookupWiki("vehicles", v.name));
  }

  /* ---------------- Discreet More Menu (Spoiler Pref + Save Switcher) ---------------- */

  function renderMorePopover() {
    const anchor = containerEl?.querySelector("#pv-more-anchor");
    const triggerBtn = containerEl?.querySelector("#btn-pv-more");
    if (!anchor || !progressData) return;

    anchor.querySelector("#pv-more-popover")?.remove();
    if (!moreMenuOpen) {
      triggerBtn?.setAttribute("aria-expanded", "false");
      return;
    }

    const saves = progressData.saves || [];
    const canSaveScan = Boolean(progressData.capabilities?.save_scan);
    const canSaveImport = Boolean(progressData.capabilities?.save_import);
    const { save: activeSave } = getActiveSave();
    const activeId = activeSave?.id || "";

    const pop = document.createElement("div");
    pop.id = "pv-more-popover";
    pop.className = "pv-more-popover";
    pop.setAttribute("role", "dialog");
    pop.setAttribute("aria-label", t("progress.more_menu"));
    pop.innerHTML = `
      <div class="pv-more-sec">
        <button type="button" class="pv-more-toggle-row" id="btn-pv-spoiler-toggle" role="switch" aria-checked="${spoilerShield ? "true" : "false"}">
          <div class="pv-more-toggle-copy">
            <strong>${esc(t("progress.spoiler_pref_title"))}</strong>
            <span>${esc(t("progress.spoiler_pref_desc"))}</span>
          </div>
          <span class="pv-switch ${spoilerShield ? "on" : ""}" aria-hidden="true"></span>
        </button>
      </div>

      ${
        saves.length || canSaveScan || canSaveImport
          ? `<div class="pv-more-sec">
               <div class="pv-more-sec-head">
                 <span>${esc(t("progress.saves_menu_title"))}</span>
                 ${saves.length > 1 ? `<span class="tabular-num">${esc(t("progress.saves_count", { count: saves.length }))}</span>` : ""}
               </div>
               ${
                 saves.length
                   ? `<div class="pv-save-pop-list">
                        ${saves
                          .map((sv, idx) => {
                            const isCurrent = sv.id === activeId;
                            const isLatest = idx === 0;
                            return `
                              <button type="button" class="pv-save-pop-item ${isCurrent ? "active" : ""}" data-pick-save="${esc(sv.id)}">
                                <div class="pv-save-pop-main">
                                  <span class="pv-save-pop-title">${esc(sv.title || t("progress.saves_unnamed"))}</span>
                                  <span class="pv-save-pop-sub">
                                    ${isLatest ? `<span class="pv-save-inline-latest">${esc(t("progress.saves_latest"))}</span> · ` : ""}
                                    ${esc(sv.is_autosave ? t("progress.saves_auto") : t("progress.saves_manual"))} · ${esc(fmtShortDate(sv.saved_at))}
                                  </span>
                                </div>
                                <span class="pv-save-pop-pct tabular-num">${esc(fmtPct(sv.completion_pct))}</span>
                              </button>`;
                          })
                          .join("")}
                      </div>`
                   : `<div class="pv-save-pop-empty">${esc(t("progress.saves_empty_short"))}</div>`
               }
               ${canSaveImport ? `
                 <input type="file" id="pv-save-file" hidden />
                 <button type="button" class="pv-more-scan-btn" id="btn-pv-import-save" ${importingSave ? "disabled" : ""}>
                   ${uiIcons.save} ${esc(t(importingSave ? "progress.importing_save" : "progress.import_save"))}
                 </button>
                 <div class="pv-save-pop-empty">${esc(t("progress.import_save_hint"))}</div>` : ""}
               ${
                 canSaveScan
                   ? `<button type="button" class="pv-more-scan-btn" id="btn-pv-scan-saves" ${scanningSaves ? "disabled" : ""}>
                        ${uiIcons.sync} ${esc(scanningSaves ? t("progress.scanning_saves") : t("progress.scan_saves"))}
                      </button>`
                   : ""
               }
             </div>`
          : ""
      }`;

    anchor.appendChild(pop);
    triggerBtn?.setAttribute("aria-expanded", "true");

    if (moreOutsideHandler) document.removeEventListener("click", moreOutsideHandler, true);
    if (moreEscHandler) document.removeEventListener("keydown", moreEscHandler, true);
    moreOutsideHandler = (ev) => {
      if (!anchor.contains(ev.target)) closeMoreMenu();
    };
    moreEscHandler = (ev) => {
      if (ev.key === "Escape") {
        ev.preventDefault();
        closeMoreMenu();
      }
    };
    document.addEventListener("click", moreOutsideHandler, true);
    document.addEventListener("keydown", moreEscHandler, true);

    pop.querySelector("#btn-pv-spoiler-toggle")?.addEventListener("click", () => {
      spoilerShield = !spoilerShield;
      saveSpoilerPref(currentTitleId, spoilerShield);
      renderMorePopover();
      renderTabSection();
    });

    pop.querySelectorAll("[data-pick-save]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const picked = btn.dataset.pickSave;
        selectedSaveId = picked === saves[0]?.id ? null : picked;
        weaponCat = "all";
        vehPageFilter = "all";
        ledgerExpanded = false;
        gangExpanded = false;
        closeMoreMenu();
        render();
      });
    });

    pop.querySelector("#btn-pv-scan-saves")?.addEventListener("click", async () => {
      if (scanningSaves) return;
      scanningSaves = true;
      renderMorePopover();
      try {
        const res = await api.scanGameSaves(currentTitleId);
        selectedSaveId = null;
        showToast(res.slots_updated
          ? t("progress.scan_ok", { count: res.slots_updated })
          : res.warnings?.[0] || t("progress.scan_unchanged"));
        closeMoreMenu();
        await loadData(false);
      } catch (err) {
        showToast(err.message);
        scanningSaves = false;
        if (moreMenuOpen) renderMorePopover();
      } finally {
        scanningSaves = false;
      }
    });

    const fileInput = pop.querySelector("#pv-save-file");
    pop.querySelector("#btn-pv-import-save")?.addEventListener("click", () => fileInput.click());
    fileInput?.addEventListener("change", async () => {
      const file = fileInput.files[0];
      if (!file || importingSave) return;
      if (file.size > 16 * 1024 * 1024) {
        fileInput.value = "";
        showToast(t("progress.import_save_limit"));
        return;
      }
      const titleId = currentTitleId;
      const uid = progressData.uid;
      importingSave = true;
      renderMorePopover();
      try {
        const result = await api.importGameSave(titleId, uid, file);
        showToast(result.slots_updated
          ? t("progress.import_save_ok", { count: result.slots_updated })
          : t("progress.import_save_unchanged"));
        if (titleId === currentTitleId && uid === progressData?.uid) {
          selectedSaveId = null;
          closeMoreMenu();
          await loadData(false);
        }
      } catch (err) {
        const message = { 409: "progress.importing_save", 413: "progress.import_save_limit", 422: "progress.import_save_invalid" }[err.status];
        showToast(message ? t(message) : err.message);
      } finally {
        importingSave = false;
        if (moreMenuOpen) renderMorePopover();
      }
    });
  }

  /* ---------------- Filtering Logic (Spoiler-Safe) ---------------- */

  function filterWeapons(allWeps, st = weaponStatus, cat = weaponCat, qStr = weaponQuery) {
    const q = qStr.trim().toLowerCase();
    return allWeps.filter((w) => {
      const isDiscovered = Boolean(w.discovered);
      if (st === "owned" && !isDiscovered) return false;
      if (st === "unowned" && isDiscovered) return false;
      if (cat === "variants" ? !w.variant : cat !== "all" && w.category !== cat) return false;
      if (q) {
        if (spoilerShield && !isDiscovered) return false;
        const hay = `${w.name} ${t(`progress.wep_${w.category}`)} ${w.variant ? t("progress.wep_variants") : ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function filterVehicles(allItems, st = vehStatus, page = vehPageFilter, qStr = vehQuery) {
    const q = qStr.trim().toLowerCase();
    return allItems.filter((v) => {
      if (page !== "all" && v.page !== page) return false;
      if (st === "discovered" && !v.discovered) return false;
      if (st === "undiscovered" && v.discovered) return false;
      if (q) {
        if (spoilerShield && !v.discovered) return false;
        const hay = `${v.name} ${v.specs?.make || ""} ${v.specs?.year || ""} ${vehPageLabel(v.page)}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function filterAnimals(allAnimals, st = animalStatus, cat = animalCat, qStr = animalQuery) {
    const q = qStr.trim().toLowerCase();
    return allAnimals.filter((a) => {
      if (cat === "rare") {
        if (!a.rare) return false;
      } else if (cat !== "all" && a.category !== cat) {
        return false;
      }
      if (st === "discovered" && !a.discovered) return false;
      if (st === "undiscovered" && a.discovered) return false;
      if (q) {
        if (spoilerShield && !a.discovered) return false;
        const hay = `${a.name} ${t(`progress.wildlife_cat_${a.category}`)}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function filterTrackers(allTrackers, st = statusFilter, cat = selectedCat, qStr = searchQuery) {
    const q = qStr.trim().toLowerCase();
    return allTrackers.filter((item) => {
      if (cat !== "all" && item.category !== cat) return false;
      if (st !== "all" && item.status !== st) return false;
      if (q) {
        if (spoilerShield && item.status === "locked") return false;
        const hay = `${item.name} ${item.detail} ${t(`progress.cat_${item.category}`)}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  /* ---------------- Unified Filter Sheet (Weapons / Vehicles / Wildlife / Goals) ---------------- */

  function openFilterSheet(tabId, sd) {
    const root = document.getElementById("drawer-root");
    if (!root || !progressData) return;
    closeMoreMenu();
    const isGta6 = progressData.profile === "gta6";

    let draftStatus = "all";
    let draftCat = "all";
    let statusOptions = [];
    let categoryOptions = [];
    let computeCount = () => 0;
    let headerSub = "";

    if (tabId === "weapons") {
      const allWeps = weaponCatalog(sd);
      draftStatus = weaponStatus;
      draftCat = weaponCat;
      const seen = [];
      for (const w of allWeps) {
        if (w.category && !seen.includes(w.category)) seen.push(w.category);
      }
      if (allWeps.some((w) => w.variant)) seen.unshift("variants");
      statusOptions = [
        { id: "all", label: t("progress.wep_filter_all"), count: () => filterWeapons(allWeps, "all", draftCat, "").length },
        { id: "owned", label: t("progress.wep_filter_owned"), count: () => filterWeapons(allWeps, "owned", draftCat, "").length },
        { id: "unowned", label: t("progress.wep_filter_unowned"), count: () => filterWeapons(allWeps, "unowned", draftCat, "").length },
      ];
      categoryOptions = [
        { id: "all", label: t("progress.wep_all"), meta: `${allWeps.filter((w) => w.discovered !== false).length}/${allWeps.length}`, pct: null },
        ...seen.map((cat) => {
          const pool = allWeps.filter((w) => cat === "variants" ? w.variant : w.category === cat);
          const own = pool.filter((w) => w.discovered !== false).length;
          return {
            id: cat,
            label: t(`progress.wep_${cat}`),
            meta: `${own}/${pool.length}`,
            pct: pool.length ? (own / pool.length) * 100 : 0,
          };
        }),
      ];
      computeCount = () => filterWeapons(allWeps, draftStatus, draftCat, weaponQuery).length;
    } else if (tabId === "vehicles") {
      const veh = sd?.vehicles || {};
      const allItems = veh.items || [];
      const classes = veh.classes || [];
      const rosterDisc = allItems.filter((v) => v.discovered).length;
      const saveDisc = Number(veh.discovered_total || rosterDisc);
      if (saveDisc !== rosterDisc) {
        headerSub = t("progress.veh_save_total", { total: `${saveDisc} / ${veh.compendium_total || allItems.length}` });
      }
      draftStatus = vehStatus;
      draftCat = vehPageFilter;
      statusOptions = [
        { id: "all", label: t("progress.veh_filter_all"), count: () => filterVehicles(allItems, "all", draftCat, "").length },
        { id: "discovered", label: t("progress.veh_filter_discovered"), count: () => filterVehicles(allItems, "discovered", draftCat, "").length },
        { id: "undiscovered", label: t("progress.veh_filter_undiscovered"), count: () => filterVehicles(allItems, "undiscovered", draftCat, "").length },
      ];
      categoryOptions = [
        { id: "all", label: t("progress.veh_filter_all"), meta: `${rosterDisc}/${allItems.length}`, pct: allItems.length ? (rosterDisc / allItems.length) * 100 : 0 },
        ...classes.map((c) => ({
          id: c.page,
          label: vehPageLabel(c.page),
          meta: `${c.discovered}/${c.total}`,
          pct: Number(c.pct || 0),
        })),
      ];
      computeCount = () => filterVehicles(allItems, draftStatus, draftCat, vehQuery).length;
    } else if (tabId === "wildlife") {
      const anim = sd?.animals || {};
      const allAnimals = anim.items || [];
      const discTotal = allAnimals.filter((a) => a.discovered).length;
      const rareItems = allAnimals.filter((a) => a.rare);
      draftStatus = animalStatus;
      draftCat = animalCat;
      statusOptions = [
        { id: "all", label: t("progress.veh_filter_all"), count: () => filterAnimals(allAnimals, "all", draftCat, "").length },
        { id: "discovered", label: t("progress.veh_filter_discovered"), count: () => filterAnimals(allAnimals, "discovered", draftCat, "").length },
        { id: "undiscovered", label: t("progress.veh_filter_undiscovered"), count: () => filterAnimals(allAnimals, "undiscovered", draftCat, "").length },
      ];
      categoryOptions = [
        { id: "all", label: t("progress.wildlife_cat_all"), meta: `${discTotal}/${allAnimals.length}`, pct: allAnimals.length ? (discTotal / allAnimals.length) * 100 : 0 },
        ...(anim.by_category || []).map((c) => ({
          id: c.category,
          label: t(`progress.wildlife_cat_${c.category}`),
          meta: `${c.discovered}/${c.total}`,
          pct: c.total ? (c.discovered / c.total) * 100 : 0,
        })),
        ...(rareItems.length
          ? [
              {
                id: "rare",
                label: t("progress.wildlife_cat_rare"),
                meta: `${rareItems.filter((a) => a.discovered).length}/${rareItems.length}`,
                pct: (rareItems.filter((a) => a.discovered).length / rareItems.length) * 100,
              },
            ]
          : []),
      ];
      computeCount = () => filterAnimals(allAnimals, draftStatus, draftCat, animalQuery).length;
    } else if (tabId === "goals") {
      const allTrackers = progressData.trackers || [];
      const cats = progressData.categories || [];
      draftStatus = statusFilter;
      draftCat = selectedCat;
      statusOptions = [
        { id: "all", label: t("progress.filter_all"), count: () => filterTrackers(allTrackers, "all", draftCat, "").length },
        { id: "active", label: t("progress.filter_active"), count: () => filterTrackers(allTrackers, "active", draftCat, "").length },
        { id: "done", label: t("progress.filter_done"), count: () => filterTrackers(allTrackers, "done", draftCat, "").length },
        { id: "locked", label: t("progress.filter_locked"), count: () => filterTrackers(allTrackers, "locked", draftCat, "").length },
      ];
      categoryOptions =
        cats.length > 1
          ? [
              { id: "all", label: t("progress.cat_all"), meta: String(allTrackers.length), pct: null },
              ...cats.map((c) => ({
                id: c.id,
                label: t(`progress.cat_${c.id}`),
                meta: `${c.done_count}/${c.tracker_count}`,
                pct: c.tracker_count ? (c.done_count / c.tracker_count) * 100 : 0,
              })),
            ]
          : [];
      computeCount = () => filterTrackers(allTrackers, draftStatus, draftCat, searchQuery).length;
    }

    function renderSheetBody() {
      const n = computeCount();
      root.innerHTML = `
        <div class="drawer-backdrop progress-dossier-backdrop ${isGta6 ? "theme-gta6" : ""}" id="pv-filter-backdrop">
          <aside class="drawer-panel progress-dossier-panel pv-filter-sheet" role="dialog" aria-modal="true" aria-label="${esc(t("progress.filter_title"))}">
            <div class="drawer-head">
              <div class="dossier-head-meta">
                <h2 class="drawer-title">${esc(t("progress.filter_title"))}</h2>
                ${headerSub ? `<span class="pv-filter-sub tabular-num">${esc(headerSub)}</span>` : ""}
              </div>
              <button type="button" class="icon-btn" id="btn-filter-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
            </div>
            <div class="drawer-body pv-filter-sheet-body">
              <div class="pv-filter-group">
                <div class="pv-filter-group-label">${esc(t("progress.filter_status"))}</div>
                <div class="pv-opt-list">
                  ${statusOptions
                    .map(
                      (opt) => `
                      <button type="button" class="pv-opt-row ${draftStatus === opt.id ? "active" : ""}" data-draft-status="${esc(opt.id)}">
                        <span class="pv-opt-label">${esc(opt.label)}</span>
                        <span class="pv-opt-right tabular-num">
                          <span>${opt.count()}</span>
                          <span class="pv-opt-check" aria-hidden="true">${draftStatus === opt.id ? uiIcons.check : ""}</span>
                        </span>
                      </button>`
                    )
                    .join("")}
                </div>
              </div>

              ${
                categoryOptions.length
                  ? `<div class="pv-filter-group">
                       <div class="pv-filter-group-label">${esc(t("progress.filter_category"))}</div>
                       <div class="pv-opt-list">
                         ${categoryOptions
                           .map(
                             (opt) => `
                             <button type="button" class="pv-opt-row ${draftCat === opt.id ? "active" : ""}" data-draft-cat="${esc(opt.id)}">
                               <div class="pv-opt-cat-main">
                                 <span class="pv-opt-label">${esc(opt.label)}</span>
                                 ${
                                   opt.pct !== null
                                     ? `<div class="pv-line-track xs"><div class="pv-line-fill ${opt.pct >= 100 ? "done" : "teal"}" style="width:${Math.min(100, opt.pct)}%"></div></div>`
                                     : ""
                                 }
                               </div>
                               <span class="pv-opt-right tabular-num">
                                 <span>${esc(opt.meta)}</span>
                                 <span class="pv-opt-check" aria-hidden="true">${draftCat === opt.id ? uiIcons.check : ""}</span>
                               </span>
                             </button>`
                           )
                           .join("")}
                       </div>
                     </div>`
                  : ""
              }
            </div>
            <div class="pv-filter-foot">
              <button type="button" class="pv-btn-ghost" id="btn-filter-reset">${esc(t("progress.filter_reset"))}</button>
              <button type="button" class="pv-btn-primary" id="btn-filter-apply">${esc(t("progress.filter_view_n", { count: n }))}</button>
            </div>
          </aside>
        </div>`;

      const panel = root.querySelector(".pv-filter-sheet");
      pushOverlay({ id: "progress-filter", container: panel, onClose: closeOverlayDrawer });

      root.querySelector("#btn-filter-close")?.addEventListener("click", closeOverlayDrawer);
      root.querySelector("#pv-filter-backdrop")?.addEventListener("click", (e) => {
        if (e.target.id === "pv-filter-backdrop") closeOverlayDrawer();
      });

      root.querySelectorAll("[data-draft-status]").forEach((btn) => {
        btn.addEventListener("click", () => {
          draftStatus = btn.dataset.draftStatus || "all";
          renderSheetBody();
        });
      });
      root.querySelectorAll("[data-draft-cat]").forEach((btn) => {
        btn.addEventListener("click", () => {
          draftCat = btn.dataset.draftCat || "all";
          renderSheetBody();
        });
      });

      root.querySelector("#btn-filter-reset")?.addEventListener("click", () => {
        draftCat = "all";
        draftStatus = "all";
        renderSheetBody();
      });

      root.querySelector("#btn-filter-apply")?.addEventListener("click", () => {
        if (tabId === "weapons") {
          weaponStatus = draftStatus;
          weaponCat = draftCat;
        } else if (tabId === "vehicles") {
          vehStatus = draftStatus;
          vehPageFilter = draftCat;
        } else if (tabId === "wildlife") {
          animalStatus = draftStatus;
          animalCat = draftCat;
        } else if (tabId === "goals") {
          statusFilter = draftStatus;
          selectedCat = draftCat;
          onRouteChange?.(getRouteFragment());
        }
        closeOverlayDrawer();
        renderTabSection();
      });
    }

    renderSheetBody();
  }

  /* ---------------- Tab 1: Overview (Owns Hero Artwork In-Flow) ---------------- */

  function buildOverviewTabHtml(sd) {
    const d = progressData;
    const g = d.game || {};
    const ov = d.overview || {};
    const trSum = ov.trophies;
    const ds = d.data_sources || {};
    const { save: activeSave, isHistory } = getActiveSave();
    const displayStoryPct = isHistory && activeSave ? activeSave.completion_pct : ov.story_pct;
    const displayChapter = activeSave?.title || "";

    const heroImg = g.hero_url || g.icon_url || "";
    const metaParts = [formatPlaytime(g.playtime_seconds)];
    if (displayChapter) metaParts.push(displayChapter);
    const clkStr = fmtGameClock(sd?.game_clock);
    if (clkStr) metaParts.push(clkStr);
    if (ds.uds_synced_at && !isHistory) metaParts.push(t("progress.updated_inline", { time: formatRelativeTime(ds.uds_synced_at) }));

    const overallPct = sd.completion?.overall_pct ?? (isHistory ? null : ov.overall_completion_pct);
    const comp = sd.compendium_summary?.total ? sd.compendium_summary : ov.compendium;
    const chal = sd.challenges?.total > 0 ? sd.challenges : ov.challenges;
    const metrics = [];
    if (overallPct !== null && overallPct !== undefined) {
      metrics.push(`
        <div class="pv-metric-cell">
          <div class="pv-metric-top">
            <span>${esc(t("progress.metric_overall"))}</span>
            <span class="tabular-num">${esc(fmtPct(overallPct))}</span>
          </div>
          <div class="pv-metric-val tabular-num">${esc(fmtPct(overallPct))}</div>
          <div class="pv-line-track"><div class="pv-line-fill" style="width:${Math.min(100, Number(overallPct) || 0)}%"></div></div>
        </div>`);
    }
    if (comp) {
      metrics.push(`
        <button type="button" class="pv-metric-cell clickable" id="btn-kpi-compendium">
          <div class="pv-metric-top">
            <span>${esc(t("progress.metric_compendium"))}</span>
            <span class="tabular-num">${esc(fmtPct(comp.pct))} ›</span>
          </div>
          <div class="pv-metric-val tabular-num">${comp.discovered} <span>/ ${comp.total}</span></div>
          <div class="pv-line-track"><div class="pv-line-fill teal" style="width:${Math.min(100, comp.pct)}%"></div></div>
        </button>`);
    }
    if (chal) {
      metrics.push(`
        <button type="button" class="pv-metric-cell clickable" id="btn-kpi-challenges">
          <div class="pv-metric-top">
            <span>${esc(t("progress.metric_challenges"))}</span>
            <span class="tabular-num">${esc(fmtPct(chal.pct))} ›</span>
          </div>
          <div class="pv-metric-val tabular-num">${chal.completed} <span>/ ${chal.total}</span></div>
          <div class="pv-line-track"><div class="pv-line-fill amber" style="width:${Math.min(100, chal.pct)}%"></div></div>
        </button>`);
    }
    if (trSum) {
      metrics.push(`
        <button type="button" class="pv-metric-cell clickable" id="btn-kpi-trophies">
          <div class="pv-metric-top">
            <span>${esc(t("progress.metric_trophies"))}</span>
            <span class="tabular-num">${trSum.progress_pct || 0}% ›</span>
          </div>
          <div class="pv-metric-val tabular-num">${trSum.earned_count} <span>/ ${trSum.total_count}</span></div>
          <div class="pv-line-track"><div class="pv-line-fill" style="width:${Math.min(100, trSum.progress_pct || 0)}%"></div></div>
        </button>`);
    }

    const ch = sd.characters || {};
    const jason = ch.jason || {};
    const lucia = ch.lucia || {};
    const rel = ch.relationship || {};
    const couple = sd.couple || {};
    const favorites = sd.favorites || {};
    const lifestyle = sd.lifestyle || {};
    const spending = sd.spending || {};
    const wanted = sd.wanted || {};
    const schemaVer = Number(sd.schema_ver || 0);
    const cr = sd.career || {};
    const gangOps = sd.gang_operations || [];
    const ledger = sd.bank_ledger || [];
    const zh = isZh();

    const fmtTimer = (rawSec) => {
      const s = Math.max(0, Math.round(Number(rawSec) || 0));
      if (!s) return "—";
      const h = Math.floor(s / 3600);
      const m = Math.floor((s % 3600) / 60);
      const rem = s % 60;
      if (h > 0) return m > 0 ? (zh ? `${h}小时 ${m}分` : `${h}h ${m}m`) : zh ? `${h}小时` : `${h}h`;
      if (m > 0) return rem > 0 ? (zh ? `${m}分 ${rem}秒` : `${m}m ${rem}s`) : zh ? `${m}分` : `${m}m`;
      return zh ? `${rem}秒` : `${rem}s`;
    };

    const renderCharBlock = (name, monogram, accentCls, c, modeKey) => {
      const totalCash = Number(c.money || 0);
      const bankCash = Number(c.bank || 0);
      const cashOnHand = Math.max(0, totalCash - bankCash);
      const hasSplit = totalCash > 0 && (bankCash > 0 || cashOnHand > 0);
      return `
      <div class="pv-char-block ${accentCls}">
        <div class="pv-char-top">
          <button type="button" class="pv-char-identity pv-char-id-btn" data-char-mode="${modeKey}">
            ${
              c.avatar_url
                ? `<img class="pv-char-avatar" src="${esc(c.avatar_url)}" alt="${esc(name)}" decoding="async" />`
                : `<div class="pv-char-avatar pv-char-avatar-fallback">${esc(monogram)}</div>`
            }
            <div class="pv-char-id-copy">
              <div class="pv-char-name">${esc(name)} <span class="pv-char-solo-link">${esc(zh ? "档案 ›" : "Profile ›")}</span></div>
              <div class="pv-char-earned tabular-num">${esc(t("progress.char_earned"))} ${esc(fmtMoney(c.earned))}${c.playtime_sec ? ` · ${esc(fmtTimer(c.playtime_sec))}` : ""}</div>
            </div>
          </button>
          <div class="pv-char-money-box">
            <span class="pv-char-money-label">${esc(t("progress.char_money"))}</span>
            <strong class="pv-char-money tabular-num">${esc(fmtMoney(totalCash))}</strong>
          </div>
        </div>
        ${
          hasSplit
            ? `<div class="pv-cash-split tabular-num">
                 <span>${esc(t("progress.char_bank"))} <strong>${esc(fmtMoney(bankCash))}</strong></span>
                 <span class="${cashOnHand >= 1000 ? "pv-cash-warn" : ""}">${esc(t("progress.char_cash_hand"))} <strong>${esc(fmtMoney(cashOnHand))}</strong></span>
               </div>`
            : ""
        }
        <div class="pv-char-stats">
          <div class="pv-mini-stat"><span>${esc(t("progress.char_kills"))}</span><strong class="tabular-num">${Number(c.kills || 0).toLocaleString()}</strong></div>
          <div class="pv-mini-stat"><span>${esc(t("progress.char_headshots"))}</span><strong class="tabular-num">${Number(c.headshots || 0).toLocaleString()}${c.kills ? ` (${fmtPct(c.headshot_pct)})` : ""}</strong></div>
          <div class="pv-mini-stat"><span>${esc(t("progress.char_furthest"))}</span><strong class="tabular-num">${c.furthest_kill_m ? `${c.furthest_kill_m} m` : "—"}</strong></div>
          <div class="pv-mini-stat"><span>${esc(t("progress.char_deaths"))}</span><strong class="tabular-num">${Number(c.deaths || 0).toLocaleString()}</strong></div>
        </div>
        ${
          (c.owned_weapons || []).length
            ? `<div class="pv-char-loadout-line">
                 <span class="pv-loadout-key">${esc(t("progress.char_loadout"))}</span>
                 <span class="pv-loadout-val">${esc(c.owned_weapons.join(" · "))}</span>
               </div>`
            : ""
        }
      </div>`;
    };

    const renderSoloCharStage = (modeKey) => {
      const isJason = modeKey === "jason";
      const c = isJason ? jason : lucia;
      const otherKey = isJason ? "lucia" : "jason";
      const fullName = isJason
        ? zh ? "杰森·杜瓦" : "Jason Duval"
        : zh ? "露西娅·卡米诺斯" : "Lucia Caminos";
      const otherShort = isJason ? t("progress.char_lucia") : t("progress.char_jason");
      const totalCash = Number(c.money || 0);
      const bankCash = Number(c.bank || 0);
      const cashOnHand = Math.max(0, totalCash - bankCash);
      const hasRpg = schemaVer >= 9 && (c.strength_lv || c.cardio_lv || c.focus_lv);
      const rows = [
        [zh ? "总资产" : "Total Cash", fmtMoney(totalCash)],
        [zh ? "游玩时长" : "Playtime", fmtTimer(c.playtime_sec)],
        [zh ? "银行存款" : "Bank", fmtMoney(bankCash)],
        [zh ? "随身现金" : "Cash on Hand", fmtMoney(cashOnHand)],
        [zh ? "生涯收入" : "Total Earned", fmtMoney(c.earned)],
        [zh ? "生涯花费" : "Total Spent", c.spent ? fmtMoney(c.spent) : "—"],
        [zh ? "击杀数" : "Kills", Number(c.kills || 0).toLocaleString()],
        [zh ? "爆头 / 率" : "Headshots", c.kills ? `${Number(c.headshots || 0).toLocaleString()} (${fmtPct(c.headshot_pct)})` : "0"],
        [zh ? "最远击杀" : "Furthest Kill", c.furthest_kill_m ? `${c.furthest_kill_m} m` : "—"],
        [zh ? "死亡次数" : "Deaths", Number(c.deaths || 0).toLocaleString()],
      ];
      if (schemaVer >= 9) {
        rows.push([
          zh ? "参与抢劫" : "Robberies",
          c.clean_robberies
            ? `${Number(c.robberies || 0)} (${zh ? "完美" : "clean"} ${c.clean_robberies})`
            : String(Number(c.robberies || 0)),
        ]);
        rows.push([
          zh ? "通缉 / 最长逃脱" : "Wanted / Longest",
          c.wanted_times ? `${c.wanted_times} ${zh ? "次" : "×"} · ${fmtTimer(c.wanted_longest_sec)}` : "—",
        ]);
      }
      const favWep = c.favorite_weapon;
      const favVeh = c.favorite_vehicle;
      return `
        <div class="pv-char-solo-card ${isJason ? "char-jason" : "char-lucia"}">
          <div class="pv-solo-portrait">
            ${
              c.avatar_url
                ? `<img src="${esc(c.avatar_url)}" alt="${esc(fullName)}" decoding="async" />`
                : `<div class="pv-char-avatar-fallback" style="width:100%;height:100%;font-size:48px">${isJason ? "J" : "L"}</div>`
            }
            <div class="pv-solo-portrait-cap">
              <span>${esc(zh ? "当前持有" : "Current Cash")}</span>
              <strong class="tabular-num">${esc(fmtMoney(totalCash))}</strong>
            </div>
          </div>
          <div class="pv-solo-sheet">
            <div class="pv-solo-head">
              <h3>${esc(fullName)}</h3>
              <button type="button" class="pv-solo-switch-other" data-char-mode="${otherKey}">
                ${esc(zh ? `切换 ${otherShort} →` : `Switch to ${otherShort} →`)}
              </button>
            </div>
            <div class="pv-solo-rose-line" aria-hidden="true"></div>
            ${
              hasRpg
                ? `<div class="pv-solo-rpg-row tabular-num">
                     <span class="pv-rpg-pill">${esc(zh ? "力量" : "Strength")} <strong>Lv.${c.strength_lv || 1}/4</strong></span>
                     <span class="pv-rpg-pill">${esc(zh ? "有氧" : "Cardio")} <strong>Lv.${c.cardio_lv || 1}/4</strong></span>
                     <span class="pv-rpg-pill">${esc(zh ? "专注" : "Focus")} <strong>Lv.${c.focus_lv || 1}/4</strong></span>
                     ${c.workouts ? `<span class="pv-rpg-pill">${esc(zh ? "健身完成" : "Workouts")} <strong>${c.workouts}</strong></span>` : ""}
                     ${c.health_state ? `<span class="pv-rpg-pill">${esc(zh ? "状态" : "Health")} <strong>${esc(c.health_state === "Healthy" && zh ? "健康" : c.health_state)}</strong></span>` : ""}
                   </div>`
                : ""
            }
            <dl class="pv-solo-rows tabular-num">
              ${rows.map(([k, v]) => `<div class="pv-solo-row"><dt>${esc(k)}</dt><dd>${esc(v)}</dd></div>`).join("")}
            </dl>
            ${
              favWep || favVeh
                ? `<div class="pv-solo-favs">
                     ${
                       favWep
                         ? `<button type="button" class="pv-solo-fav-card" data-jump-weapon="${esc(favWep.name || favWep.id || "")}">
                              ${favWep.image_url ? `<img src="${esc(favWep.image_url)}" alt="" loading="lazy" decoding="async" />` : ""}
                              <div><span>${esc(zh ? "最爱武器" : "Favorite Weapon")}</span><strong>${esc(favWep.name)}</strong></div>
                            </button>`
                         : ""
                     }
                     ${
                       favVeh
                         ? `<button type="button" class="pv-solo-fav-card" data-jump-vehicle="${esc(favVeh.name || favVeh.id || "")}">
                              ${favVeh.image_url ? `<img src="${esc(favVeh.image_url)}" alt="" loading="lazy" decoding="async" />` : ""}
                              <div><span>${esc(zh ? "最爱载具" : "Favorite Vehicle")}</span><strong>${esc(favVeh.name)}</strong></div>
                            </button>`
                         : ""
                     }
                   </div>`
                : ""
            }
            ${
              (c.owned_weapons || []).length
                ? `<div class="pv-char-loadout-line" style="margin-top:12px">
                     <span class="pv-loadout-key">${esc(t("progress.char_loadout"))}</span>
                     <span class="pv-loadout-val">${esc(c.owned_weapons.join(" · "))}</span>
                   </div>`
                : ""
            }
          </div>
        </div>`;
    };

    const charStageHtml = `
      <div class="pv-char-stage">
        <div class="pv-char-mode-head">
          <div class="pv-char-mode-bar" role="tablist" aria-label="${esc(zh ? "主角视图切换" : "Protagonist view switcher")}">
            ${[
              ["both", zh ? "双人总览" : "Both"],
              ["jason", t("progress.char_jason")],
              ["lucia", t("progress.char_lucia")],
            ]
              .map(
                ([id, label]) => `
              <button type="button" role="tab" aria-selected="${overviewCharMode === id}"
                class="pv-char-mode-btn ${overviewCharMode === id ? "active" : ""}"
                data-char-mode="${id}">${esc(label)}</button>`
              )
              .join("")}
          </div>
          <button type="button" class="pv-share-trigger" id="btn-pv-open-share">
            ${SHARE_POSTER_ICON}
            <span>${esc(zh ? "生成分享海报" : "Share Poster")}</span>
          </button>
        </div>
        ${
          overviewCharMode === "both"
            ? `<div class="pv-char-grid">
                 ${renderCharBlock(t("progress.char_jason"), "J", "char-jason", jason, "jason")}
                 ${renderCharBlock(t("progress.char_lucia"), "L", "char-lucia", lucia, "lucia")}
               </div>`
            : renderSoloCharStage(overviewCharMode)
        }
      </div>`;

    const favEntries = [
      ["weapon", zh ? "武器" : "Weapon", favorites.weapon, "weapon"],
      ["land", zh ? "陆上载具" : "Land Vehicle", favorites.land || favorites.vehicle, "vehicle"],
      ["water", zh ? "水上载具" : "Water Vehicle", favorites.water, "vehicle"],
      ["air", zh ? "飞行载具" : "Air Vehicle", favorites.air, "vehicle"],
      ["radio", zh ? "无线电台" : "Radio Station", favorites.radio, null],
      ["exercise", zh ? "最爱锻炼" : "Exercise", favorites.exercise, null],
      ["food", zh ? "最爱食物" : "Food", favorites.food, null],
      ["drink", zh ? "最爱饮品" : "Drink", favorites.drink, null],
      ["alcohol", zh ? "最爱酒类" : "Alcohol", favorites.alcohol, null],
    ].filter(([, , item]) => item && item.name);

    const favoritesCardHtml = favEntries.length
      ? `
        <div class="pv-block">
          <h3 class="pv-block-heading">${esc(zh ? "我的最爱" : "My Favorites")}</h3>
          <div class="pv-fav-grid">
            ${favEntries
              .map(([, label, item, jumpKind]) => {
                const jumpAttr =
                  jumpKind === "weapon"
                    ? `data-jump-weapon="${esc(item.name || item.id || "")}"`
                    : jumpKind === "vehicle"
                      ? `data-jump-vehicle="${esc(item.name || item.id || "")}"`
                      : "";
                const tag = jumpAttr ? "button" : "div";
                return `
                  <${tag} ${jumpAttr ? 'type="button"' : ""} class="pv-fav-card ${jumpAttr ? "clickable" : ""}" ${jumpAttr}>
                    ${
                      item.image_url
                        ? `<div class="pv-fav-thumb"><img src="${esc(item.image_url)}" alt="" loading="lazy" decoding="async" /></div>`
                        : ""
                    }
                    <div class="pv-fav-copy">
                      <span>${esc(label)}</span>
                      <strong title="${esc(item.name)}">${esc(item.name)}</strong>
                    </div>
                  </${tag}>`;
              })
              .join("")}
          </div>
        </div>`
      : "";

    const spendTotal = Number(spending.total || 0);
    const spendSegs = [
      { key: "vehicles", label: zh ? "载具" : "Vehicles", val: Number(spending.vehicles || 0), cls: "seg-teal" },
      { key: "weapons", label: zh ? "武器" : "Weapons", val: Number(spending.weapons || 0), cls: "seg-rose" },
      { key: "appearance", label: zh ? "外观" : "Appearance", val: Number(spending.appearance || 0), cls: "seg-amber" },
      { key: "food_retail", label: zh ? "饮食零售" : "Retail", val: Number(spending.food_retail || 0), cls: "seg-violet" },
      { key: "services", label: zh ? "服务" : "Services", val: Number(spending.services || 0), cls: "seg-sky" },
    ].filter((x) => x.val > 0);

    const personaTags = [];
    if (Number(couple.holding_hands_sec || 0) >= 60) personaTags.push(zh ? "牵手狂魔" : "Hand-in-Hand");
    if (Number(lifestyle.zombix || 0) >= 10) personaTags.push(zh ? "僵立停续命派" : "Zombix Regular");
    if (Number(spending.vehicles || 0) >= Math.max(5000, spendTotal * 0.35)) personaTags.push(zh ? "载具烧钱党" : "Gearhead");
    if (Number(spending.appearance || 0) >= Math.max(3000, spendTotal * 0.25)) personaTags.push(zh ? "罪城潮人" : "Style Icon");
    if (Number(lifestyle.shots_fired || 0) >= 500 || Number(spending.weapons || 0) >= Math.max(4000, spendTotal * 0.25)) {
      personaTags.push(zh ? "火力压制者" : "Heavy Firepower");
    }
    if ((Number(jason.workouts || 0) + Number(lucia.workouts || 0)) >= 5) personaTags.push(zh ? "铁馆常客" : "Gym Rat");
    if (Number(wanted.times_wanted || 0) >= 10 && Number(wanted.busted || 0) === 0) personaTags.push(zh ? "零被捕幽灵" : "Untouchable");

    const lifeChips = [
      [zh ? "僵立停" : "Zombix", lifestyle.zombix],
      [zh ? "肾上腺素" : "Adrenaline", lifestyle.adrenaline],
      [zh ? "防弹衣" : "Armor", lifestyle.armor],
      [zh ? "食物" : "Food", lifestyle.food],
      [zh ? "饮品" : "Drink", lifestyle.drink],
      [zh ? "酒类" : "Alcohol", lifestyle.alcohol],
      [zh ? "香烟" : "Cigarettes", lifestyle.cigarettes],
      [zh ? "雪茄" : "Cigars", lifestyle.cigars],
      [zh ? "电子烟" : "Vape", lifestyle.vape],
      [zh ? "大麻" : "Weed", lifestyle.weed],
    ].filter(([, v]) => Number(v || 0) > 0);

    const hasLifeCard = spendTotal > 0 || lifeChips.length > 0 || personaTags.length > 0;
    const hasWantedCard =
      Number(wanted.times_wanted || 0) > 0 ||
      Number(wanted.stars_gained || 0) > 0 ||
      Number(wanted.longest_chase_sec || 0) > 0;

    const lifeAndWantedHtml =
      hasLifeCard || hasWantedCard
        ? `
          <div class="pv-life-wanted-grid">
            ${
              hasLifeCard
                ? `<div class="pv-fun-card">
                     <div class="pv-fun-head">
                       <h4>${esc(zh ? "雷奥奈达生活志" : "Leonida Lifestyle")}</h4>
                       ${spendTotal > 0 ? `<span class="tabular-num">${esc(zh ? "已追踪消费" : "Tracked spend")} ${esc(fmtMoney(spendTotal))}</span>` : ""}
                     </div>
                     ${
                       personaTags.length
                         ? `<div class="pv-persona-row">${personaTags.slice(0, 5).map((tg) => `<span class="pv-persona-tag">${esc(tg)}</span>`).join("")}</div>`
                         : ""
                     }
                     ${
                       spendSegs.length
                         ? `<div class="pv-spend-box">
                              <div class="pv-spend-bar">
                                ${spendSegs.map((s) => `<span class="${s.cls}" style="width:${Math.max(3, (s.val / spendTotal) * 100).toFixed(1)}%" title="${esc(s.label)}: ${esc(fmtMoney(s.val))}"></span>`).join("")}
                              </div>
                              <div class="pv-spend-legend tabular-num">
                                ${spendSegs.map((s) => `<span><i class="${s.cls}"></i>${esc(s.label)} ${esc(fmtMoney(s.val))}</span>`).join("")}
                              </div>
                            </div>`
                         : ""
                     }
                     ${
                       lifeChips.length
                         ? `<div class="pv-life-chips tabular-num">
                              ${lifeChips.map(([k, v]) => `<span>${esc(k)} <strong>${Number(v).toLocaleString()}</strong></span>`).join("")}
                            </div>`
                         : ""
                     }
                   </div>`
                : ""
            }
            ${
              hasWantedCard
                ? `<div class="pv-fun-card">
                     <div class="pv-fun-head">
                       <h4>${esc(zh ? "通缉与生存高光" : "Wanted & Survival")}</h4>
                       ${wanted.max_star_evaded ? `<span class="pv-star-badge tabular-num">${esc(zh ? `最高逃脱 ${wanted.max_star_evaded}★` : `Max Evaded ${wanted.max_star_evaded}★`)}</span>` : ""}
                     </div>
                     <div class="pv-wanted-grid tabular-num">
                       <div class="pv-wanted-cell">
                         <span>${esc(zh ? "累计被通缉" : "Times Wanted")}</span>
                         <strong>${Number(wanted.times_wanted || 0).toLocaleString()} ${esc(zh ? "次" : "×")}</strong>
                       </div>
                       <div class="pv-wanted-cell">
                         <span>${esc(zh ? "最长逃脱耗时" : "Longest Chase")}</span>
                         <strong>${esc(fmtTimer(wanted.longest_chase_sec))}</strong>
                       </div>
                       <div class="pv-wanted-cell">
                         <span>${esc(zh ? "逃脱 / 累计星数" : "Stars Evaded / Gained")}</span>
                         <strong>${Number(wanted.stars_evaded || 0)} / ${Number(wanted.stars_gained || 0)}</strong>
                       </div>
                       <div class="pv-wanted-cell">
                         <span>${esc(zh ? "被捕 · 死亡/被捕损失" : "Busted · Lost Cash")}</span>
                         <strong>${Number(wanted.busted || 0)} · ${esc(fmtMoney(Number(wanted.lost_on_death || 0) + Number(wanted.lost_on_arrest || 0)))}</strong>
                       </div>
                     </div>
                   </div>`
                : ""
            }
          </div>`
        : "";

    const v9HintHtml =
      schemaVer > 0 && schemaVer < 9
        ? `<div class="pv-v9-hint">${esc(
            zh
              ? "当前展示为旧版存档缓存；PS5 在线时点右上角「⋯ → 刷新存档」，即可解锁牵手时长、我的最爱、角色 RPG 体能等级、生活志与通缉高光。"
              : "Showing cached v8 save summary; tap ⋯ → Refresh Saves while PS5 is online to unlock holding-hands time, My Favorites, RPG stats, lifestyle & wanted highlights."
          )}</div>`
        : "";

    const relScore = Number(rel.score || 0);
    const relPct = Math.min(100, Math.max(0, relScore));

    const careerCells = [
      {
        label: t("progress.career_kills"),
        val: Number(cr.kills || 0).toLocaleString(),
        sub: cr.kills ? t("progress.career_headshot_sub", { hs: cr.headshots || 0, pct: fmtPct(cr.headshot_pct) }) : "",
      },
      { label: t("progress.career_speed"), val: cr.fastest_speed_kmh ? `${cr.fastest_speed_kmh} km/h` : "—", sub: "" },
      { label: t("progress.career_furthest"), val: cr.furthest_kill_m ? `${cr.furthest_kill_m} m` : "—", sub: "" },
      {
        label: t("progress.career_regions"),
        val: cr.fog_regions_total
          ? `${Number(cr.fog_regions || 0).toLocaleString()} / ${Number(cr.fog_regions_total).toLocaleString()}`
          : Number(cr.fog_regions || 0).toLocaleString(),
        sub: cr.fog_pct ? fmtPct(cr.fog_pct) : "",
      },
      {
        label: t("progress.career_crime"),
        val: String(Number(cr.robberies_count || 0) + Number(cr.carjackings || 0)),
        sub: t("progress.career_crime_sub", { rob: cr.robberies_count || 0, car: cr.carjackings || 0 }),
      },
      { label: t("progress.career_photos"), val: Number(cr.photos_count || 0).toLocaleString(), sub: "" },
    ];

    const hasLower = gangOps.length > 0 || ledger.length > 0;

    return `
      <section class="pv-section pv-overview-sec">
        <div class="pv-hero-stage">
          ${heroImg ? `<img class="pv-hero-stage-img" src="${esc(heroImg)}" alt="" decoding="async" />` : ""}
          <div class="pv-hero-stage-scrim" aria-hidden="true"></div>
          <div class="pv-hero-stage-content">
            <div class="pv-hero-stage-left">
              <h1 class="pv-hero-stage-title">${esc(g.name)}</h1>
              <div class="pv-hero-stage-meta">
                ${metaParts.map((p) => `<span>${esc(p)}</span>`).join('<span class="pv-sep" aria-hidden="true">·</span>')}
              </div>
            </div>
            ${
              displayStoryPct !== null && displayStoryPct !== undefined
                ? `<div class="pv-hero-stage-pct">
                     <strong class="pv-big-num tabular-num">${esc(fmtPct(displayStoryPct))}</strong>
                     <span>${esc(t("progress.metric_story"))}</span>
                   </div>`
                : ""
            }
          </div>
        </div>

        ${metrics.length ? `<div class="pv-metric-strip">${metrics.join("")}</div>` : ""}

        ${charStageHtml}

        ${
          relScore > 0 || rel.level
            ? (() => {
                // Schema < 9 stored 0-based relationshipLevel (3 = official Lv.4 亡命同行)
                const rawLv = Number(rel.level || 0);
                const normalizedLv = schemaVer < 9 && rawLv <= 3 && (relScore >= 100 || rawLv >= 0)
                  ? Math.min(4, rawLv + 1)
                  : rawLv;
                const lv = Math.max(1, Math.min(4, normalizedLv || 1));
                const tiers = zh
                  ? [
                      { lv: 1, short: "疏离", name: "感情疏离 (Running on Empty)" },
                      { lv: 2, short: "搭档", name: "犯罪搭档 (Partners in Crime)" },
                      { lv: 3, short: "热恋", name: "热恋期 (Crazy in Love)" },
                      { lv: 4, short: "亡命同行", name: "亡命同行 (Hot Together)" },
                    ]
                  : [
                      { lv: 1, short: "Empty", name: "Running on Empty" },
                      { lv: 2, short: "Partners", name: "Partners in Crime" },
                      { lv: 3, short: "In Love", name: "Crazy in Love" },
                      { lv: 4, short: "Hot Together", name: "Hot Together" },
                    ];
                const curTier = tiers[lv - 1] || tiers[0];
                const jSec = Number(couple.jason_time_sec || jason.playtime_sec || 0);
                const lSec = Number(couple.lucia_time_sec || lucia.playtime_sec || 0);
                const splitTotal = jSec + lSec;
                const jPct = splitTotal > 0 ? Math.round((jSec / splitTotal) * 100) : 50;
                const coupleChips = [
                  [zh ? "牵手时长" : "Holding Hands", couple.holding_hands_sec ? fmtTimer(couple.holding_hands_sec) : ""],
                  [zh ? "共同游玩" : "Together", couple.together_time_sec ? fmtTimer(couple.together_time_sec) : ""],
                  [zh ? "共同抢劫" : "Joint Robberies", couple.joint_robberies ? `${couple.joint_robberies} ${zh ? "次" : "×"}` : ""],
                  [zh ? "共同袭点" : "Joint Raids", couple.joint_gang_ops ? `${couple.joint_gang_ops} ${zh ? "次" : "×"}` : ""],
                ].filter(([, val]) => Boolean(val));
                return `
                  <div class="pv-bond-card">
                    <div class="pv-bond-head">
                      <div>
                        <span class="pv-bond-label">${esc(t("progress.relationship_label"))}</span>
                        <div class="pv-bond-tier-name">${esc(curTier.name)}</div>
                      </div>
                      <span class="pv-bond-score tabular-num"><strong>Lv.${lv}</strong> / 4 · ${relScore}/100</span>
                    </div>
                    <div class="pv-bond-tiers" aria-hidden="true">
                      ${tiers
                        .map(
                          (tr) => `
                          <div class="pv-bond-tier ${tr.lv < lv ? "passed" : tr.lv === lv ? "current" : ""}">
                            <div class="pv-bond-tier-bar"></div>
                            <span>Lv.${tr.lv} ${esc(tr.short)}</span>
                          </div>`
                        )
                        .join("")}
                    </div>
                    ${
                      splitTotal > 0
                        ? `<div class="pv-couple-split tabular-num">
                             <div class="pv-couple-split-labels">
                               <span>${esc(t("progress.char_jason"))} <strong>${jPct}%</strong> · ${esc(fmtTimer(jSec))}</span>
                               <span>${esc(t("progress.char_lucia"))} <strong>${100 - jPct}%</strong> · ${esc(fmtTimer(lSec))}</span>
                             </div>
                             <div class="pv-couple-split-bar"><span style="width:${jPct}%"></span></div>
                           </div>`
                        : ""
                    }
                    ${
                      coupleChips.length
                        ? `<div class="pv-couple-chips tabular-num">
                             ${coupleChips.map(([k, v]) => `<span>${esc(k)} <strong>${esc(v)}</strong></span>`).join("")}
                           </div>`
                        : ""
                    }
                    <details class="pv-bond-guide">
                      <summary>${esc(zh ? "羁绊机制与结局影响（无剧透）" : "Bond mechanics & ending impact (spoiler-free)")}</summary>
                      <div class="pv-bond-guide-body">
                        <p><strong>${esc(zh ? "结局影响" : "Endings")}：</strong>${esc(
                          zh
                            ? "满级 Lv.4「亡命同行」是解锁最佳真结局的关键条件之一（另需保持专业犯罪档案与充足家庭存款）；若在第 5 章前跌至 Lv.1–2，将触发关系破裂/分道扬镳分支。"
                            : "Max Lv.4 (Hot Together) is required for the best true ending (alongside a Professional criminal profile and sufficient shared savings). Dropping to Lv.1–2 by Chapter 5 unlocks the Breakup branch."
                        )}</p>
                        <p><strong>${esc(zh ? "如何提升" : "How to raise")}：</strong>${esc(
                          zh
                            ? "结伴抢劫与作案、共同参加健身/夜店/运动等开放世界活动、及时回复搭档来电短信、选择支持性对话；避免长期冷落或对抗性选项。"
                            : "Commit robberies and heists together, do shared activities (gym, clubs, sports), reply promptly to calls/texts, and choose supportive dialogue. Avoid neglecting your partner."
                        )}</p>
                      </div>
                    </details>
                  </div>`;
              })()
            : ""
        }

        ${v9HintHtml}
        ${favoritesCardHtml}
        ${lifeAndWantedHtml}

        ${
          sd.completion?.breakdown && Object.keys(sd.completion.breakdown).length
            ? `<details class="pv-breakdown-details">
                 <summary class="pv-breakdown-summary">
                   <span>${esc(t("progress.breakdown_title"))}</span>
                   <strong class="tabular-num">${esc(fmtPct(overallPct || 0))}</strong>
                 </summary>
                 <div class="pv-challenge-grid" style="margin-top:10px">
                   ${Object.entries(sd.completion.breakdown)
                     .map(([k, val]) => `
                       <div class="pv-challenge-cell">
                         <div class="pv-challenge-top">
                           <span>${esc(t(`progress.bd_${k}`))}</span>
                           <strong class="tabular-num">${esc(fmtPct(val))}</strong>
                         </div>
                         <div class="pv-line-track xs"><div class="pv-line-fill teal" style="width:${Math.min(100, Number(val) || 0)}%"></div></div>
                       </div>`)
                     .join("")}
                 </div>
               </details>`
            : ""
        }

        <div class="pv-block">
          <h3 class="pv-block-heading">${esc(t("progress.career_title"))}</h3>
          <div class="pv-career-strip">
            ${careerCells
              .map(
                (item) => `
                <div class="pv-career-cell">
                  <span class="pv-career-label">${esc(item.label)}</span>
                  <strong class="pv-career-val tabular-num">${esc(item.val)}</strong>
                  ${item.sub ? `<span class="pv-career-sub">${esc(item.sub)}</span>` : ""}
                </div>`
              )
              .join("")}
          </div>
        </div>

        ${hasLower ? `<div class="pv-lower-grid ${gangOps.length && ledger.length ? "two-col" : ""}">
          ${renderGangDossier(gangOps)}
          ${renderBankReceipt(ledger)}
        </div>` : ""}
      </section>`;
  }

  function renderGangDossier(operations) {
    if (!operations.length) return "";
    const raided = operations.filter((op) => op.raided !== false).length;
    const counts = { raided, unraided: operations.length - raided, all: operations.length };
    const active = counts[gangFilter] ? gangFilter : "all";
    const filtered = operations.filter((op) =>
      active === "all" || (op.raided !== false) === (active === "raided"));
    const shown = gangExpanded ? filtered : filtered.slice(0, 8);
    return `
      <section class="pv-gang-dossier" aria-labelledby="pv-gang-heading">
        <header class="pv-document-head">
          <span class="pv-document-icon" aria-hidden="true">${uiIcons.crosshair}</span>
          <h3 id="pv-gang-heading" class="pv-block-heading">${esc(t("progress.gang_ops_title"))}</h3>
        </header>
        ${counts.unraided ? `<div class="pv-inline-tabs" role="group" aria-label="${esc(t("progress.gang_ops_title"))}">
          ${Object.entries(counts).map(([id, count]) => `
            <button type="button" class="pv-inline-tab ${active === id ? "active" : ""}" data-gang-filter="${id}"
              aria-pressed="${active === id}" ${count ? "" : "disabled"}>${esc(t(`progress.gang_filter_${id}`))} ${count}</button>`).join("")}
        </div>` : ""}
        <ul class="pv-gang-entries">
          ${shown.map((op) => {
            const done = op.raided !== false;
            const title = spoilerShield && !done ? t("progress.gang_hidden") : op.name;
            const facts = [
              op.hits > 0 ? t("progress.gang_hits", { count: op.hits }) : "",
              op.items_found ? t("progress.gang_items", { count: op.items_found }) : "",
            ].filter(Boolean);
            return `<li class="pv-gang-entry">
              <span class="pv-gang-marker ${done ? "done" : ""}" aria-hidden="true">${done ? uiIcons.check : uiIcons.mapPin}</span>
              <div class="pv-gang-copy">
                <strong>${esc(title)}</strong>
                ${facts.length ? `<span class="tabular-num">${esc(facts.join(" · "))}</span>` : ""}
              </div>
              <span class="pv-gang-stamp ${done ? "done" : ""}">${esc(t(done ? "progress.gang_filter_raided" : "progress.gang_unraided_tag"))}</span>
            </li>`;
          }).join("")}
        </ul>
        ${filtered.length > 8 ? `<button type="button" class="link-subtle pv-expand-link" id="btn-pv-toggle-gangs" aria-expanded="${gangExpanded}">
          ${esc(gangExpanded ? t("progress.gang_less") : t("progress.gang_more", { count: filtered.length }))}
        </button>` : ""}
      </section>`;
  }

  function renderBankReceipt(ledger) {
    if (!ledger.length) return "";
    const shown = ledgerExpanded ? ledger : ledger.slice(0, 5);
    return `
      <section class="pv-bank-receipt" aria-labelledby="pv-bank-heading">
        <header class="pv-document-head">
          <span class="pv-document-icon" aria-hidden="true">${uiIcons.receipt}</span>
          <h3 id="pv-bank-heading" class="pv-block-heading">${esc(t("progress.ledger_title"))}</h3>
          ${ledger.length > 5 ? `
            <button type="button" class="link-subtle" id="btn-pv-toggle-ledger" aria-expanded="${ledgerExpanded}">
              ${esc(ledgerExpanded ? t("progress.ledger_less") : t("progress.ledger_more", { count: ledger.length }))}
            </button>` : ""}
        </header>
        <table class="pv-receipt-table tabular-num" aria-labelledby="pv-bank-heading">
          <thead><tr>
            <th scope="col">${esc(t("progress.ledger_transaction"))}</th>
            <th scope="col">${esc(t("progress.ledger_amount"))}</th>
            <th scope="col">${esc(t("progress.ledger_remaining"))}</th>
          </tr></thead>
          <tbody>
            ${shown.map((entry) => {
              const isIncome = entry.delta >= 0;
              const label = entry.party || t(isIncome ? "progress.ledger_in" : "progress.ledger_out");
              return `<tr>
                <td>${esc(label)}</td>
                <td class="pv-ledger-delta ${isIncome ? "pos" : "neg"}">${entry.delta > 0 ? "+" : ""}${esc(fmtMoney(entry.delta))}</td>
                <td class="pv-ledger-bal">${esc(fmtMoney(entry.balance))}</td>
              </tr>`;
            }).join("")}
          </tbody>
        </table>
      </section>`;
  }

  /* ---------------- Shared Row 2 Action Bar ---------------- */

  function buildActionBarHtml({
    leftHtml,
    searchId,
    searchValue,
    searchPlaceholder,
    showFilter = false,
    filterActive = false,
    activeFilterText = "",
    clearFilterId = "",
  }) {
    if (mobileSearchOpen && searchId) {
      return `
        <div class="pv-action-bar is-searching">
          <div class="pv-search-inline-full">
            <span class="pv-search-ico">${uiIcons.search}</span>
            <input type="search" id="${esc(searchId)}" class="pv-search-field"
                   value="${esc(searchValue)}" placeholder="${esc(searchPlaceholder)}" enterkeyhint="search" />
            <button type="button" class="pv-icon-action" id="btn-pv-close-search" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
        </div>`;
    }

    return `
      <div class="pv-action-bar">
        <div class="pv-action-left">
          ${leftHtml}
          ${
            activeFilterText
              ? `<button type="button" class="pv-active-tag" id="${esc(clearFilterId || "btn-pv-clear-filter")}">
                   <span>${esc(activeFilterText)}</span>
                   <span class="pv-active-tag-x" aria-hidden="true">×</span>
                 </button>`
              : ""
          }
        </div>
        <div class="pv-action-right">
          ${
            searchId
              ? `<div class="pv-search-desktop">
                   <span class="pv-search-ico">${uiIcons.search}</span>
                   <input type="search" id="${esc(searchId)}" class="pv-search-field"
                          value="${esc(searchValue)}" placeholder="${esc(searchPlaceholder)}" enterkeyhint="search" />
                 </div>
                 <button type="button" class="pv-icon-action pv-mobile-only ${searchValue ? "has-dot" : ""}" id="btn-pv-open-search" aria-label="${esc(searchPlaceholder)}">
                   ${uiIcons.search}
                 </button>`
              : ""
          }
          ${
            showFilter
              ? `<button type="button" class="pv-filter-btn ${filterActive ? "has-active" : ""}" id="btn-pv-open-filter">
                   ${uiIcons.filter}
                   <span>${esc(t("progress.filter_btn"))}</span>
                   ${filterActive ? `<span class="pv-active-dot" aria-hidden="true"></span>` : ""}
                 </button>`
              : ""
          }
        </div>
      </div>`;
  }

  /* ---------------- Tab 2: Weapons (Mobile Compact List / Desktop 3-Col Gallery) ---------------- */

  function renderWeaponsResultsHtml(items, refItems = []) {
    if (!items.length && !refItems.length) {
      return `
        <div class="pv-empty-block">
          <p>${esc(t("progress.wep_empty"))}</p>
          ${
            weaponStatus !== "all" || weaponCat !== "all" || weaponQuery
              ? `<button type="button" class="pv-btn-outline" id="btn-pv-empty-reset">${esc(t("progress.filter_clear_empty"))}</button>`
              : ""
          }
        </div>`;
    }

    const zh = isZh();
    const ordinary = items.filter((w) => !w.variant);
    const variants = items.filter((w) => w.variant);
    const renderList = (rows) => `<div class="pv-weapons-list">${rows
      .map((w) => {
        const isRef = Boolean(w.reference_only);
        const isDiscovered = Boolean(w.discovered);
        const isMasked = !isRef && spoilerShield && !isDiscovered;
        const sp = w.specs || {};
        const catLabel = t(`progress.wep_${w.category}`);

        const metaParts = [catLabel];
        if (!isMasked) {
          if (sp.clip_size > 0) metaParts.push(t("progress.wep_clip_short", { n: sp.clip_size }));
          if (sp.range_m > 0) metaParts.push(`${sp.range_m}m`);
        }
        const statText = isRef
          ? zh
            ? "图鉴参考"
            : "Wiki Ref"
          : isDiscovered
            ? w.kills > 0
              ? t("progress.wep_kills", { n: w.kills })
              : w.held_sec > 0
                ? formatDuration(w.held_sec)
                : ""
            : t("progress.wep_unowned_tag");
        const showDiscoveredInline = isDiscovered && weaponStatus !== "owned";

        return `
          <button type="button" class="pv-wep-item ${isDiscovered ? "owned" : "unowned"} ${isRef ? "ref-only" : ""} ${isMasked ? "masked" : ""}" data-open-weapon="${esc(w.id)}">
            <div class="pv-wep-media">
              ${
                w.image_url
                  ? `<img class="pv-wep-img" src="${esc(w.image_url)}" alt="${esc(isMasked ? t("progress.wep_classified") : w.name)}" loading="lazy" decoding="async" />`
                  : `<span class="pv-media-fallback">${uiIcons.crosshair}</span>`
              }
            </div>
            <div class="pv-wep-info">
              <div class="pv-wep-row-top">
                <strong class="pv-wep-name">${esc(isMasked ? t("progress.wep_classified") : w.name)}</strong>
                ${statText ? `<span class="pv-wep-stat ${isDiscovered && w.kills > 0 ? "strong" : ""} tabular-num">${esc(statText)}</span>` : ""}
              </div>
              <div class="pv-wep-meta tabular-num">
                <span>${esc(metaParts.join(" · "))}</span>
                ${
                  showDiscoveredInline
                    ? `<span class="pv-sep" aria-hidden="true">·</span><span class="pv-owned-inline">${uiIcons.check}${esc(t("progress.wep_filter_owned"))}</span>`
                    : ""
                }
              </div>
            </div>
          </button>`;
      })
      .join("")}</div>`;
    const refOpen = Boolean(weaponCat === "variants" || weaponQuery.trim() || !items.length);
    return `${ordinary.length ? renderList(ordinary) : ""}
      ${variants.length ? `<section class="pv-weapon-variants">
        <h3 class="pv-block-heading">${esc(t("progress.wep_variants"))} <span class="pv-block-sub tabular-num">${variants.length}</span></h3>
        ${renderList(variants)}
      </section>` : ""}
      ${refItems.length ? `<details class="pv-ref-weapons-section" ${refOpen ? "open" : ""}>
        <summary class="pv-ref-weapons-head">
          <div>
            <h3 class="pv-block-heading" style="margin:0">${esc(zh ? "更多专属与变体武器" : "More Exclusive & Variant Weapons")}</h3>
            <span class="pv-ref-weapons-note">${esc(zh ? "社区图鉴收录 · 暂不支持存档核验" : "Community wiki catalog · Not save-tracked yet")}</span>
          </div>
          <span class="pv-block-sub tabular-num">${refItems.length}</span>
        </summary>
        ${renderList(refItems)}
      </details>` : ""}`;
  }

  function buildWeaponsTabHtml(sd) {
    const allWeps = weaponCatalog(sd);
    const items = filterWeapons(allWeps);
    const refItems = filterWeapons(sd.weapon_reference_variants || []);
    const filterParts = [];
    if (weaponCat !== "all") filterParts.push(t(`progress.wep_${weaponCat}`));
    if (weaponStatus !== "all") filterParts.push(t(`progress.wep_filter_${weaponStatus}`));

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-count tabular-num">${esc(discoveryCount(allWeps))}</span>`,
          searchId: "pv-weapon-search",
          searchValue: weaponQuery,
          searchPlaceholder: t("progress.wep_search"),
          showFilter: true,
          filterActive: filterParts.length > 0,
          activeFilterText: filterParts.join(" · "),
        })}
        <div id="pv-tab-results">${renderWeaponsResultsHtml(items, refItems)}</div>
      </section>`;
  }

  /* ---------------- Tab 3: Vehicles (Frameless 2-Col Mobile / 4-Col Desktop Photo Grid) ---------------- */

  function renderVehiclesResultsHtml(items) {
    if (!items.length) {
      return `
        <div class="pv-empty-block">
          <p>${esc(t("progress.veh_empty"))}</p>
          ${
            vehStatus !== "all" || vehPageFilter !== "all" || vehQuery
              ? `<button type="button" class="pv-btn-outline" id="btn-pv-empty-reset">${esc(t("progress.filter_clear_empty"))}</button>`
              : ""
          }
        </div>`;
    }

    const showMixedIndicator = vehStatus !== "discovered";
    return `<div class="pv-veh-grid">${items
      .map((v, idx) => {
        const isMasked = spoilerShield && !v.discovered;
        const sp = v.specs || {};
        const subParts = [];
        if (!isMasked && sp.year > 0) subParts.push(String(sp.year));
        subParts.push(vehPageLabel(v.page));
        return `
          <button type="button" class="pv-veh-tile ${v.discovered ? "discovered" : "undiscovered"} ${isMasked ? "masked" : ""}" data-open-veh="${idx}">
            <div class="pv-veh-photo">
              ${
                v.image_url
                  ? `<img src="${esc(v.image_url)}" alt="${esc(isMasked ? t("progress.veh_classified") : v.name)}" loading="lazy" decoding="async" />`
                  : `<span class="pv-media-fallback">${uiIcons.car}</span>`
              }
            </div>
            <div class="pv-veh-caption">
              <div class="pv-veh-name">${esc(isMasked ? t("progress.veh_classified") : v.name)}</div>
              <div class="pv-veh-sub tabular-num">
                <span>${esc(subParts.join(" · "))}</span>
                ${
                  showMixedIndicator && v.discovered
                    ? `<span class="pv-sep" aria-hidden="true">·</span><span class="pv-owned-inline">${uiIcons.check}${esc(t("progress.veh_status_discovered"))}</span>`
                    : ""
                }
              </div>
            </div>
          </button>`;
      })
      .join("")}</div>`;
  }

  function buildVehiclesTabHtml(sd) {
    const allItems = sd.vehicles?.items || [];
    const shown = filterVehicles(allItems);
    const filterParts = [];
    if (vehPageFilter !== "all") filterParts.push(vehPageLabel(vehPageFilter));
    if (vehStatus !== "all") filterParts.push(t(`progress.veh_filter_${vehStatus}`));

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-count tabular-num">${esc(discoveryCount(allItems))}</span>`,
          searchId: "pv-veh-search",
          searchValue: vehQuery,
          searchPlaceholder: t("progress.veh_search"),
          showFilter: true,
          filterActive: filterParts.length > 0,
          activeFilterText: filterParts.join(" · "),
        })}
        <div id="pv-tab-results">${renderVehiclesResultsHtml(shown)}</div>
      </section>`;
  }

  /* ---------------- Tab 4: Wildlife & Collectibles (Grouped Hairline Directory) ---------------- */

  function renderAnimalsResultsHtml(items) {
    if (!items.length) {
      return `
        <div class="pv-empty-block">
          <p>${esc(t("progress.wildlife_empty"))}</p>
          ${
            animalStatus !== "all" || animalCat !== "all" || animalQuery
              ? `<button type="button" class="pv-btn-outline" id="btn-pv-empty-reset">${esc(t("progress.filter_clear_empty"))}</button>`
              : ""
          }
        </div>`;
    }

    // Group by category for scannable editorial directory
    const groups = new Map();
    for (const a of items) {
      const key = a.category || "other";
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(a);
    }

    return `<div class="pv-animal-groups">${[...groups.entries()]
      .map(
        ([cat, rows]) => `
        <div class="pv-animal-group">
          <div class="pv-group-head">
            <span>${esc(t(`progress.wildlife_cat_${cat}`))}</span>
            <span class="tabular-num">${rows.length}</span>
          </div>
          <div class="pv-hairline-list">
            ${rows
              .map((a) => {
                const isMasked = spoilerShield && !a.discovered;
                const thumbHtml = a.image_url && !isMasked
                  ? `<span class="pv-animal-thumb"><img src="${esc(a.image_url)}" alt="${esc(a.name)}" loading="lazy" /></span>`
                  : `<span class="pv-animal-thumb placeholder" aria-hidden="true"></span>`;
                return `
                  <button type="button" class="pv-animal-row ${a.discovered ? "discovered" : "undiscovered"} ${isMasked ? "masked" : ""}" data-open-animal="${esc(a.id || a.name)}">
                    <span class="pv-row-check ${a.discovered ? "done" : ""}" aria-hidden="true">${a.discovered ? uiIcons.check : ""}</span>
                    ${thumbHtml}
                    <span class="pv-animal-title">${esc(isMasked ? t("progress.wildlife_classified") : a.name)}</span>
                    ${a.rare && !isMasked ? `<span class="pv-rare-text">${esc(t("progress.wildlife_rare_tag"))}</span>` : ""}
                  </button>`;
              })
              .join("")}
          </div>
        </div>`
      )
      .join("")}</div>`;
  }

  function openAnimalDossier(animal, forceReveal = false, nav = null) {
    const root = document.getElementById("drawer-root");
    if (!root || !animal) return;
    closeMoreMenu();
    const catLabel = t(`progress.wildlife_cat_${animal.category || "other"}`);
    if (spoilerShield && !animal.discovered && !forceReveal) {
      renderSpoilerLockedDrawer(catLabel, () => openAnimalDossier(animal, true, nav));
      return;
    }
    const zh = isZh();
    const wikiEnt = lookupWiki("animals", animal.name);
    const statusLabel = animal.discovered ? t("progress.veh_status_discovered") : t("progress.veh_status_undiscovered");
    const heroHtml = animal.image_url
      ? `<div class="dossier-art-stage animal">
           <img src="${esc(animal.image_url)}" alt="${esc(animal.name)}" decoding="async" />
           ${animal.image_kind === "representative" ? `<span class="pv-img-rep-badge">${esc(zh ? "物种示意" : "Species illustration")}</span>` : ""}
         </div>`
      : "";
    const wikiHtml = wikiEnt
      ? renderWikiBlockHtml(wikiEnt)
      : `<div class="dossier-block"><p class="pv-wiki-summary">${esc(
          zh ? "该物种已收录在游戏图鉴中，社区 Wiki 暂无更多栖息地介绍。" : "Listed in the in-game wildlife compendium. No community wiki entry yet."
        )}</p></div>`;

    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop theme-gta6" id="pv-dossier-backdrop">
        <aside class="drawer-panel progress-dossier-panel" role="dialog" aria-modal="true" aria-label="${esc(animal.name)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <span class="dossier-eyebrow">${esc(catLabel)}</span>
              <h2 class="drawer-title">${esc(animal.name)}</h2>
            </div>
            ${renderDossierHeadActions(nav)}
          </div>
          <div class="drawer-body dossier-body">
            ${heroHtml}
            <div class="dossier-meta-line">
              <span class="pv-state-text ${animal.discovered ? "done" : "locked"}">${esc(statusLabel)}</span>
              ${
                animal.rare
                  ? `<span class="pv-sep" aria-hidden="true">·</span>
                     <span class="pv-rare-text">${esc(t("progress.wildlife_rare_tag"))}</span>`
                  : ""
              }
            </div>
            ${wikiHtml}
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
    bindDossierNav(root, nav);
    bindWikiToggle(root, wikiEnt);
  }

  const COLLECTIBLE_GUIDES = {
    "cocaine flamingos": {
      zh: {
        how: "分布在草坪和庭院中的粉色火烈鸟摆件。区分真假关键：真品是黑白喙（黄黑喙是普通装饰不可打碎），开枪或近战打碎后会掉落可卡因，可卖给黑市换钱。",
        reward: "打碎 50 个解锁「充气火烈鸟」作弊码；100% 完成度需收集 100 / 125 个。",
      },
      en: {
        how: "Pink lawn flamingos scattered across yards and gardens. Real ones have a black-and-white beak (yellow-and-black ones are fake). Break them open for cocaine you can sell to fences.",
        reward: "50 unlocks the Inflatable Flamingo cheat; 100 of 125 count toward 100% completion.",
      },
    },
    "collectible cards": {
      zh: {
        how: "全图共 18 个主题卡组、480 张收藏卡（如罪恶城火烈鸟 24 张等），常见于室内桌面、柜台与隐藏角落。",
        reward: "集齐任意 3 套解锁奖杯「别碰我的卡组」；100% 完成度需集齐 15 套；集齐罪恶城火烈鸟 24 张解锁「泡泡糖星光滤镜」作弊码。",
      },
      en: {
        how: "480 cards across 18 themed sets (e.g. Vice City Flamingos 24) tucked on desks, counters, and hidden interiors across Leonida.",
        reward: "3 complete sets earn the Don't Touch My Deck trophy; 15 sets count toward 100%; Vice City Flamingos (24) unlocks the Bubblegum filter cheat.",
      },
    },
    "luxury watches": {
      zh: {
        how: "藏在高安保区域、豪宅、保险箱以及地图金色图标的帮派据点中（含 Ark Royal、Crowex、Novak Laurent 等品牌）。",
        reward: "解锁对应穿戴饰品；收集 10 块解锁「快进游戏时间」作弊码，收集 20 块解锁「暂停游戏时间」作弊码。",
      },
      en: {
        how: "Hidden inside high-security areas, upscale villas, safes, and gold-icon gang operations (Ark Royal, Crowex, Novak Laurent, etc.).",
        reward: "Unlocks wearable watch accessories; 10 unlocks Move Time Forward cheat, 20 unlocks Pause Time of Day cheat.",
      },
    },
    "basketball hoops": {
      zh: {
        how: "分布在雷奥奈达各社区球场、公园与后院，靠近投篮命中一球即可计入图鉴。",
        reward: "关联多项「运动」挑战：一天投中 3 处（篮球新秀）、五县各投中 1 处（五县巡回投篮）、全图 100 处全部投中（百筐灌篮王）。",
      },
      en: {
        how: "Community courts, parks, and backyard hoops across Leonida—sink a shot at each hoop to register it.",
        reward: "Progresses Sports challenges: 3 in a day (Basketball Rookie), every county (Basketball Tour), and all 100 hoops (Basketball Pro).",
      },
    },
    "Ahol street art": {
      zh: {
        how: "涂鸦艺术家 Ahol 的标志性街头涂鸦作品，分布在城市外墙、小巷与垃圾箱旁，用手机靠近扫描或互动即可收集。",
        reward: "计入全图街头艺术收集（共 112 处），适合配合 AI 爽窥与探索挑战顺路扫图。",
      },
      en: {
        how: "Street art tags by Ahol planted on urban walls, alleys, and dumpsters. Scan or interact with your phone nearby.",
        reward: "Tracks all 112 Geographies of Trash street art pieces across Leonida.",
      },
    },
    "gold doubloons": {
      zh: {
        how: "散落在海岸线、海滩冲刷带、海底废墟与沉船点周边，建议配合潜水装备或金属探测器搜寻。",
        reward: "共 99 枚古金币，可高价出售给黑市销赃人，并与肯顿沉船寻宝支线密切相关。",
      },
      en: {
        how: "Vintage coins along beaches, coastal drift lines, underwater ruins, and shipwrecks. Best hunted with scuba gear or the Metal Detector.",
        reward: "99 doubloons total; sell to fences for high payouts alongside Kenton's shipwreck treasure hunt.",
      },
    },
    magazines: {
      zh: {
        how: "分布在公寓、餐馆、候车室、书架与床头柜等室内场景，靠近拾取阅读即可。",
        reward: "与书籍、漫画、换书箱共同计入 34 处书刊收藏（100% 完成度需收集 30 处），同时解锁对应杂志风格。",
      },
      en: {
        how: "Found on shelves, nightstands, diners, and waiting areas inside interiors.",
        reward: "Counts toward the 34 Magazines/Books/Comics collection (30 needed for 100% completion) and unlocks magazine styles.",
      },
    },
    "magazine styles": {
      zh: {
        how: "在地图各处拾取并翻阅时尚、生活方式类杂志后自动解锁的造型与风格条目。",
        reward: "解锁可在理发店/衣柜使用的专属发型、穿搭与外观风格（共 39 种）。",
      },
      en: {
        how: "Unlocked by finding and reading fashion and lifestyle magazines across Leonida.",
        reward: "Unlocks 39 exclusive wardrobe, hair, and styling options.",
      },
    },
    "library book swaps": {
      zh: {
        how: "分布在社区路边与公园里的 7 个公共免费换书小木箱（Book Swap），靠近互动即可收集。",
        reward: "计入 34 处书刊总收藏（100% 完成度需收集其中 30 处）。",
      },
      en: {
        how: "7 public roadside Book Swap boxes scattered across neighborhoods and parks—interact to collect.",
        reward: "Counts toward the 34 Magazines, Books & Comics collection (30 required for 100% completion).",
      },
    },
    "Wyman's cars": {
      zh: {
        how: "与 Wyman 相关的 5 辆特殊不可拖吊载具（终极版/专属隐藏点位），需在地图隐蔽位置找到并解锁。",
        reward: "集齐全部 5 辆特殊载具并计入收藏图鉴。",
      },
      en: {
        how: "5 rare untowable vehicles tied to Wyman's collection hidden in secluded spots across Leonida (Ultimate Edition).",
        reward: "Collects all 5 unique Wyman vehicles in your compendium.",
      },
    },
  };

  function renderCollectiblesHtml(sd) {
    const colCats = sd.collectibles?.categories || [];
    if (!colCats.length) {
      return `<div class="pv-empty-block"><p>${esc(t("progress.wildlife_empty"))}</p></div>`;
    }
    const zh = isZh();
    const topLinksHtml = `
      <div class="pv-ext-links" style="margin:2px 0 12px">
        <a class="pv-ext-link" href="https://mapgenie.io/grand-theft-auto-6/maps/leonida" target="_blank" rel="noopener noreferrer">${zh ? "MapGenie 互动地图 ↗" : "MapGenie Map ↗"}</a>
        <a class="pv-ext-link" href="https://www.powerpyx.com/gta-6-grand-theft-auto-vi-wiki-strategy-guide/" target="_blank" rel="noopener noreferrer">${zh ? "PowerPyx 攻略库 ↗" : "PowerPyx Guides ↗"}</a>
      </div>`;
    return `
      ${topLinksHtml}
      <div class="pv-col-list">
        ${colCats
          .map((c) => {
            const guide = COLLECTIBLE_GUIDES[c.category]?.[zh ? "zh" : "en"] || null;
            const canExpand = Boolean(c.items?.length || guide);
            const pct = c.total > 0 ? Math.min(100, (c.found / c.total) * 100) : 0;
            const label = colCatLabel(c.category);
            const isIconImg = Boolean(c.image_url && /\.(webp|svg)$/i.test(c.image_url));
            const thumbHtml = c.image_url
              ? `<span class="pv-col-thumb ${isIconImg ? "is-icon" : ""}"><img src="${esc(c.image_url)}" alt="${esc(label)}" loading="lazy" /></span>`
              : "";
            const header = `
                <div class="pv-col-top">
                  ${thumbHtml}
                  <span class="pv-col-name">${esc(label)}</span>
                  <span class="pv-col-num tabular-num">${c.total > 0
                    ? `<strong>${c.found}</strong> / ${c.total}`
                    : esc(t("progress.col_found_count", { count: c.found }))}</span>
                  ${canExpand ? `<span class="pv-col-caret" aria-hidden="true">${uiIcons.next}</span>` : ""}
                </div>
                ${c.total > 0 ? `<div class="pv-line-track" role="progressbar" aria-label="${esc(label)}" aria-valuenow="${c.found}" aria-valuemax="${c.total}">
                  <div class="pv-line-fill ${pct >= 100 ? "done" : "amber"}" style="width:${pct}%"></div>
                </div>` : ""}`;
            if (!canExpand) return `<div class="pv-col-row"><div class="pv-col-summary">${header}</div></div>`;
            const guideImgHtml = c.image_url && !isIconImg
              ? `<div class="pv-col-guide-cover"><img src="${esc(c.image_url)}" alt="${esc(label)}" loading="lazy" /></div>`
              : "";
            const specificLink =
              c.category === "cocaine flamingos"
                ? `<div class="pv-ext-links"><a class="pv-ext-link" href="https://www.ign.com/wikis/gta-6/Cocaine_Flamingos" target="_blank" rel="noopener noreferrer">${zh ? "IGN 火烈鸟专页攻略 ↗" : "IGN Flamingos Guide ↗"}</a></div>`
                : "";
            const guideHtml = guide
              ? `<div class="pv-col-guide">
                   ${guideImgHtml}
                   <div class="pv-col-guide-copy">
                     <p><strong>${zh ? "搜寻攻略" : "How to find"}：</strong>${esc(guide.how)}</p>
                     <p class="pv-col-guide-reward"><strong>${zh ? "奖励与进度" : "Rewards"}：</strong>${esc(guide.reward)}</p>
                     ${specificLink}
                   </div>
                 </div>`
              : "";
            const itemsHtml = c.items?.length
              ? `<ul class="pv-col-items">${c.items.map((item) => `
                <li class="pv-col-item">
                  <span>${esc(spoilerShield && !item.found ? t("progress.col_hidden") : collectibleName(item, c.category))}</span>
                  <span class="pv-state-text ${item.found ? "done" : "locked"}">${esc(t(item.found ? "progress.col_found" : "progress.col_not_found"))}</span>
                </li>`).join("")}</ul>`
              : "";
            return `<details class="pv-col-row">
              <summary class="pv-col-summary">${header}</summary>
              ${guideHtml}
              ${itemsHtml}
            </details>`;
          })
          .join("")}
      </div>`;
  }

  function buildWildlifeTabHtml(sd) {
    const allAnimals = sd.animals?.items || [];
    const colCats = sd.collectibles?.categories || [];
    const hasCols = colCats.length > 0;
    const isAnimals = wildlifeSub !== "collectibles" || !hasCols;

    if (!isAnimals) {
      return `
        <section class="pv-section">
          <div id="pv-tab-results">${renderCollectiblesHtml(sd)}</div>
        </section>`;
    }

    const shownAnimals = filterAnimals(allAnimals);
    const filterParts = [];
    if (animalCat !== "all") filterParts.push(t(`progress.wildlife_cat_${animalCat}`));
    if (animalStatus !== "all") filterParts.push(t(`progress.veh_filter_${animalStatus}`));

    const leftHtml = `<span class="pv-bar-count tabular-num">${esc(discoveryCount(allAnimals))}</span>`;

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml,
          searchId: "pv-animal-search",
          searchValue: animalQuery,
          searchPlaceholder: t("progress.wildlife_search"),
          showFilter: true,
          filterActive: filterParts.length > 0,
          activeFilterText: filterParts.join(" · "),
        })}
        <div id="pv-tab-results">${renderAnimalsResultsHtml(shownAnimals)}</div>
      </section>`;
  }

  /* ---------------- Tab 5: Completed Missions ---------------- */

  function renderMissionsResultsHtml(items) {
    if (!items.length) {
      return `<div class="pv-empty-block"><p>${esc(t("progress.missions_empty"))}</p></div>`;
    }
    return `<div class="pv-missions-list">${items
      .map((m) => {
        const medal = Math.min(3, Math.max(0, Number(m.medal || 0)));
        return `
          <div class="pv-mission-row">
            <span class="pv-mission-title">${esc(m.title)}</span>
            <div class="pv-mission-right tabular-num">
              ${m.best_time_sec > 0 ? `<span class="pv-mission-time">${esc(formatDuration(m.best_time_sec))}</span>` : ""}
              <span class="pv-medal-text medal-${medal}">${esc(t(`progress.medal_${medal}`))}</span>
            </div>
          </div>`;
      })
      .join("")}</div>`;
  }

  function buildMissionsTabHtml(sd) {
    const allMissions = sd.missions?.items || [];
    const q = missionQuery.trim().toLowerCase();
    const filtered = q ? allMissions.filter((m) => m.title.toLowerCase().includes(q)) : allMissions;
    const zh = isZh();

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-count tabular-num" id="pv-result-count">${filtered.length}</span><a class="pv-ext-link compact" href="https://www.ign.com/wikis/gta-6/Walkthrough" target="_blank" rel="noopener noreferrer">${zh ? "IGN 任务攻略 ↗" : "IGN Walkthrough ↗"}</a>`,
          searchId: "pv-mission-search",
          searchValue: missionQuery,
          searchPlaceholder: t("progress.missions_search"),
          showFilter: false,
        })}
        <div id="pv-tab-results">${renderMissionsResultsHtml(filtered)}</div>
      </section>`;
  }

  /* ---------------- Unified Compendium Tab (Weapons / Vehicles / Animals / Collectibles / People) ---------------- */

  const PEOPLE_BIO = {
    jason: { full: "Jason Duval", role: "双主角 · 前军人", bio: "成长于骗子与帮派之间，退伍后在雷奥奈达礁岛群为毒枭布莱恩·赫德做事，与露西娅共同卷入席卷全州的犯罪漩涡。" },
    lucia: { full: "Lucia Caminos", role: "双主角 · 前囚犯", bio: "自小被父亲教导如何反击，曾因保护家人入狱，出狱后与杰森携手在罪恶城与雷奥奈达谋求翻身。" },
    brian: { full: "Brian Heder", role: "礁岛老牌走私大佬", bio: "雷奥奈达礁岛群的老派毒品走私头目，表面随和像海滩老饕，实则精明狠辣，也是杰森的雇主与房东。" },
    cal: { full: "Cal Hampton", role: "杰森挚友 · 阴谋论者", bio: "杰森的铁杆好友，热衷监听海岸警卫队无线电与各种阴谋论，虽然神经过敏但对杰森极其忠诚。" },
    "dre'quan": { full: "Dre'Quan Priest", role: "唱片厂牌合伙人", bio: "Only Raw Records 的年轻音乐操盘手，与罪恶城传奇人物 Boobie Ike 合作，一心追逐名利与街头地位。" },
    wyman: { full: "Wyman", role: "波特盖尔霍恩修车与中间人", bio: "经营 Wyman's World 汽车拆解场的怪咖机械师，会委托主角寻找稀有经典车与改装零件。" },
    kenton: { full: "Kenton Rees", role: "沉船寻宝人", bio: "在 Key Lento 经营 Island Dreams 海滩小店的寻宝猎人，委托玩家潜海打捞沉船宝藏。" },
    "bret vogel": { full: "Bret Vogel", role: "杰森昔日战友 · 狩猎向导", bio: "杰森的军队老战友，经营 Killtelligence 狩猎俱乐部，委托玩家追踪雷奥奈达的独特野生动物。" },
    billy: { full: "Billy", role: "越野摩托帮头领", bio: "活跃在 Thrillbilly Mud Club 一带的越野摩托帮首领，拥有独立的陌生人任务线。" },
    brittney: { full: "Brittney", role: "越野摩托帮成员", bio: "比利旗下越野摩托帮的骑手成员。" },
    donnie: { full: "Donnie", role: "水上飞机飞行员", bio: "与布莱恩·赫德走私网络关联的水上飞机驾驶员，同时也收购黑市货物。" },
    dunk: { full: "Dunk", role: "波特盖尔霍恩黑市销赃人", bio: "波特盖尔霍恩的毒贩与黑市销赃联系人，会为主角标记抢劫目标。" },
    joey: { full: "Joey", role: "Coastal Auto Care 技师", bio: "负责修理杰森那辆 70 款肌肉车的海滨修车厂技师。" },
    kat: { full: "Kat", role: "杰森与露西娅的朋友", bio: "经常与 Mattia 一同出现的熟人。" },
    mattia: { full: "Mattia", role: "杰森与露西娅的朋友", bio: "经常与 Kat 一同出现的熟人。" },
    mandy: { full: "Mandy", role: "Key Lento 租客", bio: "居住在 Key Lento、租住布莱恩·赫德房产的当地居民。" },
    dobbs: { full: "Dobbs", role: "单身派对游客", bio: "参加肯顿深海潜水行程的三位单身派对游客之一。" },
    "parole officer": { full: "Parole Officer", role: "假释官", bio: "负责监管露西娅出狱后假释条件的官方监管人员。" },
    "metal detector": { full: "Metal Detector · 金属探测器", role: "探索装备", bio: "用于探测海滩、荒野与沉船周边隐藏金属宝藏与收集品的便携装备。" },
  };

  function getPersonMeta(name, isGear = false) {
    const key = String(name || "").trim().toLowerCase();
    const zh = isZh();
    const wikiEnt = isGear ? null : lookupWiki("characters", name);
    const fallback = PEOPLE_BIO[key];
    const role = wikiEnt
      ? (zh && wikiEnt.role_zh ? wikiEnt.role_zh : wikiEnt.role || fallback?.role || "")
      : fallback?.role || (isGear ? t("progress.equipment_label") : "雷奥奈达已结识人物");
    return {
      key,
      name,
      full: wikiEnt?.name || fallback?.full || name,
      role: role || (isGear ? t("progress.equipment_label") : (zh ? "已结识人物" : "Person Met")),
      bio: fallback?.bio || "",
      wikiEnt,
      isGear,
    };
  }

  function resolvePersonAvatar(meta, sd) {
    if (!meta || meta.isGear) return "";
    const chars = sd?.characters || {};
    if (meta.key === "jason" && chars.jason?.avatar_url) return chars.jason.avatar_url;
    if (meta.key === "lucia" && chars.lucia?.avatar_url) return chars.lucia.avatar_url;
    const map = sd?.character_avatars || {};
    const fold = (s) =>
      String(s || "")
        .normalize("NFKD")
        .replace(/[\u0300-\u036f]/g, "")
        .trim()
        .toLowerCase();
    const slugify = (s) => fold(s).replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    const compact = (s) => fold(s).replace(/['’]/g, "").replace(/[^a-z0-9]+/g, "-").replace(/^-|-$/g, "");
    const candidates = [
      meta.wikiEnt?.slug,
      slugify(meta.full),
      compact(meta.full),
      slugify(meta.name),
      compact(meta.name),
      fold(meta.key),
    ].filter(Boolean);
    for (const c of candidates) {
      if (map[c]) return map[c];
    }
    return "";
  }

  function openPersonDossier(meta, sd, nav = null) {
    const root = document.getElementById("drawer-root");
    if (!root) return;
    closeMoreMenu();
    const zh = isZh();
    const avatarUrl = resolvePersonAvatar(meta, sd);
    const heroHtml = avatarUrl
      ? `<div class="dossier-art-stage person">
           <img src="${esc(avatarUrl)}" alt="${esc(meta.full)}" decoding="async" />
         </div>`
      : "";
    const wikiHtml = meta.wikiEnt
      ? renderWikiBlockHtml(meta.wikiEnt)
      : `<div class="dossier-block"><p class="pv-wiki-summary">${esc(meta.bio || (zh ? "已在你的当前存档图鉴中记录，社区 Wiki 暂未收录更多详细介绍。" : "Recorded in your save compendium. No community wiki entry yet."))}</p></div>`;
    const VERIFIED_GTABASE_CHARS = new Set([
      "brian-heder",
      "cal-hampton",
      "boobie-ike",
      "raul-bautista",
      "bae-luxe",
      "roxy",
      "wyman",
    ]);
    const gtabaseSlug =
      meta.wikiEnt?.slug && !meta.isGear && VERIFIED_GTABASE_CHARS.has(meta.wikiEnt.slug) ? meta.wikiEnt.slug : "";
    const extHtml = gtabaseSlug
      ? `<div class="pv-ext-links" style="margin-top:12px">
           <a class="pv-ext-link" href="https://www.gtabase.com/characters/gta-6/${encodeURIComponent(gtabaseSlug)}" target="_blank" rel="noopener noreferrer">${zh ? "在 GTABase 查看完整档案 ↗" : "Full Profile on GTABase ↗"}</a>
         </div>`
      : "";

    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop theme-gta6" id="pv-dossier-backdrop">
        <aside class="drawer-panel progress-dossier-panel" role="dialog" aria-modal="true" aria-label="${esc(meta.full)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <span class="dossier-eyebrow">${esc(meta.role)}</span>
              <h2 class="drawer-title">${esc(meta.full)}</h2>
            </div>
            ${renderDossierHeadActions(nav)}
          </div>
          <div class="drawer-body dossier-body">
            ${heroHtml}
            <div class="dossier-meta-line">
              <span class="pv-state-text done">${esc(meta.isGear ? (zh ? "已持有装备" : "Owned Gear") : (zh ? "已结识" : "Met"))}</span>
              ${
                meta.name !== meta.full
                  ? `<span class="pv-sep" aria-hidden="true">·</span>
                     <span class="dossier-owners">${esc(meta.name)}</span>`
                  : ""
              }
            </div>
            ${wikiHtml}
            ${extHtml}
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
    bindDossierNav(root, nav);
    bindWikiToggle(root, meta.wikiEnt);
  }

  function renderPeopleHtml(sd) {
    const people = sd.compendium_summary?.people || {};
    const equip = sd.compendium_summary?.equipment || {};
    const pNames = people.names || [];
    const eNames = equip.names || [];
    const allCards = [
      ...pNames.map((n) => getPersonMeta(n, false)),
      ...eNames.map((n) => getPersonMeta(n, true)),
    ];
    // Put characters with rich wiki/bios first so the grid looks informative immediately
    allCards.sort((a, b) => {
      const ha = a.wikiEnt || PEOPLE_BIO[a.key] ? 0 : 1;
      const hb = b.wikiEnt || PEOPLE_BIO[b.key] ? 0 : 1;
      if (ha !== hb) return ha - hb;
      return a.name.localeCompare(b.name);
    });
    return `
      <div class="pv-block">
        <div class="pv-block-head-row">
          <h3 class="pv-block-heading">${esc(t("progress.people_title"))}</h3>
          <span class="pv-block-sub tabular-num">${esc(t("progress.people_count", { count: people.discovered || pNames.length }))}</span>
        </div>
        <div class="pv-people-grid">
          ${allCards
            .map((m) => {
              const av = resolvePersonAvatar(m, sd);
              return `
                <button type="button" class="pv-person-card ${m.isGear ? "gear" : ""}" data-open-person="${esc(m.name)}" data-person-gear="${m.isGear ? "1" : "0"}">
                  <span class="pv-person-avatar">
                    ${av ? `<img src="${esc(av)}" alt="${esc(m.name)}" loading="lazy" />` : esc(m.name.slice(0, 2).toUpperCase())}
                  </span>
                  <span class="pv-person-copy">
                    <span class="pv-person-name">${esc(m.full)}</span>
                    <span class="pv-person-role">${esc(m.role)}</span>
                  </span>
                </button>`;
            })
            .join("")}
        </div>
      </div>`;
  }

  function buildCompendiumTabHtml(sd) {
    const allWeps = weaponCatalog(sd);
    const wepDisc = allWeps.filter((w) => w.discovered !== false).length;
    const allVehs = sd.vehicles?.items || [];
    const vehDisc = allVehs.filter((v) => v.discovered).length;
    const vehTot = sd.vehicles?.compendium_total || allVehs.length;
    const allAnimals = sd.animals?.items || [];
    const aniDisc = allAnimals.filter((a) => a.discovered).length;
    const aniTot = sd.animals?.catalog_total || allAnimals.length;
    const colFound = sd.collectibles?.found_count || 0;
    const peopleCnt = sd.compendium_summary?.people?.discovered || (sd.compendium_summary?.people?.names || []).length;
    const peopleLabel = isZh() ? "人物" : "People";

    const subPills = [
      { id: "weapons", label: t("progress.tab_weapons"), meta: `${wepDisc}/${allWeps.length}` },
      { id: "vehicles", label: t("progress.tab_vehicles"), meta: `${vehDisc}/${vehTot}` },
      { id: "animals", label: t("progress.tab_animals"), meta: `${aniDisc}/${aniTot}` },
      { id: "collectibles", label: t("progress.tab_collectibles"), meta: `${colFound}` },
      ...(peopleCnt > 0 ? [{ id: "people", label: peopleLabel, meta: `${peopleCnt}` }] : []),
    ];

    const switcherHtml = `
      <div class="pv-sub-ribbon" role="tablist">
        ${subPills
          .map(
            (p) => `
            <button type="button" role="tab" aria-selected="${compendiumSub === p.id}" class="pv-inline-tab ${compendiumSub === p.id ? "active" : ""}" data-comp-sub="${p.id}">
              ${esc(p.label)} <span class="tabular-num">${esc(p.meta)}</span>
            </button>`
          )
          .join("")}
      </div>`;

    let bodyHtml = "";
    if (compendiumSub === "weapons") {
      bodyHtml = buildWeaponsTabHtml(sd);
    } else if (compendiumSub === "vehicles") {
      currentVehSnapshot = filterVehicles(sd.vehicles?.items || []);
      bodyHtml = buildVehiclesTabHtml(sd);
    } else if (compendiumSub === "animals") {
      wildlifeSub = "animals";
      bodyHtml = buildWildlifeTabHtml(sd);
    } else if (compendiumSub === "collectibles") {
      wildlifeSub = "collectibles";
      bodyHtml = buildWildlifeTabHtml(sd);
    } else {
      bodyHtml = `<section class="pv-section">${renderPeopleHtml(sd)}</section>`;
    }

    return `${switcherHtml}${bodyHtml}`;
  }

  /* ---------------- Unified Tasks Tab (Missions / Trophy Goals) ---------------- */

  function buildTasksTabHtml(sd) {
    if (!sd) return buildGoalsTabHtml(true);
    const misCount = (sd.missions?.items || []).length;
    const goalCount = (progressData?.trackers || []).length;
    if (tasksSub !== "missions" && tasksSub !== "goals") tasksSub = "missions";
    const subPills = [
      { id: "missions", label: t("progress.tab_missions"), meta: `${misCount}` },
      { id: "goals", label: t("progress.tab_goals"), meta: `${goalCount}` },
    ];
    const switcherHtml = `
      <div class="pv-sub-ribbon" role="tablist">
        ${subPills
          .map(
            (p) => `
            <button type="button" role="tab" aria-selected="${tasksSub === p.id}" class="pv-inline-tab ${tasksSub === p.id ? "active" : ""}" data-tasks-sub="${p.id}">
              ${esc(p.label)} <span class="tabular-num">${esc(p.meta)}</span>
            </button>`
          )
          .join("")}
      </div>`;

    const bodyHtml = tasksSub === "missions" ? buildMissionsTabHtml(sd) : buildGoalsTabHtml(false);
    return `${switcherHtml}${bodyHtml}`;
  }

  /* ---------------- Tab 4: Unified Challenges & Cheats Hub ---------------- */

  const DPAD_ARROW = { UP: "↑", DOWN: "↓", LEFT: "←", RIGHT: "→" };

  function filterCheats(items) {
    const q = cheatQuery.trim().toLowerCase();
    return items.filter((c) => {
      if (cheatOnlyUnlocked && !c.unlocked) return false;
      if (cheatCat !== "all" && c.category !== cheatCat) return false;
      if (q) {
        const hay = `${c.name || ""} ${c.name_zh || ""} ${c.effect || ""} ${c.effect_zh || ""} ${c.unlock || ""} ${c.unlock_zh || ""}`.toLowerCase();
        if (!hay.includes(q)) return false;
      }
      return true;
    });
  }

  function renderChallengesListHtml(chData) {
    const zh = isZh();
    const cats = chData?.categories || [];
    const totalDone = Number(chData?.completed || 0);
    const totalAll = Number(chData?.total || 80);
    const totalTodo = Math.max(0, totalAll - totalDone);

    const filterBar = `
      <div class="pv-ch-grand-banner">
        <strong class="tabular-num">${totalDone} / ${totalAll} (${esc(fmtPct(chData?.pct || 0))})</strong>
        <span>${esc(t("progress.challenges_grand_reward"))}</span>
      </div>
      <div class="pv-cheat-cat-bar" role="group">
        <button type="button" class="pv-inline-tab ${challengeStatusFilter === "all" ? "active" : ""}" data-ch-filter="all">${esc(t("progress.ch_filter_all"))} <span class="tabular-num">${totalAll}</span></button>
        <button type="button" class="pv-inline-tab ${challengeStatusFilter === "todo" ? "active" : ""}" data-ch-filter="todo">${esc(t("progress.ch_filter_todo"))} <span class="tabular-num">${totalTodo}</span></button>
        <button type="button" class="pv-inline-tab ${challengeStatusFilter === "done" ? "active" : ""}" data-ch-filter="done">${esc(t("progress.ch_filter_done"))} <span class="tabular-num">${totalDone}</span></button>
      </div>`;

    const cardsHtml = cats
      .map((cat) => {
        const done = Number(cat.completed || 0);
        const total = Number(cat.total || 10);
        const pct = total > 0 ? Math.min(100, (done / total) * 100) : 0;
        const r5Done = done >= 5;
        const r10Done = done >= total && total > 0;
        const items = (cat.items || []).filter((it) => {
          if (challengeStatusFilter === "done") return Boolean(it.done);
          if (challengeStatusFilter === "todo") return !it.done;
          return true;
        });
        if (!items.length && challengeStatusFilter !== "all") return "";
        const openAttr = challengeStatusFilter === "done" || done > 0 ? "open" : "";
        const nextGapHtml = !r5Done && cat.reward_5
          ? `<span class="pv-ch-next-gap">${esc(zh ? `距 5/10 奖励还差 ${5 - done} 项` : `${5 - done} to 5/10 reward`)}</span>`
          : !r10Done && cat.reward_10
          ? `<span class="pv-ch-next-gap">${esc(zh ? `距 10/10 奖励还差 ${total - done} 项` : `${total - done} to 10/10 reward`)}</span>`
          : "";
        return `
          <details class="pv-ch-accordion" ${openAttr}>
            <summary class="pv-ch-acc-head">
              <div class="pv-ch-card-head">
                <h4>${esc(t(`progress.ch_${cat.id}`))}</h4>
                <div class="pv-ch-head-right">
                  ${nextGapHtml}
                  <strong class="tabular-num">${done} / ${total}</strong>
                </div>
              </div>
              <div class="pv-line-track xs"><div class="pv-line-fill amber" style="width:${pct}%"></div></div>
              ${
                cat.reward_5 || cat.reward_10
                  ? `<div class="pv-ch-rewards">
                       ${cat.reward_5 ? `<span class="pv-ch-reward-item ${r5Done ? "done" : ""}">${r5Done ? "✓" : "○"} ${esc(t("progress.challenges_reward_5"))}: <strong>${esc(cat.reward_5)}</strong></span>` : ""}
                       ${cat.reward_10 ? `<span class="pv-ch-reward-item ${r10Done ? "done" : ""}">${r10Done ? "✓" : "○"} ${esc(t("progress.challenges_reward_10"))}: <strong>${esc(cat.reward_10)}</strong></span>` : ""}
                     </div>`
                  : ""
              }
            </summary>
            <ul class="pv-ch-checklist">
              ${items
                .map((it) => {
                  const title = zh && it.title_zh ? it.title_zh : (it.title || `#${it.slot}`);
                  const enSub = zh && it.title_zh && it.title && it.title !== it.title_zh ? it.title : "";
                  const detail = zh && it.detail_zh ? it.detail_zh : (it.detail || "");
                  return `
                    <li class="pv-ch-row ${it.done ? "done" : ""}">
                      <span class="pv-ch-check" aria-hidden="true">${it.done ? uiIcons.check : it.slot}</span>
                      <div class="pv-ch-row-copy">
                        <div class="pv-ch-row-title">
                          <strong>${esc(title)}</strong>
                          ${enSub ? `<span class="pv-cheat-en">${esc(enSub)}</span>` : ""}
                        </div>
                        ${detail ? `<p class="pv-ch-row-desc">${esc(detail)}</p>` : ""}
                      </div>
                    </li>`;
                })
                .join("")}
            </ul>
          </details>`;
      })
      .join("");

    return `${filterBar}<div class="pv-ch-acc-list">${cardsHtml || `<div class="pv-empty-block"><p>${esc(t("progress.empty_filter"))}</p></div>`}</div>`;
  }

  function renderCheatsResultsHtml(items) {
    const zh = isZh();
    if (!items.length) {
      return `<div class="pv-empty-block"><p>${esc(t("progress.cheat_empty"))}</p></div>`;
    }
    return `
      <div class="pv-cheat-list">
        ${items
          .map((c) => {
            const displayName = zh && c.name_zh ? c.name_zh : c.name;
            const subName = zh && c.name_zh && c.name_zh !== c.name ? c.name : "";
            const displayEffect = zh && c.effect_zh ? c.effect_zh : c.effect;
            const displayUnlock = zh && c.unlock_zh ? c.unlock_zh : c.unlock;
            const keysHtml = (c.buttons || [])
              .map((b) => `<kbd class="pv-dpad-key" aria-label="${esc(b)}">${DPAD_ARROW[b] || esc(b)}</kbd>`)
              .join("");
            return `
              <article class="pv-cheat-card ${c.unlocked ? "unlocked" : ""}">
                <div class="pv-cheat-head">
                  <div class="pv-cheat-title-wrap">
                    <strong class="pv-cheat-name">${esc(displayName)}</strong>
                    ${subName ? `<span class="pv-cheat-en">${esc(subName)}</span>` : ""}
                    <span class="pv-cheat-cat-tag">${esc(t(`progress.cheat_cat_${c.category}`))}</span>
                  </div>
                  <span class="pv-cheat-badge ${c.unlocked ? "unlocked" : ""}">${esc(t(c.unlocked ? "progress.cheat_unlocked" : "progress.cheat_locked"))}</span>
                </div>
                <p class="pv-cheat-effect">${esc(displayEffect)}</p>
                <div class="pv-cheat-unlock">
                  <span>${esc(t("progress.cheat_unlock_label"))}:</span>
                  <span>${esc(displayUnlock)}</span>
                </div>
                <div class="pv-cheat-input-row">
                  <span class="pv-cheat-prefix">${esc(t("progress.cheat_input_prefix"))}</span>
                  <div class="pv-dpad-seq">${keysHtml}</div>
                </div>
              </article>`;
          })
          .join("")}
      </div>`;
  }

  function buildCheatsTabHtml(sd) {
    const chData = sd.challenges || {};
    const allCheats = chData.cheats || [];
    const isCheats = cheatsHubSub === "cheats";
    const shownCheats = isCheats ? filterCheats(allCheats) : [];

    const switcherHtml = `
      <div class="pv-sub-ribbon" role="tablist">
        <button type="button" role="tab" aria-selected="${!isCheats}" class="pv-inline-tab ${!isCheats ? "active" : ""}" data-cheats-hub-sub="challenges">
          ${esc(t("progress.tab_challenges"))} <span class="tabular-num">${chData.completed || 0}/${chData.total || 80}</span>
        </button>
        <button type="button" role="tab" aria-selected="${isCheats}" class="pv-inline-tab ${isCheats ? "active" : ""}" data-cheats-hub-sub="cheats">
          ${esc(t("progress.challenges_sub_cheats"))} <span class="tabular-num">${chData.cheats_unlocked || 0}/${chData.cheats_total || allCheats.length}</span>
        </button>
      </div>`;

    if (!isCheats) {
      return `${switcherHtml}<section class="pv-section">${renderChallengesListHtml(chData)}</section>`;
    }

    return `
      ${switcherHtml}
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-title">${esc(t("progress.challenges_sub_cheats"))}</span><span class="pv-bar-count tabular-num" id="pv-result-count">${chData.cheats_unlocked || 0} / ${chData.cheats_total || allCheats.length}</span>`,
          searchId: "pv-cheat-search",
          searchValue: cheatQuery,
          searchPlaceholder: t("progress.cheat_search"),
          showFilter: false,
        })}
        <div class="pv-cheat-guide">
          <div class="pv-cheat-guide-head">
            <strong>${esc(t("progress.cheats_guide_title"))}</strong>
            <span class="pv-cheat-story-pill ${chData.story_cheats_enabled ? "open" : ""}">
              ${esc(t(chData.story_cheats_enabled ? "progress.cheats_story_open" : "progress.cheats_story_locked"))}
            </span>
          </div>
          <p>${esc(t("progress.cheats_how_step1"))}</p>
          <p>${esc(t("progress.cheats_how_step2"))}</p>
          <p class="pv-cheat-guide-warn">${esc(t("progress.cheats_how_warn"))}</p>
        </div>
        <div class="pv-cheat-cat-bar" role="group">
          ${["all", "player", "vehicles", "world", "filters"]
            .map((cid) => {
              const cnt = cid === "all" ? allCheats.length : allCheats.filter((x) => x.category === cid).length;
              return `<button type="button" class="pv-inline-tab ${cheatCat === cid ? "active" : ""}" data-cheat-cat="${cid}">
                ${esc(t(`progress.cheat_cat_${cid}`))} <span class="tabular-num">${cnt}</span>
              </button>`;
            })
            .join("")}
          <button type="button" class="pv-inline-tab ${cheatOnlyUnlocked ? "active" : ""}" id="btn-pv-cheat-unlocked">
            ${esc(t("progress.cheat_only_unlocked"))}
          </button>
        </div>
        <div id="pv-tab-results">${renderCheatsResultsHtml(shownCheats)}</div>
      </section>`;
  }

  /* ---------------- Tab 6: Goals Wall ---------------- */

  function renderGoalsResultsHtml(items) {
    if (!items.length) {
      return `
        <div class="pv-empty-block">
          <p>${esc(t("progress.empty_filtered"))}</p>
          ${
            statusFilter !== "all" || selectedCat !== "all" || searchQuery
              ? `<button type="button" class="pv-btn-outline" id="btn-pv-empty-reset">${esc(t("progress.filter_clear_empty"))}</button>`
              : ""
          }
        </div>`;
    }

    return `<div class="pv-goals-list">${items
      .map((tr) => {
        const isMasked = spoilerShield && tr.status === "locked";
        const pct = Math.min(100, Math.max(0, Number(tr.pct || 0)));
        const valText = tr.is_milestone
          ? t(`progress.status_${tr.status}`)
          : `${fmtVal(tr.current, tr.unit)} / ${fmtVal(tr.target, tr.unit)}`;

        return `
          <button type="button" class="pv-goal-row ${esc(tr.status)} ${isMasked ? "masked" : ""}" data-open-tracker="${tr.trophy_id}">
            <div class="pv-goal-icon-wrap">
              ${
                tr.icon_url && !isMasked
                  ? `<img class="pv-goal-icon" src="${esc(tr.icon_url)}" alt="" loading="lazy" />`
                  : `<span class="pv-media-fallback">${isMasked ? uiIcons.eyeOff : (CAT_ICON[tr.category] || CAT_ICON.progress)()}</span>`
              }
            </div>
            <div class="pv-goal-copy">
              <div class="pv-goal-top">
                <strong class="pv-goal-name">${esc(isMasked ? t("progress.classified_title") : tr.name)}</strong>
                <span class="pv-goal-val tabular-num">${esc(valText)}</span>
              </div>
              <div class="pv-goal-detail">${esc(isMasked ? t("progress.classified_detail") : tr.detail || "")}</div>
              ${
                !tr.is_milestone
                  ? `<div class="pv-line-track xs"><div class="pv-line-fill ${tr.status === "done" ? "done" : ""}" style="width:${pct}%"></div></div>`
                  : ""
              }
            </div>
          </button>`;
      })
      .join("")}</div>`;
  }

  function buildGoalsTabHtml(isStandaloneFallback = false) {
    const allTrackers = progressData.trackers || [];
    const shown = filterTrackers(allTrackers);
    const filterParts = [];
    if (selectedCat !== "all") filterParts.push(t(`progress.cat_${selectedCat}`));
    if (statusFilter !== "all") filterParts.push(t(`progress.filter_${statusFilter}`));

    const g = progressData.game || {};
    const heroFallback = isStandaloneFallback
      ? `<div class="pv-hero-stage compact">
           ${g.hero_url || g.icon_url ? `<img class="pv-hero-stage-img" src="${esc(g.hero_url || g.icon_url)}" alt="" decoding="async" />` : ""}
           <div class="pv-hero-stage-scrim" aria-hidden="true"></div>
           <div class="pv-hero-stage-content">
             <div class="pv-hero-stage-left">
               <h1 class="pv-hero-stage-title">${esc(g.name)}</h1>
               <div class="pv-hero-stage-meta"><span>${esc(formatPlaytime(g.playtime_seconds))}</span></div>
             </div>
           </div>
         </div>`
      : "";

    const trophyGuideLink =
      currentTitleId === "PPSA38500"
        ? `<a class="pv-ext-link compact" href="https://www.powerpyx.com/gta-6-grand-theft-auto-vi-trophy-guide-roadmap/" target="_blank" rel="noopener noreferrer">${esc(isZh() ? "PowerPyx 白金攻略 ↗" : "PowerPyx Guide ↗")}</a>`
        : "";

    return `
      <section class="pv-section">
        ${heroFallback}
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-count tabular-num" id="pv-result-count">${shown.length} / ${allTrackers.length}</span>${trophyGuideLink}`,
          searchId: "pv-search-input",
          searchValue: searchQuery,
          searchPlaceholder: t("progress.search_placeholder"),
          showFilter: true,
          filterActive: filterParts.length > 0,
          activeFilterText: filterParts.join(" · "),
        })}
        <div id="pv-tab-results">${renderGoalsResultsHtml(shown)}</div>
      </section>`;
  }

  /* ---------------- Targeted In-Place Updates (Preserves Focus & Scroll) ---------------- */

  let currentVehSnapshot = [];

  function bindListInteractions(sd) {
    const scope = activeFilterScope();
    const mount = containerEl?.querySelector("#pv-tab-results");
    if (!mount) return;

    mount.querySelector("#btn-pv-empty-reset")?.addEventListener("click", () => {
      if (scope === "weapons") {
        weaponCat = "all";
        weaponStatus = "all";
        weaponQuery = "";
      } else if (scope === "vehicles") {
        vehPageFilter = "all";
        vehStatus = "all";
        vehQuery = "";
      } else if (scope === "wildlife") {
        animalCat = "all";
        animalStatus = "all";
        animalQuery = "";
      } else if (scope === "goals") {
        selectedCat = "all";
        statusFilter = "all";
        searchQuery = "";
        onRouteChange?.(getRouteFragment());
      }
      renderTabSection();
    });

    if (scope === "weapons" && sd) {
      const visibleWeps = [...filterWeapons(weaponCatalog(sd)), ...filterWeapons(sd.weapon_reference_variants || [])];
      const byId = new Map(visibleWeps.map((w, i) => [w.id, { w, i }]));
      const openAt = (w, i) => openWeaponDossier(w, Boolean(w.reference_only), makeDossierNav(visibleWeps, i, openAt));
      mount.querySelectorAll("[data-open-weapon]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const hit = byId.get(btn.dataset.openWeapon);
          if (hit) openAt(hit.w, hit.i);
        });
      });
    } else if (scope === "vehicles") {
      const openAt = (v, i) => openVehicleDossier(v, false, makeDossierNav(currentVehSnapshot, i, openAt));
      mount.querySelectorAll("[data-open-veh]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const idx = Number(btn.dataset.openVeh);
          const v = currentVehSnapshot[idx];
          if (v) openAt(v, idx);
        });
      });
    } else if (scope === "wildlife" && sd) {
      const visibleAnis = filterAnimals(sd.animals?.items || []);
      const byKey = new Map(visibleAnis.map((a, i) => [String(a.id || a.name), { a, i }]));
      const openAt = (a, i) => openAnimalDossier(a, false, makeDossierNav(visibleAnis, i, openAt));
      mount.querySelectorAll("[data-open-animal]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const hit = byKey.get(btn.dataset.openAnimal);
          if (hit) openAt(hit.a, hit.i);
        });
      });
    } else if (scope === "goals") {
      const byTid = new Map((progressData?.trackers || []).map((x) => [x.trophy_id, x]));
      mount.querySelectorAll("[data-open-tracker]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const tr = byTid.get(Number(btn.dataset.openTracker));
          if (tr) openTrackerDossier(tr);
        });
      });
    }
  }

  function updateActiveListInPlace() {
    const scope = activeFilterScope();
    const { save } = getActiveSave();
    const sd = save?.save_detail || null;
    const mount = containerEl?.querySelector("#pv-tab-results");
    const cntEl = containerEl?.querySelector("#pv-result-count");
    if (!mount) return;

    if (scope === "weapons" && sd) {
      const items = filterWeapons(weaponCatalog(sd));
      const refItems = filterWeapons(sd.weapon_reference_variants || []);
      mount.innerHTML = renderWeaponsResultsHtml(items, refItems);
    } else if (scope === "vehicles" && sd) {
      const all = sd.vehicles?.items || [];
      currentVehSnapshot = filterVehicles(all);
      mount.innerHTML = renderVehiclesResultsHtml(currentVehSnapshot);
    } else if (scope === "wildlife" && sd) {
      const all = sd.animals?.items || [];
      const items = filterAnimals(all);
      mount.innerHTML = renderAnimalsResultsHtml(items);
    } else if (scope === "missions" && sd) {
      const q = missionQuery.trim().toLowerCase();
      const all = sd.missions?.items || [];
      const items = q ? all.filter((m) => m.title.toLowerCase().includes(q)) : all;
      mount.innerHTML = renderMissionsResultsHtml(items);
      if (cntEl) cntEl.textContent = String(items.length);
    } else if (scope === "cheats" && sd) {
      const items = filterCheats(sd.challenges?.cheats || []);
      mount.innerHTML = renderCheatsResultsHtml(items);
    } else if (scope === "goals") {
      const all = progressData?.trackers || [];
      const items = filterTrackers(all);
      mount.innerHTML = renderGoalsResultsHtml(items);
      if (cntEl) cntEl.textContent = `${items.length} / ${all.length}`;
    }
    bindListInteractions(sd);
  }

  function renderTabSection() {
    const host = containerEl?.querySelector("#pv-tab-body");
    if (!host || !progressData) return;
    const { save } = getActiveSave();
    const sd = save?.save_detail || null;
    const curTab = effectiveTab();

    let html = "";
    if (sd && curTab === "overview") {
      html = buildOverviewTabHtml(sd);
    } else if (sd && curTab === "compendium") {
      html = buildCompendiumTabHtml(sd);
    } else if (sd && curTab === "tasks") {
      html = buildTasksTabHtml(sd);
    } else if (sd && curTab === "cheats") {
      html = buildCheatsTabHtml(sd);
    } else {
      html = buildGoalsTabHtml(!sd);
    }

    host.innerHTML = html;
    bindTabSectionEvents(sd);
  }

  function bindTabSectionEvents(sd) {
    const scope = activeFilterScope();
    const g = progressData?.game || {};
    // Overview interactions
    containerEl?.querySelector("#btn-kpi-trophies")?.addEventListener("click", () => {
      closeMoreMenu();
      if (g.trophy_set_id) navigateToTrophySet(g.trophy_set_id);
    });
    const jumpTab = (nextTab, nextSub = null) => {
      activeTab = nextTab;
      if (nextTab === "compendium" && nextSub) compendiumSub = nextSub;
      if (nextTab === "tasks" && nextSub) tasksSub = nextSub;
      mobileSearchOpen = false;
      onRouteChange?.(getRouteFragment());
      render();
    };
    containerEl?.querySelector("#btn-kpi-compendium")?.addEventListener("click", () => jumpTab("compendium"));
    containerEl?.querySelector("#btn-kpi-challenges")?.addEventListener("click", () => {
      cheatsHubSub = "challenges";
      jumpTab("cheats");
    });
    containerEl?.querySelector("#btn-pv-goto-goals")?.addEventListener("click", () => jumpTab("tasks", "goals"));

    containerEl?.querySelectorAll("[data-char-mode]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.charMode || "both";
        if (next === overviewCharMode) return;
        overviewCharMode = next;
        renderTabSection();
      });
    });

    containerEl?.querySelector("#btn-pv-open-share")?.addEventListener("click", () => {
      const initMode = overviewCharMode === "jason" || overviewCharMode === "lucia" ? overviewCharMode : "duo";
      openShareCardModal(sd, initMode);
    });

    containerEl?.querySelectorAll("[data-jump-weapon]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = (btn.dataset.jumpWeapon || "").toLowerCase();
        if (!key) return;
        const list = sd?.weapons || [];
        const match = list.find(
          (w) =>
            (w.name || "").toLowerCase() === key ||
            (w.id || "").toLowerCase() === key ||
            (w.name || "").toLowerCase().includes(key)
        );
        if (match) openWeaponDossier(match);
      });
    });

    containerEl?.querySelectorAll("[data-jump-vehicle]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const key = (btn.dataset.jumpVehicle || "").toLowerCase();
        if (!key) return;
        const list = sd?.vehicles?.items || [];
        const match = list.find(
          (v) =>
            (v.name || "").toLowerCase() === key ||
            (v.model || "").toLowerCase() === key ||
            (v.name || "").toLowerCase().includes(key)
        );
        if (match) openVehicleDossier(match);
      });
    });

    const byTid = new Map((progressData?.trackers || []).map((x) => [x.trophy_id, x]));
    containerEl?.querySelectorAll("[data-open-nextup]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const tr = byTid.get(Number(btn.dataset.openNextup));
        if (tr) openTrackerDossier(tr);
      });
    });

    const personBtns = [...(containerEl?.querySelectorAll("[data-open-person]") || [])];
    const personMetas = personBtns.map((b) => getPersonMeta(b.dataset.openPerson, b.dataset.personGear === "1"));
    const openPersonAt = (m, i) => openPersonDossier(m, sd, makeDossierNav(personMetas, i, openPersonAt));
    personBtns.forEach((btn, idx) => {
      btn.addEventListener("click", () => {
        if (personMetas[idx]) openPersonAt(personMetas[idx], idx);
      });
    });

    // Compendium & Tasks sub-ribbon switchers
    containerEl?.querySelectorAll("[data-comp-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.compSub || "weapons";
        if (next === compendiumSub) return;
        compendiumSub = next;
        mobileSearchOpen = false;
        document.body.classList.remove("pv-sub-hidden");
        renderTabSection();
      });
    });
    containerEl?.querySelectorAll("[data-tasks-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.tasksSub || "missions";
        if (next === tasksSub) return;
        tasksSub = next;
        mobileSearchOpen = false;
        renderTabSection();
      });
    });
    containerEl?.querySelectorAll("[data-cheats-hub-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.cheatsHubSub || "challenges";
        if (next === cheatsHubSub) return;
        cheatsHubSub = next;
        mobileSearchOpen = false;
        renderTabSection();
      });
    });
    containerEl?.querySelectorAll("[data-ch-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        challengeStatusFilter = btn.dataset.chFilter || "all";
        renderTabSection();
      });
    });

    // Cheats category & unlocked-only filters
    containerEl?.querySelectorAll("[data-cheat-cat]").forEach((btn) => {
      btn.addEventListener("click", () => {
        cheatCat = btn.dataset.cheatCat || "all";
        renderTabSection();
      });
    });
    containerEl?.querySelector("#btn-pv-cheat-unlocked")?.addEventListener("click", () => {
      cheatOnlyUnlocked = !cheatOnlyUnlocked;
      renderTabSection();
    });
    containerEl?.querySelector("#btn-pv-toggle-ledger")?.addEventListener("click", () => {
      ledgerExpanded = !ledgerExpanded;
      renderTabSection();
      containerEl?.querySelector("#btn-pv-toggle-ledger")?.focus({ preventScroll: true });
    });
    containerEl?.querySelectorAll("[data-gang-filter]").forEach((btn) => {
      btn.addEventListener("click", () => {
        gangFilter = btn.dataset.gangFilter || "raided";
        gangExpanded = false;
        renderTabSection();
        containerEl?.querySelector(`[data-gang-filter="${gangFilter}"]`)?.focus({ preventScroll: true });
      });
    });
    containerEl?.querySelector("#btn-pv-toggle-gangs")?.addEventListener("click", () => {
      gangExpanded = !gangExpanded;
      renderTabSection();
      containerEl?.querySelector("#btn-pv-toggle-gangs")?.focus({ preventScroll: true });
    });

    // Wildlife sub-section switcher
    containerEl?.querySelectorAll("[data-wildlife-sub]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const next = btn.dataset.wildlifeSub || "animals";
        if (next === wildlifeSub) return;
        wildlifeSub = next;
        mobileSearchOpen = false;
        renderTabSection();
      });
    });

    // Mobile search toggle
    containerEl?.querySelector("#btn-pv-open-search")?.addEventListener("click", () => {
      mobileSearchOpen = true;
      renderTabSection();
      const input = containerEl?.querySelector(".pv-search-field");
      input?.focus();
    });
    containerEl?.querySelector("#btn-pv-close-search")?.addEventListener("click", () => {
      mobileSearchOpen = false;
      if (scope === "weapons") weaponQuery = "";
      else if (scope === "vehicles") vehQuery = "";
      else if (scope === "wildlife") animalQuery = "";
      else if (scope === "missions") missionQuery = "";
      else if (scope === "cheats") cheatQuery = "";
      else if (scope === "goals") searchQuery = "";
      renderTabSection();
    });

    // Active filter quick-clear chip
    containerEl?.querySelector("#btn-pv-clear-filter")?.addEventListener("click", () => {
      if (scope === "weapons") {
        weaponCat = "all";
        weaponStatus = "all";
      } else if (scope === "vehicles") {
        vehPageFilter = "all";
        vehStatus = "all";
      } else if (scope === "wildlife") {
        animalCat = "all";
        animalStatus = "all";
      } else if (scope === "goals") {
        selectedCat = "all";
        statusFilter = "all";
        onRouteChange?.(getRouteFragment());
      }
      renderTabSection();
    });

    // Filter sheet button
    containerEl?.querySelector("#btn-pv-open-filter")?.addEventListener("click", () => {
      openFilterSheet(scope, sd);
    });

    // Search input live filtering (updates results in-place without losing focus)
    const searchMap = [
      ["#pv-weapon-search", (val) => { weaponQuery = val; }],
      ["#pv-veh-search", (val) => { vehQuery = val; }],
      ["#pv-animal-search", (val) => { animalQuery = val; }],
      ["#pv-mission-search", (val) => { missionQuery = val; }],
      ["#pv-cheat-search", (val) => { cheatQuery = val; }],
      ["#pv-search-input", (val) => { searchQuery = val; }],
    ];
    for (const [sel, setter] of searchMap) {
      containerEl?.querySelector(sel)?.addEventListener("input", (e) => {
        setter(e.target.value || "");
        updateActiveListInPlace();
      });
    }

    bindListInteractions(sd);
  }

  /* ---------------- Main Shell Render (Row 1 Nav + History Strip + Tab Body) ---------------- */

  function render() {
    if (!containerEl || !progressData) return;
    const d = progressData;
    const g = d.game || {};
    const isGta6 = d.profile === "gta6";
    const { save: activeSave, isHistory } = getActiveSave();
    const sd = activeSave?.save_detail || null;
    const curTab = effectiveTab();

    // Progress view renders its own in-flow hero image in Overview; clear fullscreen backdrop
    setHeroBackdrop("", false);

    let tabsHtml = "";
    if (sd) {
      const hasCheats = Boolean((sd.challenges?.cheats || []).length);
      const tabs = [
        { id: "overview", label: t("progress.tab_overview") },
        { id: "compendium", label: t("progress.tab_compendium") },
        { id: "tasks", label: t("progress.tab_tasks") },
        ...(hasCheats ? [{ id: "cheats", label: t("progress.tab_cheats") }] : []),
      ];
      tabsHtml = `
        <nav class="pv-nav-tabs" role="tablist" aria-label="${esc(g.name)}">
          ${tabs
            .map(
              (tb) => `
              <button type="button" role="tab" aria-selected="${curTab === tb.id ? "true" : "false"}"
                      class="pv-nav-tab ${curTab === tb.id ? "active" : ""}" data-pv-tab="${tb.id}">
                ${esc(tb.label)}
              </button>`
            )
            .join("")}
        </nav>`;
    } else {
      tabsHtml = `<span class="pv-nav-game-title">${esc(g.name)}</span>`;
    }

    const gta6Tone = loadGta6Tone();
    if (isGta6) {
      document.body.classList.add("is-gta6-theme");
      document.body.dataset.gta6Tone = gta6Tone;
    } else {
      document.body.classList.remove("is-gta6-theme");
      delete document.body.dataset.gta6Tone;
    }
    const toneTitle = isZh()
      ? gta6Tone === "dusk"
        ? "切换为迈阿密暖昼（浅色）"
        : "切换为罪恶城黄昏（深色）"
      : gta6Tone === "dusk"
      ? "Switch to Vice Daylight (Light)"
      : "Switch to Vice Dusk (Dark)";

    containerEl.innerHTML = `
      <div class="progress-view ${isGta6 ? "theme-gta6" : "theme-generic"}">
        <div class="pv-nav-bar">
          <button type="button" class="pv-back-link" id="btn-pv-back" aria-label="${esc(t("progress.back_games"))}">
            ${uiIcons.back}
            <span class="pv-back-text">${esc(t("progress.back_games"))}</span>
          </button>
          <div class="pv-nav-center">${tabsHtml}</div>
          <div class="pv-more-anchor" id="pv-more-anchor">
            ${
              isGta6
                ? `<button type="button" class="pv-icon-action pv-tone-toggle" id="btn-pv-gta6-tone"
                           title="${esc(toneTitle)}" aria-label="${esc(toneTitle)}">
                     ${gta6Tone === "dusk" ? SUN_ICON : MOON_ICON}
                   </button>`
                : ""
            }
            <button type="button" class="pv-icon-action ${isHistory || spoilerShield ? "has-dot" : ""}" id="btn-pv-more"
                    aria-label="${esc(t("progress.more_menu"))}" aria-expanded="${moreMenuOpen ? "true" : "false"}">
              ${uiIcons.more}
            </button>
          </div>
        </div>

        ${
          isHistory && activeSave
            ? `<div class="pv-history-strip">
                 <span>${esc(t("progress.history_notice", { title: activeSave.title, time: fmtShortDate(activeSave.saved_at) }))}</span>
                 <button type="button" class="pv-history-back" id="btn-pv-latest-save">${esc(t("progress.back_to_latest"))}</button>
               </div>`
            : ""
        }

        <div id="pv-tab-body"></div>
      </div>`;

    containerEl.querySelector("#btn-pv-back")?.addEventListener("click", () => {
      closeMoreMenu();
      navigateToGames(currentTitleId);
    });

    containerEl.querySelector("#btn-pv-latest-save")?.addEventListener("click", () => {
      selectedSaveId = null;
      weaponCat = "all";
      vehPageFilter = "all";
      ledgerExpanded = false;
      gangExpanded = false;
      render();
    });

    containerEl.querySelector("#btn-pv-gta6-tone")?.addEventListener("click", () => {
      const next = loadGta6Tone() === "dusk" ? "daylight" : "dusk";
      saveGta6Tone(next);
      document.body.dataset.gta6Tone = next;
      const btn = containerEl.querySelector("#btn-pv-gta6-tone");
      if (btn) {
        const nextTitle = isZh()
          ? next === "dusk"
            ? "切换为迈阿密暖昼（浅色）"
            : "切换为罪恶城黄昏（深色）"
          : next === "dusk"
          ? "Switch to Vice Daylight (Light)"
          : "Switch to Vice Dusk (Dark)";
        btn.innerHTML = next === "dusk" ? SUN_ICON : MOON_ICON;
        btn.title = nextTitle;
        btn.setAttribute("aria-label", nextTitle);
      }
    });

    containerEl.querySelector("#btn-pv-more")?.addEventListener("click", (e) => {
      e.stopPropagation();
      if (moreMenuOpen) {
        closeMoreMenu();
      } else {
        moreMenuOpen = true;
        renderMorePopover();
      }
    });

    containerEl.querySelectorAll("[data-pv-tab]").forEach((btn) => {
      btn.addEventListener("click", () => {
        const nextTab = btn.dataset.pvTab || "overview";
        if (nextTab === activeTab) return;
        activeTab = nextTab;
        mobileSearchOpen = false;
        containerEl.querySelectorAll("[data-pv-tab]").forEach((el) => {
          const isAct = el.dataset.pvTab === activeTab;
          el.classList.toggle("active", isAct);
          el.setAttribute("aria-selected", isAct ? "true" : "false");
        });
        onRouteChange?.(getRouteFragment());
        renderTabSection();
      });
    });

    renderTabSection();
    if (moreMenuOpen) renderMorePopover();
  }

  async function loadData(notifyRoute = true) {
    if (!currentTitleId || !containerEl) return;
    if (activeController) activeController.abort();
    activeController = new AbortController();
    const myToken = ++mountToken;
    const data = await api.getGameProgress(currentTitleId, { signal: activeController.signal });
    if (myToken !== mountToken) return;
    progressData = data;
    render();
    if (notifyRoute) onRouteChange?.(getRouteFragment());
  }

  let subScrollBound = false;
  let lastSubScrollY = 0;
  let subScrollRaf = false;

  function ensureSubScrollBound() {
    if (subScrollBound) return;
    subScrollBound = true;
    lastSubScrollY = window.scrollY || 0;
    window.addEventListener(
      "scroll",
      () => {
        if (subScrollRaf) return;
        subScrollRaf = true;
        window.requestAnimationFrame(() => {
          subScrollRaf = false;
          if (!document.body.classList.contains("is-progress-view")) {
            document.body.classList.remove("pv-sub-hidden");
            return;
          }
          const y = Math.max(0, window.scrollY || 0);
          const maxScroll = Math.max(0, document.documentElement.scrollHeight - window.innerHeight);
          if (maxScroll > 0 && y >= maxScroll - 8) {
            lastSubScrollY = y;
            return;
          }
          const dy = y - lastSubScrollY;
          if (y <= 40) {
            document.body.classList.remove("pv-sub-hidden");
            lastSubScrollY = y;
          } else if (dy > 10 && y > 80) {
            document.body.classList.add("pv-sub-hidden");
            lastSubScrollY = y;
          } else if (dy < -8) {
            document.body.classList.remove("pv-sub-hidden");
            lastSubScrollY = y;
          }
        });
      },
      { passive: true }
    );
  }

  async function mount(el, opts = {}) {
    closeMoreMenu();
    closeOverlayDrawer();
    document.body.classList.remove("pv-sub-hidden");
    ensureSubScrollBound();
    ensureDesktopKeysBound();
    containerEl = el;
    const nextTid = String(opts.titleId || currentTitleId || "").trim();
    if (nextTid && nextTid !== currentTitleId) {
      currentTitleId = nextTid;
      spoilerShield = loadSpoilerPref(currentTitleId);
      selectedCat = opts.cat || "all";
      statusFilter = opts.status || "all";
      searchQuery = "";
      weaponCat = "all";
      weaponStatus = "all";
      weaponQuery = "";
      vehPageFilter = "all";
      vehStatus = "all";
      vehQuery = "";
      wildlifeSub = "animals";
      animalCat = "all";
      animalStatus = "all";
      animalQuery = "";
      missionQuery = "";
      mobileSearchOpen = false;
      ledgerExpanded = false;
      gangExpanded = false;
      selectedSaveId = null;
      if (opts.tab) {
        applyLegacyTab(opts.tab);
      } else if (selectedCat !== "all" || statusFilter !== "all") {
        activeTab = "tasks";
        tasksSub = "goals";
      } else {
        activeTab = "overview";
      }
    } else {
      if (opts.tab) applyLegacyTab(opts.tab);
      if (opts.cat !== undefined) selectedCat = opts.cat || "all";
      if (opts.status !== undefined) statusFilter = opts.status || "all";
    }
    await loadData(false);
    if (progressData?.profile === "gta6") {
      ensureWikiLoaded(currentTitleId);
    }
  }

  async function refresh() {
    if (!containerEl || !currentTitleId) return;
    try {
      await loadData(false);
    } catch (err) {
      if (err?.name !== "AbortError") {
        // ignore silent background refresh errors
      }
    }
  }

  function rerender() {
    render();
  }

  return { mount, refresh, rerender, getRouteFragment };
}
