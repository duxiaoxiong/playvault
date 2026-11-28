/** Formatting & DOM utilities for PlayVault. */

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
  if (s <= 0) return "尚未记录";
  const hours = Math.floor(s / 3600);
  const mins = Math.floor((s % 3600) / 60);
  if (hours > 0) return `${hours} 小时 ${mins} 分钟`;
  if (mins > 0) return `${mins} 分钟`;
  return `${s} 秒`;
}

export function formatRelativeTime(ts) {
  const t = Number(ts || 0);
  if (!t) return "暂无记录";
  const now = Math.floor(Date.now() / 1000);
  const diff = Math.max(0, now - t);
  if (diff < 60) return "刚刚";
  if (diff < 3600) return `${Math.floor(diff / 60)} 分钟前`;
  if (diff < 86400) return `${Math.floor(diff / 3600)} 小时前`;
  const days = Math.floor(diff / 86400);
  if (days === 1) return "昨天";
  if (days < 7) return `${days} 天前`;
  return formatDateTime(t);
}

export function formatDateTime(ts) {
  const t = Number(ts || 0);
  if (!t) return "—";
  const d = new Date(t * 1000);
  return d.toLocaleString("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hour12: false,
  });
}

export function dayLabel(ts) {
  const t = Number(ts || 0);
  if (!t) return "未知日期";
  const d = new Date(t * 1000);
  const today = new Date();
  const yest = new Date(today.getTime() - 86400000);
  const key = (dt) => `${dt.getFullYear()}-${dt.getMonth()}-${dt.getDate()}`;
  if (key(d) === key(today)) return "今天";
  if (key(d) === key(yest)) return "昨天";
  return `${d.getFullYear()} 年 ${d.getMonth() + 1} 月 ${d.getDate()} 日`;
}

export function formatBytes(bytes) {
  const b = Number(bytes || 0);
  if (b < 1024) return `${b} B`;
  if (b < 1048576) return `${(b / 1024).toFixed(1)} KB`;
  if (b < 1073741824) return `${(b / 1048576).toFixed(1)} MB`;
  return `${(b / 1073741824).toFixed(2)} GB`;
}

export function formatDuration(sec) {
  const s = Math.max(0, Math.round(Number(sec || 0)));
  const m = Math.floor(s / 60);
  const r = s % 60;
  return `${m}:${String(r).padStart(2, "0")}`;
}

export function showToast(msg, durationMs = 3200) {
  const root = document.getElementById("toast-root");
  if (!root) return;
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
