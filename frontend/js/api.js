/** API client for PlayVault backend. */

async function request(url, options = {}) {
  const res = await fetch(url, {
    headers: { "Content-Type": "application/json", ...(options.headers || {}) },
    ...options,
  });
  const text = await res.text();
  let data = null;
  try {
    data = text ? JSON.parse(text) : null;
  } catch {
    data = { detail: text };
  }
  if (!res.ok) {
    const msg = (data && (data.detail || data.error)) || `HTTP ${res.status}`;
    throw new Error(msg);
  }
  return data;
}

export const api = {
  getStatus: () => request("/api/status"),
  triggerSync: () => request("/api/sync", { method: "POST" }),
  getGames: () => request("/api/games"),
  launchGame: (titleId) => request(`/api/games/${encodeURIComponent(titleId)}/launch`, { method: "POST" }),
  getTrophies: () => request("/api/trophies"),
  getTrophySet: (npCommId, filter = "all", sort = "default") =>
    request(`/api/trophies/${encodeURIComponent(npCommId)}?filter=${filter}&sort=${sort}`),
  getMedia: ({ kind = "all", titleId = "", favorited = null, sort = "newest" } = {}) => {
    const params = new URLSearchParams({ kind, sort });
    if (titleId) params.set("title_id", titleId);
    if (favorited !== null) params.set("favorited", String(favorited));
    return request(`/api/media?${params.toString()}`);
  },
  setFavorite: (id, favorited) =>
    request(`/api/media/${encodeURIComponent(id)}/favorite`, {
      method: "POST",
      body: JSON.stringify({ favorited }),
    }),
  deleteMedia: (id, scope) =>
    request(`/api/media/${encodeURIComponent(id)}?scope=${encodeURIComponent(scope)}`, {
      method: "DELETE",
    }),
  getStorage: () => request("/api/storage"),
  updateSettings: (payload) =>
    request("/api/settings", { method: "PATCH", body: JSON.stringify(payload) }),
  previewPs5Cleanup: (kind = "all", olderThanDays = 0) =>
    request(`/api/storage/ps5-cleanup/preview?kind=${encodeURIComponent(kind)}&older_than_days=${olderThanDays}`),
  executePs5Cleanup: (kind = "all", olderThanDays = 0) =>
    request("/api/storage/ps5-cleanup", {
      method: "POST",
      body: JSON.stringify({ confirm: true, kind, older_than_days: olderThanDays }),
    }),
};
