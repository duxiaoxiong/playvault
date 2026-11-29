/** Curated PlayStation glass color themes for PlayVault. */

const STORAGE_KEY = "playvault_ui_theme";

export const THEMES = [
  { id: "ps-blue", nameKey: "theme.ps-blue", swatch: ["#0070d1", "#3aa0ff"], bgHex: "#06090f" },
  { id: "ps5-white", nameKey: "theme.ps5-white", swatch: ["#f8fafc", "#0070d1"], bgHex: "#eef2f7" },
  { id: "cosmic-red", nameKey: "theme.cosmic-red", swatch: ["#d91c48", "#ff4d79"], bgHex: "#0e0609" },
  { id: "galactic-purple", nameKey: "theme.galactic-purple", swatch: ["#7c3aed", "#b784ff"], bgHex: "#090612" },
  { id: "emerald-cyber", nameKey: "theme.emerald-cyber", swatch: ["#059669", "#2ee6a8"], bgHex: "#050d0c" },
  { id: "amber-gold", nameKey: "theme.amber-gold", swatch: ["#d98218", "#ffbe4f"], bgHex: "#0b0906" },
  { id: "graphite-oled", nameKey: "theme.graphite-oled", swatch: ["#4f6d9a", "#9bc4ff"], bgHex: "#030406" },
];

const THEME_MAP = new Map(THEMES.map((th) => [th.id, th]));

export function hasLocalThemeOverride() {
  try {
    const val = localStorage.getItem(STORAGE_KEY) || "";
    return THEME_MAP.has(val);
  } catch {
    return false;
  }
}

export function getTheme() {
  try {
    const val = localStorage.getItem(STORAGE_KEY) || "ps-blue";
    return THEME_MAP.has(val) ? val : "ps-blue";
  } catch {
    return "ps-blue";
  }
}

export function applyTheme(id, { persistLocal = true } = {}) {
  const picked = THEME_MAP.get(id) || THEMES[0];
  document.documentElement.dataset.theme = picked.id;
  const meta = document.querySelector('meta[name="theme-color"]');
  if (meta) meta.setAttribute("content", picked.bgHex);
  if (persistLocal) {
    try {
      localStorage.setItem(STORAGE_KEY, picked.id);
    } catch {
      // ignore storage restrictions
    }
  }
  return picked;
}

export function syncThemeFromServer(serverTheme) {
  if (hasLocalThemeOverride()) return;
  if (serverTheme && THEME_MAP.has(serverTheme)) {
    applyTheme(serverTheme, { persistLocal: false });
  }
}
