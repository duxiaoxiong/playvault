/** Reusable Bottom Sheet (mobile) / Side Drawer (desktop) Filter Sheet for Media, Trophies, and Games Library. */

import { uiIcons } from "../icons.js";
import { t } from "../i18n.js";
import { pushOverlay, removeOverlay } from "../overlay.js";
import { esc } from "../utils.js";

/**
 * Open a clean multi-group Filter Sheet.
 * @param {object} cfg
 * @param {string} cfg.title - Sheet title
 * @param {Array<{ key: string, label: string, options: Array<{ id: string, label: string, meta?: string }> }>} cfg.groups
 * @param {Record<string, string>} cfg.initial - Initial selected values keyed by group.key
 * @param {Record<string, string>} cfg.defaults - Reset values keyed by group.key
 * @param {(draft: Record<string, string>) => string} [cfg.applyLabel] - Optional dynamic button label
 * @param {(values: Record<string, string>) => void} cfg.onApply
 */
export function openFilterSheet({ title, groups, initial, defaults, applyLabel, onApply }) {
  const root = document.getElementById("drawer-root");
  if (!root) return;

  const draft = { ...initial };

  function close() {
    removeOverlay("shared-filter-sheet");
    root.innerHTML = "";
  }

  function render() {
    const btnText = applyLabel ? applyLabel(draft) : t("common.confirm");
    root.innerHTML = `
      <div class="drawer-backdrop progress-dossier-backdrop" id="pv-shared-filter-bg">
        <aside class="drawer-panel progress-dossier-panel pv-filter-sheet" role="dialog" aria-modal="true" aria-label="${esc(title)}">
          <div class="drawer-head">
            <div class="dossier-head-meta">
              <h2 class="drawer-title">${esc(title)}</h2>
            </div>
            <button type="button" class="icon-btn" id="btn-sfs-close" aria-label="${esc(t("common.close"))}">${uiIcons.close}</button>
          </div>
          <div class="drawer-body pv-filter-sheet-body">
            ${groups
              .map(
                (grp) => `
                <div class="pv-filter-group">
                  <div class="pv-filter-group-label">${esc(grp.label)}</div>
                  <div class="pv-opt-list">
                    ${grp.options
                      .map((opt) => {
                        const active = String(draft[grp.key] ?? "") === String(opt.id);
                        return `
                          <button type="button" class="pv-opt-row ${active ? "active" : ""}"
                                  data-sfs-key="${esc(grp.key)}" data-sfs-val="${esc(opt.id)}">
                            <span class="pv-opt-label">${esc(opt.label)}</span>
                            <span class="pv-opt-right tabular-num">
                              ${opt.meta ? `<span>${esc(opt.meta)}</span>` : ""}
                              <span class="pv-opt-check" aria-hidden="true">${active ? uiIcons.check : ""}</span>
                            </span>
                          </button>`;
                      })
                      .join("")}
                  </div>
                </div>`
              )
              .join("")}
          </div>
          <div class="pv-filter-foot">
            <button type="button" class="pv-btn-ghost" id="btn-sfs-reset">${esc(t("progress.filter_reset"))}</button>
            <button type="button" class="pv-btn-primary" id="btn-sfs-apply">${esc(btnText)}</button>
          </div>
        </aside>
      </div>`;

    const panel = root.querySelector(".pv-filter-sheet");
    pushOverlay({ id: "shared-filter-sheet", container: panel, onClose: close });

    root.querySelector("#btn-sfs-close")?.addEventListener("click", close);
    root.querySelector("#pv-shared-filter-bg")?.addEventListener("click", (e) => {
      if (e.target.id === "pv-shared-filter-bg") close();
    });
    root.querySelectorAll("[data-sfs-key]").forEach((btn) => {
      btn.addEventListener("click", () => {
        draft[btn.dataset.sfsKey] = btn.dataset.sfsVal ?? "";
        render();
      });
    });
    root.querySelector("#btn-sfs-reset")?.addEventListener("click", () => {
      Object.assign(draft, defaults);
      render();
    });
    root.querySelector("#btn-sfs-apply")?.addEventListener("click", () => {
      close();
      onApply({ ...draft });
    });
  }

  render();
}
