/** Game Progress Hub view: crisp editorial GTA VI compendium (2-row chrome, unified Filter Sheet, tailored density) + universal PS5 goals. */

import { api } from "../api.js";
import { trophyGradeSvg, uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { esc, formatDateTime, formatDuration, formatPlaytime, formatRelativeTime, showToast } from "../utils.js";

const CAT_ICON = {
  vehicles: () => uiIcons.car,
  world: () => uiIcons.mapPin,
  economy: () => uiIcons.dollar,
  activities: () => uiIcons.bolt,
  progress: () => uiIcons.compass,
};

const VALID_TABS = new Set(["overview", "weapons", "vehicles", "wildlife", "missions", "goals"]);
const SPOILER_STORAGE_PREFIX = "playvault_spoiler_shield_";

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
  return tr === key ? page : tr;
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
  let ledgerExpanded = false;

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
    if (!hasDecodedSave()) return "goals";
    return VALID_TABS.has(activeTab) ? activeTab : "overview";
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

  function closeOverlayDrawer() {
    removeOverlay("progress-dossier");
    removeOverlay("progress-filter");
    const root = document.getElementById("drawer-root");
    if (root) root.innerHTML = "";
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

  function openWeaponDossier(w, forceReveal = false) {
    const root = document.getElementById("drawer-root");
    if (!root || !w || !progressData) return;
    closeMoreMenu();
    const isDiscovered = Boolean(w.discovered);
    if (spoilerShield && !isDiscovered && !forceReveal) {
      renderSpoilerLockedDrawer(t(`progress.wep_${w.category}`), () => openWeaponDossier(w, true));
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
            <button type="button" class="icon-btn" id="btn-dossier-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
          <div class="drawer-body dossier-body">
            ${
              w.image_url
                ? `<div class="dossier-art-stage weapon">
                     <img src="${esc(w.image_url)}" alt="${esc(w.name)}" decoding="async" />
                   </div>`
                : ""
            }
            <div class="dossier-meta-line">
              <span class="pv-state-text ${isDiscovered ? "done" : "locked"}">${esc(
                t(isDiscovered ? "progress.wep_filter_owned" : "progress.wep_unowned_tag")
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
  }

  function openVehicleDossier(v, forceReveal = false) {
    const root = document.getElementById("drawer-root");
    if (!root || !v || !progressData) return;
    closeMoreMenu();
    if (spoilerShield && !v.discovered && !forceReveal) {
      renderSpoilerLockedDrawer(vehPageLabel(v.page), () => openVehicleDossier(v, true));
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
            <button type="button" class="icon-btn" id="btn-dossier-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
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
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".progress-dossier-panel");
    pushOverlay({ id: "progress-dossier", container: panel, onClose: closeOverlayDrawer });
    root.querySelector("#btn-dossier-close")?.addEventListener("click", closeOverlayDrawer);
    root.querySelector("#pv-dossier-backdrop")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-dossier-backdrop") closeOverlayDrawer();
    });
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

    const comp = ov.compendium;
    const chal = ov.challenges;
    const metrics = [];
    if (comp) {
      metrics.push(`
        <div class="pv-metric-cell">
          <div class="pv-metric-top">
            <span>${esc(t("progress.metric_compendium"))}</span>
            <span class="tabular-num">${esc(fmtPct(comp.pct))}</span>
          </div>
          <div class="pv-metric-val tabular-num">${comp.discovered} <span>/ ${comp.total}</span></div>
          <div class="pv-line-track"><div class="pv-line-fill teal" style="width:${Math.min(100, comp.pct)}%"></div></div>
        </div>`);
    }
    if (chal) {
      metrics.push(`
        <div class="pv-metric-cell">
          <div class="pv-metric-top">
            <span>${esc(t("progress.metric_challenges"))}</span>
            <span class="tabular-num">${esc(fmtPct(chal.pct))}</span>
          </div>
          <div class="pv-metric-val tabular-num">${chal.completed} <span>/ ${chal.total}</span></div>
          <div class="pv-line-track"><div class="pv-line-fill amber" style="width:${Math.min(100, chal.pct)}%"></div></div>
        </div>`);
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
    const cr = sd.career || {};
    const gangOps = sd.gang_operations || [];
    const ledger = sd.bank_ledger || [];

    const renderCharBlock = (name, monogram, accentCls, c) => `
      <div class="pv-char-block ${accentCls}">
        <div class="pv-char-top">
          <div class="pv-char-identity">
            ${
              c.avatar_url
                ? `<img class="pv-char-avatar" src="${esc(c.avatar_url)}" alt="${esc(name)}" decoding="async" />`
                : `<div class="pv-char-avatar pv-char-avatar-fallback">${esc(monogram)}</div>`
            }
            <div class="pv-char-id-copy">
              <div class="pv-char-name">${esc(name)}</div>
              <div class="pv-char-earned tabular-num">${esc(t("progress.char_earned"))} ${esc(fmtMoney(c.earned))}</div>
            </div>
          </div>
          <div class="pv-char-money-box">
            <span class="pv-char-money-label">${esc(t("progress.char_money"))}</span>
            <strong class="pv-char-money tabular-num">${esc(fmtMoney(c.money))}</strong>
          </div>
        </div>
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
      { label: t("progress.career_regions"), val: Number(cr.fog_regions || 0).toLocaleString(), sub: "" },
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

        <div class="pv-char-grid">
          ${renderCharBlock(t("progress.char_jason"), "J", "char-jason", jason)}
          ${renderCharBlock(t("progress.char_lucia"), "L", "char-lucia", lucia)}
        </div>

        ${
          relScore > 0 || rel.level
            ? `<div class="pv-bond-row">
                 <div class="pv-bond-head">
                   <span>${esc(t("progress.relationship_label"))}</span>
                   <span class="tabular-num"><strong>${esc(t("progress.relationship_lv", { lv: rel.level || 1 }))}</strong> · ${relScore} / 100</span>
                 </div>
                 <div class="pv-line-track"><div class="pv-line-fill" style="width:${relPct}%"></div></div>
               </div>`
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

  function renderWeaponsResultsHtml(items) {
    if (!items.length) {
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

    const ordinary = items.filter((w) => !w.variant);
    const variants = items.filter((w) => w.variant);
    const renderList = (rows) => `<div class="pv-weapons-list">${rows
      .map((w) => {
        const isDiscovered = Boolean(w.discovered);
        const isMasked = spoilerShield && !isDiscovered;
        const sp = w.specs || {};
        const catLabel = t(`progress.wep_${w.category}`);

        const metaParts = [catLabel];
        if (!isMasked) {
          if (sp.clip_size > 0) metaParts.push(t("progress.wep_clip_short", { n: sp.clip_size }));
          if (sp.range_m > 0) metaParts.push(`${sp.range_m}m`);
        }
        const statText = isDiscovered
          ? w.kills > 0
            ? t("progress.wep_kills", { n: w.kills })
            : w.held_sec > 0
              ? formatDuration(w.held_sec)
              : ""
          : t("progress.wep_unowned_tag");
        const showDiscoveredInline = isDiscovered && weaponStatus !== "owned";

        return `
          <button type="button" class="pv-wep-item ${isDiscovered ? "owned" : "unowned"} ${isMasked ? "masked" : ""}" data-open-weapon="${esc(w.id)}">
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
    return `${ordinary.length ? renderList(ordinary) : ""}
      ${variants.length ? `<section class="pv-weapon-variants">
        <h3 class="pv-block-heading">${esc(t("progress.wep_variants"))}</h3>
        ${renderList(variants)}
      </section>` : ""}`;
  }

  function buildWeaponsTabHtml(sd) {
    const allWeps = weaponCatalog(sd);
    const items = filterWeapons(allWeps);
    const filterParts = [];
    if (weaponCat !== "all") filterParts.push(t(`progress.wep_${weaponCat}`));
    if (weaponStatus !== "all") filterParts.push(t(`progress.wep_filter_${weaponStatus}`));

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-title">${esc(t("progress.tab_weapons"))}</span><span class="pv-bar-count tabular-num">${esc(discoveryCount(allWeps))}</span>`,
          searchId: "pv-weapon-search",
          searchValue: weaponQuery,
          searchPlaceholder: t("progress.wep_search"),
          showFilter: true,
          filterActive: filterParts.length > 0,
          activeFilterText: filterParts.join(" · "),
        })}
        <div id="pv-tab-results">${renderWeaponsResultsHtml(items)}</div>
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
          leftHtml: `<span class="pv-bar-title">${esc(t("progress.veh_list_title"))}</span><span class="pv-bar-count tabular-num">${esc(discoveryCount(allItems))}</span>`,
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
                return `
                  <div class="pv-animal-row ${a.discovered ? "discovered" : "undiscovered"}">
                    <span class="pv-row-check ${a.discovered ? "done" : ""}" aria-hidden="true">${a.discovered ? uiIcons.check : ""}</span>
                    <span class="pv-animal-title">${esc(isMasked ? t("progress.wildlife_classified") : a.name)}</span>
                    ${a.rare && !isMasked ? `<span class="pv-rare-text">${esc(t("progress.wildlife_rare_tag"))}</span>` : ""}
                  </div>`;
              })
              .join("")}
          </div>
        </div>`
      )
      .join("")}</div>`;
  }

  function renderCollectiblesHtml(sd) {
    const colCats = sd.collectibles?.categories || [];
    if (!colCats.length) {
      return `<div class="pv-empty-block"><p>${esc(t("progress.wildlife_empty"))}</p></div>`;
    }
    return `
      <div class="pv-col-list">
        ${colCats
          .map((c) => {
            const canExpand = Boolean(c.items?.length);
            const pct = c.total > 0 ? Math.min(100, (c.found / c.total) * 100) : 0;
            const label = colCatLabel(c.category);
            const header = `
                <div class="pv-col-top">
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
            return `<details class="pv-col-row">
              <summary class="pv-col-summary">${header}</summary>
              <ul class="pv-col-items">${c.items.map((item) => `
                <li class="pv-col-item">
                  <span>${esc(spoilerShield && !item.found ? t("progress.col_hidden") : collectibleName(item, c.category))}</span>
                  <span class="pv-state-text ${item.found ? "done" : "locked"}">${esc(t(item.found ? "progress.col_found" : "progress.col_not_found"))}</span>
                </li>`).join("")}</ul>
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
    const shownAnimals = isAnimals ? filterAnimals(allAnimals) : [];

    const filterParts = [];
    if (isAnimals) {
      if (animalCat !== "all") filterParts.push(t(`progress.wildlife_cat_${animalCat}`));
      if (animalStatus !== "all") filterParts.push(t(`progress.veh_filter_${animalStatus}`));
    }

    const leftHtml = hasCols
      ? `<div class="pv-sub-switch" role="tablist">
           <button type="button" class="pv-sub-switch-btn ${isAnimals ? "active" : ""}" data-wildlife-sub="animals">
             ${esc(t("progress.wildlife_view_animals"))}
             ${isAnimals ? `<span class="pv-sub-count tabular-num">
               <span class="pv-sub-count-label">${esc(t("progress.veh_status_discovered"))} </span>
               ${allAnimals.filter((animal) => animal.discovered).length} / ${allAnimals.length}
             </span>` : ""}
           </button>
           <button type="button" class="pv-sub-switch-btn ${!isAnimals ? "active" : ""}" data-wildlife-sub="collectibles">
             ${esc(t("progress.wildlife_view_collectibles"))}
           </button>
         </div>`
      : `<span class="pv-bar-title">${esc(t("progress.wildlife_view_animals"))}</span><span class="pv-bar-count tabular-num">${esc(discoveryCount(allAnimals))}</span>`;

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml,
          searchId: isAnimals ? "pv-animal-search" : "",
          searchValue: animalQuery,
          searchPlaceholder: t("progress.wildlife_search"),
          showFilter: isAnimals,
          filterActive: filterParts.length > 0,
          activeFilterText: filterParts.join(" · "),
        })}
        <div id="pv-tab-results">${isAnimals ? renderAnimalsResultsHtml(shownAnimals) : renderCollectiblesHtml(sd)}</div>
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

    return `
      <section class="pv-section">
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-title">${esc(t("progress.missions_title"))}</span><span class="pv-bar-count tabular-num" id="pv-result-count">${filtered.length}</span>`,
          searchId: "pv-mission-search",
          searchValue: missionQuery,
          searchPlaceholder: t("progress.missions_search"),
          showFilter: false,
        })}
        <div id="pv-tab-results">${renderMissionsResultsHtml(filtered)}</div>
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

    return `
      <section class="pv-section">
        ${heroFallback}
        ${buildActionBarHtml({
          leftHtml: `<span class="pv-bar-title">${esc(t("progress.tab_goals"))}</span><span class="pv-bar-count tabular-num" id="pv-result-count">${shown.length} / ${allTrackers.length}</span>`,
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
    const curTab = effectiveTab();
    const mount = containerEl?.querySelector("#pv-tab-results");
    if (!mount) return;

    mount.querySelector("#btn-pv-empty-reset")?.addEventListener("click", () => {
      if (curTab === "weapons") {
        weaponCat = "all";
        weaponStatus = "all";
        weaponQuery = "";
      } else if (curTab === "vehicles") {
        vehPageFilter = "all";
        vehStatus = "all";
        vehQuery = "";
      } else if (curTab === "wildlife") {
        animalCat = "all";
        animalStatus = "all";
        animalQuery = "";
      } else if (curTab === "goals") {
        selectedCat = "all";
        statusFilter = "all";
        searchQuery = "";
        onRouteChange?.(getRouteFragment());
      }
      renderTabSection();
    });

    if (curTab === "weapons" && sd) {
      const byId = new Map(weaponCatalog(sd).map((w) => [w.id, w]));
      mount.querySelectorAll("[data-open-weapon]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const w = byId.get(btn.dataset.openWeapon);
          if (w) openWeaponDossier(w);
        });
      });
    } else if (curTab === "vehicles") {
      mount.querySelectorAll("[data-open-veh]").forEach((btn) => {
        btn.addEventListener("click", () => {
          const idx = Number(btn.dataset.openVeh);
          const v = currentVehSnapshot[idx];
          if (v) openVehicleDossier(v);
        });
      });
    } else if (curTab === "goals") {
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
    const curTab = effectiveTab();
    const { save } = getActiveSave();
    const sd = save?.save_detail || null;
    const mount = containerEl?.querySelector("#pv-tab-results");
    const cntEl = containerEl?.querySelector("#pv-result-count");
    if (!mount) return;

    if (curTab === "weapons" && sd) {
      const items = filterWeapons(weaponCatalog(sd));
      mount.innerHTML = renderWeaponsResultsHtml(items);
    } else if (curTab === "vehicles" && sd) {
      const all = sd.vehicles?.items || [];
      currentVehSnapshot = filterVehicles(all);
      mount.innerHTML = renderVehiclesResultsHtml(currentVehSnapshot);
    } else if (curTab === "wildlife" && sd) {
      const all = sd.animals?.items || [];
      const items = filterAnimals(all);
      mount.innerHTML = renderAnimalsResultsHtml(items);
    } else if (curTab === "missions" && sd) {
      const q = missionQuery.trim().toLowerCase();
      const all = sd.missions?.items || [];
      const items = q ? all.filter((m) => m.title.toLowerCase().includes(q)) : all;
      mount.innerHTML = renderMissionsResultsHtml(items);
      if (cntEl) cntEl.textContent = String(items.length);
    } else if (curTab === "goals") {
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
    } else if (sd && curTab === "weapons") {
      html = buildWeaponsTabHtml(sd);
    } else if (sd && curTab === "vehicles") {
      currentVehSnapshot = filterVehicles(sd.vehicles?.items || []);
      html = buildVehiclesTabHtml(sd);
    } else if (sd && curTab === "wildlife") {
      html = buildWildlifeTabHtml(sd);
    } else if (sd && curTab === "missions") {
      html = buildMissionsTabHtml(sd);
    } else {
      html = buildGoalsTabHtml(!sd);
    }

    host.innerHTML = html;
    bindTabSectionEvents(sd);
  }

  function bindTabSectionEvents(sd) {
    const curTab = effectiveTab();
    const g = progressData?.game || {};

    // Overview interactions
    containerEl?.querySelector("#btn-kpi-trophies")?.addEventListener("click", () => {
      closeMoreMenu();
      if (g.trophy_set_id) navigateToTrophySet(g.trophy_set_id);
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
      if (curTab === "weapons") weaponQuery = "";
      else if (curTab === "vehicles") vehQuery = "";
      else if (curTab === "wildlife") animalQuery = "";
      else if (curTab === "missions") missionQuery = "";
      else if (curTab === "goals") searchQuery = "";
      renderTabSection();
    });

    // Active filter quick-clear chip
    containerEl?.querySelector("#btn-pv-clear-filter")?.addEventListener("click", () => {
      if (curTab === "weapons") {
        weaponCat = "all";
        weaponStatus = "all";
      } else if (curTab === "vehicles") {
        vehPageFilter = "all";
        vehStatus = "all";
      } else if (curTab === "wildlife") {
        animalCat = "all";
        animalStatus = "all";
      } else if (curTab === "goals") {
        selectedCat = "all";
        statusFilter = "all";
        onRouteChange?.(getRouteFragment());
      }
      renderTabSection();
    });

    // Filter sheet button
    containerEl?.querySelector("#btn-pv-open-filter")?.addEventListener("click", () => {
      openFilterSheet(curTab, sd);
    });

    // Search input live filtering (updates results in-place without losing focus)
    const searchMap = [
      ["#pv-weapon-search", (val) => { weaponQuery = val; }],
      ["#pv-veh-search", (val) => { vehQuery = val; }],
      ["#pv-animal-search", (val) => { animalQuery = val; }],
      ["#pv-mission-search", (val) => { missionQuery = val; }],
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
      const hasWildlife = Boolean((sd.animals?.items || []).length || (sd.collectibles?.categories || []).length);
      const tabs = [
        { id: "overview", label: t("progress.tab_overview") },
        { id: "weapons", label: t("progress.tab_weapons") },
        { id: "vehicles", label: t("progress.tab_vehicles") },
        ...(hasWildlife ? [{ id: "wildlife", label: t("progress.tab_wildlife") }] : []),
        { id: "missions", label: t("progress.tab_missions") },
        { id: "goals", label: t("progress.tab_goals") },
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

    containerEl.innerHTML = `
      <div class="progress-view ${isGta6 ? "theme-gta6" : "theme-generic"}">
        <div class="pv-nav-bar">
          <button type="button" class="pv-back-link" id="btn-pv-back" aria-label="${esc(t("progress.back_games"))}">
            ${uiIcons.back}
            <span class="pv-back-text">${esc(t("progress.back_games"))}</span>
          </button>
          <div class="pv-nav-center">${tabsHtml}</div>
          <div class="pv-more-anchor" id="pv-more-anchor">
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

  async function mount(el, opts = {}) {
    closeMoreMenu();
    closeOverlayDrawer();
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
      if (opts.tab && VALID_TABS.has(opts.tab)) {
        activeTab = opts.tab;
      } else if (selectedCat !== "all" || statusFilter !== "all") {
        activeTab = "goals";
      } else {
        activeTab = "overview";
      }
    } else {
      if (opts.tab && VALID_TABS.has(opts.tab)) activeTab = opts.tab;
      if (opts.cat !== undefined) selectedCat = opts.cat || "all";
      if (opts.status !== undefined) statusFilter = opts.status || "all";
    }
    await loadData(false);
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
