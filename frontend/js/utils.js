/** Bilingual formatting & DOM utilities for PlayVault. */

import { getResolvedLang, t } from "./i18n.js";

export function esc(str) {
  return String(str ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function formatPlaytime(seconds) {
  const s = Number(seconds || 0);
  if (s <= 0) return t("fmt.no_record");
  const hours = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  if (hours > 0) return t("fmt.hours_mins", { h: hours, m: mins });
  if (mins > 0) return t("fmt.mins", { m: mins });
  return t("fmt.secs", { s });
}

export function formatRelativeTime(ts) {
  const val = Number(ts || 0);
  if (!val) return t("fmt.none");
  const now = Math.floor(Date.now() / 1000);
  const diff = Math.max(0, now - val);
  if (diff < 60) return t("fmt.just_now");
  if (diff < 3600) return t("fmt.mins_ago", { n: Math.floor(diff / 60) });
  if (diff < 86400) return t("fmt.hours_ago", { n: Math.floor(diff / 3600) });
  const days = Math.floor(diff / 86400);
  if (days === 1) return t("fmt.yesterday");
  if (days < 7) return t("fmt.days_ago", { n: days });
  return formatDateTime(val);
}

export function formatDateTime(ts) {
  const val = Number(ts || 0);
  if (!val) return "—";
  const d = new Date(val * 1000);
  const locale = getResolvedLang() === "zh" ? "zh-CN" : "en-US";
  return d.toLocaleString(locale, {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
  });
}

export function dayLabel(ts) {
  const val = Number(ts || 0);
  if (!val) return t("fmt.unknown_date");
  const d = new Date(val * 1000);
  const today = new Date();
  const yest = new Date(today.getTime() - 86400000);
  const key = (dt) => `${dt.getFullYear()}-${dt.getMonth()}-${dt.getDate()}`;
  if (key(d) === key(today)) return t("fmt.today");
  if (key(d) === key(yest)) return t("fmt.yesterday");
  if (getResolvedLang() === "zh") {
    return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日`;
  }
  return d.toLocaleDateString("en-US", { year: "numeric", month: "short", day: "numeric" });
}

export function formatBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1048576) return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1073741824) return `${(b / 1048576).toFixed(1)} MB`;
  return `${(b / 1073741824).toFixed(2)} GB`;
}

export function formatDuration(sec) {
  const s = Math.max(0, Number(sec || 0));
  if (s <= 0) return "";
  const rounded = Math.round(s);
  const m = Math.floor(rounded / 60);
  const r = rounded % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

export function showToast(msg, durationMs = 3200) {
  const root = document.getElementById("toast-root");
  if (!root || !msg) return;
  for (const existing of root.querySelectorAll(".toast")) {
    if (existing.textContent === msg) existing.remove();
  }
  while (root.children.length >= 3) {
    root.firstElementChild?.remove();
  }
  const el = document.createElement("div");
  el.className = "toast";
  el.textContent = msg;
  root.appendChild(el);
  setTimeout(() => {
    el.style.opacity = "0";
    el.style.transition = "opacity 0.25s";
    setTimeout(() => el.remove(), 260);
  }, durationMs);
}
