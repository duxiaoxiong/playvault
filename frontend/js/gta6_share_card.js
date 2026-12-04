/**
 * Native Canvas 2D high-resolution GTA VI Dossier Share Card renderer.
 * Zero external dependencies, 100% offline/same-origin safe.
 *
 * Modes:
 *  - "duo"   : 1080px vertical editorial poster (ideal for WeChat / LINUX DO / mobile)
 *  - "jason" : 1440x860 widescreen protagonist dossier (Jason Duval)
 *  - "lucia" : 1440x860 widescreen protagonist dossier (Lucia Caminos)
 */

const FONT_STACK =
  '"Plus Jakarta Sans", -apple-system, BlinkMacSystemFont, "PingFang SC", "Hiragino Sans GB", "Microsoft YaHei", sans-serif';

const PALETTES = {
  dusk: {
    bgTop: "#361e42",
    bgMid: "#53315d",
    bgBot: "#2a1636",
    glow1: "rgba(170, 92, 160, 0.42)",
    glow2: "rgba(232, 118, 164, 0.22)",
    glow3: "rgba(63, 232, 216, 0.12)",
    card: "rgba(28, 17, 40, 0.72)",
    card2: "rgba(44, 27, 61, 0.72)",
    border: "rgba(255, 224, 238, 0.14)",
    borderHi: "rgba(232, 118, 164, 0.38)",
    ink: "#fdf6fb",
    inkDim: "rgba(248, 236, 245, 0.78)",
    inkMuted: "rgba(236, 214, 232, 0.56)",
    rose: "#e876a4",
    coral: "#ff9a68",
    teal: "#3fe8d8",
    amber: "#ffad60",
    violet: "#9b82f3",
    sky: "#5cb8ff",
    roseSoft: "rgba(232, 118, 164, 0.20)",
    tealSoft: "rgba(63, 232, 216, 0.18)",
    amberSoft: "rgba(255, 173, 96, 0.18)",
    track: "rgba(255, 224, 238, 0.12)",
    thumbBg: "rgba(14, 9, 22, 0.55)",
    scrimTop: "rgba(20, 11, 29, 0.16)",
    scrimBot: "rgba(22, 12, 32, 0.94)",
  },
  daylight: {
    bgTop: "#fdf5f2",
    bgMid: "#f7eaf4",
    bgBot: "#efe5f6",
    glow1: "rgba(240, 106, 69, 0.20)",
    glow2: "rgba(198, 53, 142, 0.16)",
    glow3: "rgba(0, 156, 149, 0.10)",
    card: "rgba(255, 252, 250, 0.92)",
    card2: "rgba(246, 234, 242, 0.88)",
    border: "rgba(154, 66, 128, 0.15)",
    borderHi: "rgba(198, 53, 142, 0.34)",
    ink: "#24132b",
    inkDim: "#4f365c",
    inkMuted: "#7a5e88",
    rose: "#c6358e",
    coral: "#e8683c",
    teal: "#009c95",
    amber: "#d96b27",
    violet: "#7c5ce0",
    sky: "#2488d8",
    roseSoft: "rgba(198, 53, 142, 0.12)",
    tealSoft: "rgba(0, 156, 149, 0.12)",
    amberSoft: "rgba(217, 107, 39, 0.14)",
    track: "rgba(154, 66, 128, 0.12)",
    thumbBg: "rgba(36, 19, 43, 0.08)",
    scrimTop: "rgba(20, 11, 29, 0.18)",
    scrimBot: "rgba(22, 12, 32, 0.90)",
  },
};

function font(size, weight = 600) {
  return `${weight} ${size}px ${FONT_STACK}`;
}

function fmtMoney(n, hideMoney = false) {
  if (hideMoney) return "••••";
  const v = Number(n || 0);
  if (!Number.isFinite(v)) return "$0";
  const sign = v < 0 ? "-" : "";
  return `${sign}$${Math.abs(Math.round(v)).toLocaleString("en-US")}`;
}

function fmtPct(v) {
  if (v === null || v === undefined || Number.isNaN(Number(v))) return "—";
  const num = Number(v);
  return `${Number.isInteger(num) ? num : Number(num.toFixed(2))}%`;
}

function fmtTimer(rawSec, zh) {
  const s = Math.max(0, Math.round(Number(rawSec) || 0));
  if (!s) return "—";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  const rem = s % 60;
  if (h > 0) return m > 0 ? (zh ? `${h}小时 ${m}分` : `${h}h ${m}m`) : zh ? `${h}小时` : `${h}h`;
  if (m > 0) return rem > 0 ? (zh ? `${m}分 ${rem}秒` : `${m}m ${rem}s`) : zh ? `${m}分` : `${m}m`;
  return zh ? `${rem}秒` : `${rem}s`;
}

function fmtPlaytimeHours(sec, zh) {
  const s = Math.max(0, Math.round(Number(sec) || 0));
  if (!s) return "";
  const h = Math.floor(s / 3600);
  const m = Math.floor((s % 3600) / 60);
  if (h > 0) return zh ? `${h} 小时 ${m} 分钟` : `${h}h ${m}m`;
  return zh ? `${m} 分钟` : `${m}m`;
}

function loadImage(url) {
  if (!url) return Promise.resolve(null);
  return new Promise((resolve) => {
    const img = new Image();
    img.crossOrigin = "anonymous";
    let settled = false;
    const done = (val) => {
      if (settled) return;
      settled = true;
      resolve(val);
    };
    const timer = setTimeout(() => done(null), 6000);
    img.onload = () => {
      clearTimeout(timer);
      done(img.naturalWidth > 0 ? img : null);
    };
    img.onerror = () => {
      clearTimeout(timer);
      done(null);
    };
    img.src = url;
  });
}

function roundRectPath(ctx, x, y, w, h, r) {
  const rr = Math.min(r, w / 2, h / 2);
  ctx.beginPath();
  ctx.moveTo(x + rr, y);
  ctx.arcTo(x + w, y, x + w, y + h, rr);
  ctx.arcTo(x + w, y + h, x, y + h, rr);
  ctx.arcTo(x, y + h, x, y, rr);
  ctx.arcTo(x, y, x + w, y, rr);
  ctx.closePath();
}

function fillRoundRect(ctx, x, y, w, h, r, fill, stroke = null, lineWidth = 1) {
  roundRectPath(ctx, x, y, w, h, r);
  if (fill) {
    ctx.fillStyle = fill;
    ctx.fill();
  }
  if (stroke) {
    ctx.strokeStyle = stroke;
    ctx.lineWidth = lineWidth;
    ctx.stroke();
  }
}

function drawImageCover(ctx, img, x, y, w, h, r = 0, focusY = 0.25) {
  if (!img) return;
  ctx.save();
  if (r > 0) {
    roundRectPath(ctx, x, y, w, h, r);
    ctx.clip();
  } else {
    ctx.beginPath();
    ctx.rect(x, y, w, h);
    ctx.clip();
  }
  const ir = img.naturalWidth / img.naturalHeight;
  const br = w / h;
  let dw = w;
  let dh = h;
  let dx = x;
  let dy = y;
  if (ir > br) {
    dh = h;
    dw = h * ir;
    dx = x - (dw - w) * 0.5;
  } else {
    dw = w;
    dh = w / ir;
    dy = y - (dh - h) * focusY;
  }
  ctx.drawImage(img, dx, dy, dw, dh);
  ctx.restore();
}

function drawImageContain(ctx, img, x, y, w, h, r = 0, pad = 6) {
  if (!img) return;
  ctx.save();
  if (r > 0) {
    roundRectPath(ctx, x, y, w, h, r);
    ctx.clip();
  }
  const aw = Math.max(1, w - pad * 2);
  const ah = Math.max(1, h - pad * 2);
  const scale = Math.min(aw / img.naturalWidth, ah / img.naturalHeight);
  const dw = img.naturalWidth * scale;
  const dh = img.naturalHeight * scale;
  ctx.drawImage(img, x + (w - dw) / 2, y + (h - dh) / 2, dw, dh);
  ctx.restore();
}

function ellipsize(ctx, text, maxW) {
  const s = String(text ?? "");
  if (!s) return "";
  if (ctx.measureText(s).width <= maxW) return s;
  let lo = 0;
  let hi = s.length;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (ctx.measureText(s.slice(0, mid) + "…").width <= maxW) lo = mid;
    else hi = mid - 1;
  }
  return s.slice(0, lo) + "…";
}

function drawBackground(ctx, w, h, pal) {
  const grad = ctx.createLinearGradient(0, 0, w * 0.85, h);
  grad.addColorStop(0, pal.bgTop);
  grad.addColorStop(0.52, pal.bgMid);
  grad.addColorStop(1, pal.bgBot);
  ctx.fillStyle = grad;
  ctx.fillRect(0, 0, w, h);

  const g1 = ctx.createRadialGradient(w * 0.88, h * 0.08, 20, w * 0.88, h * 0.08, w * 0.65);
  g1.addColorStop(0, pal.glow1);
  g1.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g1;
  ctx.fillRect(0, 0, w, h);

  const g2 = ctx.createRadialGradient(w * 0.12, h * 0.85, 20, w * 0.12, h * 0.85, w * 0.55);
  g2.addColorStop(0, pal.glow2);
  g2.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g2;
  ctx.fillRect(0, 0, w, h);

  const g3 = ctx.createRadialGradient(w * 0.2, h * 0.25, 10, w * 0.2, h * 0.25, w * 0.45);
  g3.addColorStop(0, pal.glow3);
  g3.addColorStop(1, "rgba(0,0,0,0)");
  ctx.fillStyle = g3;
  ctx.fillRect(0, 0, w, h);
}

function drawPillFlow(ctx, items, x, y, maxW, opts) {
  const {
    fontSize = 18,
    padX = 14,
    pillH = 34,
    gapX = 10,
    gapY = 10,
    bg,
    border,
    color,
    strongColor,
    maxRows = 2,
  } = opts;
  let cx = x;
  let cy = y;
  let rows = 1;
  ctx.textBaseline = "middle";
  for (const item of items) {
    const isPair = Array.isArray(item);
    const k = isPair ? String(item[0]) : String(item);
    const v = isPair ? String(item[1]) : "";
    ctx.font = font(fontSize, isPair ? 500 : 600);
    const kw = ctx.measureText(k).width;
    let vw = 0;
    if (v) {
      ctx.font = font(fontSize, 700);
      vw = ctx.measureText(" " + v).width;
    }
    const pw = Math.min(maxW, Math.ceil(kw + vw + padX * 2));
    if (cx > x && cx + pw > x + maxW) {
      if (rows >= maxRows) break;
      cx = x;
      cy += pillH + gapY;
      rows += 1;
    }
    fillRoundRect(ctx, cx, cy, pw, pillH, pillH / 2, bg, border, 1);
    ctx.font = font(fontSize, isPair ? 500 : 600);
    ctx.fillStyle = color;
    ctx.fillText(k, cx + padX, cy + pillH / 2 + 0.5);
    if (v) {
      ctx.font = font(fontSize, 700);
      ctx.fillStyle = strongColor || color;
      ctx.fillText(" " + v, cx + padX + kw, cy + pillH / 2 + 0.5);
    }
    cx += pw + gapX;
  }
  return rows * pillH + (rows - 1) * gapY;
}

function buildPersonaTags(sd, zh) {
  const couple = sd.couple || {};
  const lifestyle = sd.lifestyle || {};
  const spending = sd.spending || {};
  const wanted = sd.wanted || {};
  const ch = sd.characters || {};
  const jason = ch.jason || {};
  const lucia = ch.lucia || {};
  const spendTotal = Number(spending.total || 0);
  const tags = [];
  if (Number(couple.holding_hands_sec || 0) >= 60) tags.push(zh ? "牵手狂魔" : "Hand-in-Hand");
  if (Number(lifestyle.zombix || 0) >= 10) tags.push(zh ? "僵立停续命派" : "Zombix Regular");
  if (Number(spending.vehicles || 0) >= Math.max(5000, spendTotal * 0.35)) tags.push(zh ? "载具烧钱党" : "Gearhead");
  if (Number(spending.appearance || 0) >= Math.max(3000, spendTotal * 0.25)) tags.push(zh ? "罪城潮人" : "Style Icon");
  if (Number(lifestyle.shots_fired || 0) >= 500 || Number(spending.weapons || 0) >= Math.max(4000, spendTotal * 0.25)) {
    tags.push(zh ? "火力压制者" : "Heavy Firepower");
  }
  if (Number(jason.workouts || 0) + Number(lucia.workouts || 0) >= 5) tags.push(zh ? "铁馆常客" : "Gym Rat");
  if (Number(wanted.times_wanted || 0) >= 10 && Number(wanted.busted || 0) === 0) tags.push(zh ? "零被捕幽灵" : "Untouchable");
  return tags.slice(0, 5);
}

function resolveBond(sd, zh) {
  const rel = sd.characters?.relationship || {};
  const schemaVer = Number(sd.schema_ver || 0);
  const score = Number(rel.score || 0);
  const rawLv = Number(rel.level || 0);
  const norm = schemaVer < 9 && rawLv <= 3 && (score >= 100 || rawLv >= 0) ? Math.min(4, rawLv + 1) : rawLv;
  const lv = Math.max(1, Math.min(4, norm || 1));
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
  return { lv, score, tiers, current: tiers[lv - 1] || tiers[0] };
}

function formatToday() {
  const d = new Date();
  const y = d.getFullYear();
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${y}-${m}-${day}`;
}

async function renderDuoCard(opts) {
  const { progressData, saveDetail: sd, activeSave, theme, hideMoney, zh, playerName } = opts;
  const pal = PALETTES[theme] || PALETTES.dusk;
  const g = progressData?.game || {};
  const ov = progressData?.overview || {};
  const ch = sd.characters || {};
  const jason = ch.jason || {};
  const lucia = ch.lucia || {};
  const couple = sd.couple || {};
  const favorites = sd.favorites || {};
  const lifestyle = sd.lifestyle || {};
  const spending = sd.spending || {};
  const wanted = sd.wanted || {};
  const comp = sd.compendium_summary?.total ? sd.compendium_summary : ov.compendium || null;
  const chal = sd.challenges?.total > 0 ? sd.challenges : ov.challenges || null;
  const trSum = ov.trophies || progressData?.trophy_summary || null;

  const overallPct = sd.completion?.overall_pct ?? ov.overall_completion_pct ?? activeSave?.completion_pct ?? null;
  const storyPct = ov.story_pct ?? activeSave?.completion_pct ?? overallPct;
  const bond = resolveBond(sd, zh);
  const personaTags = buildPersonaTags(sd, zh);

  const favVisual = [
    ["weapon", zh ? "最爱武器" : "Favorite Weapon", favorites.weapon, true],
    ["land", zh ? "陆上载具" : "Land Vehicle", favorites.land || favorites.vehicle, false],
    ["water", zh ? "水上载具" : "Water Vehicle", favorites.water, false],
    ["air", zh ? "飞行载具" : "Air Vehicle", favorites.air, false],
  ].filter(([, , item]) => item && item.name);

  const favText = [
    [zh ? "电台" : "Radio", favorites.radio?.name],
    [zh ? "锻炼" : "Exercise", favorites.exercise?.name],
    [zh ? "食物" : "Food", favorites.food?.name],
    [zh ? "饮品" : "Drink", favorites.drink?.name],
    [zh ? "酒类" : "Alcohol", favorites.alcohol?.name],
  ].filter(([, v]) => Boolean(v));

  const hasFavSection = favVisual.length > 0 || favText.length > 0;
  const spendTotal = Number(spending.total || 0);
  const lifeChips = [
    [zh ? "僵立停" : "Zombix", lifestyle.zombix],
    [zh ? "肾上腺素" : "Adrenaline", lifestyle.adrenaline],
    [zh ? "防弹衣" : "Armor", lifestyle.armor],
    [zh ? "食物" : "Food", lifestyle.food],
    [zh ? "饮品" : "Drink", lifestyle.drink],
    [zh ? "酒类" : "Alcohol", lifestyle.alcohol],
    [zh ? "香烟" : "Cigarettes", lifestyle.cigarettes],
    [zh ? "雪茄" : "Cigars", lifestyle.cigars],
  ].filter(([, v]) => Number(v || 0) > 0);
  const hasLifeWanted =
    spendTotal > 0 ||
    lifeChips.length > 0 ||
    personaTags.length > 0 ||
    Number(wanted.times_wanted || 0) > 0;

  // Preload all images in parallel
  const heroUrl = g.hero_url || g.icon_url || "";
  const [heroImg, jasonImg, luciaImg, ...favImgs] = await Promise.all([
    loadImage(heroUrl),
    loadImage(jason.avatar_url),
    loadImage(lucia.avatar_url),
    ...favVisual.map(([, , item]) => loadImage(item.image_url)),
  ]);

  const W = 1080;
  const PAD = 44;
  const INNER = W - PAD * 2;
  // Compute exact dynamic height so there is zero dead space
  let totalH = 44; // top margin
  totalH += 330 + 22; // Hero
  totalH += 112 + 22; // KPI strip
  totalH += 238 + 22; // Dual char row
  totalH += 238 + 22; // Bond card
  if (hasFavSection) {
    const vRows = favVisual.length > 0 ? Math.ceil(favVisual.length / 2) : 0;
    totalH += 44 + vRows * 92 + (vRows > 1 ? (vRows - 1) * 14 : 0) + (favText.length ? 54 : 0) + 24;
  }
  if (hasLifeWanted) {
    totalH += 276 + 22;
  }
  totalH += 72; // Footer

  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = totalH;
  const ctx = canvas.getContext("2d");

  drawBackground(ctx, W, totalH, pal);

  let y = 44;

  // 1. Hero artwork stage
  const heroH = 330;
  fillRoundRect(ctx, PAD, y, INNER, heroH, 22, "#130d1d", pal.borderHi, 1.5);
  if (heroImg) {
    drawImageCover(ctx, heroImg, PAD, y, INNER, heroH, 22, 0.22);
  }
  ctx.save();
  roundRectPath(ctx, PAD, y, INNER, heroH, 22);
  ctx.clip();
  const hScrim = ctx.createLinearGradient(0, y, 0, y + heroH);
  hScrim.addColorStop(0, pal.scrimTop);
  hScrim.addColorStop(0.5, "rgba(18, 10, 28, 0.45)");
  hScrim.addColorStop(1, pal.scrimBot);
  ctx.fillStyle = hScrim;
  ctx.fillRect(PAD, y, INNER, heroH);

  // Top hero badges
  fillRoundRect(ctx, PAD + 26, y + 24, 224, 34, 17, "rgba(22, 13, 34, 0.68)", "rgba(255, 224, 238, 0.22)", 1);
  ctx.font = font(14, 700);
  ctx.fillStyle = "#f9e8f4";
  ctx.textBaseline = "middle";
  ctx.fillText("PLAYVAULT · PS5 DOSSIER", PAD + 44, y + 41);

  if (playerName) {
    ctx.font = font(15, 600);
    const tagTxt = `${playerName} · ${formatToday()}`;
    const tw = ctx.measureText(tagTxt).width + 30;
    fillRoundRect(ctx, PAD + INNER - 26 - tw, y + 24, tw, 34, 17, "rgba(22, 13, 34, 0.62)", "rgba(255, 224, 238, 0.18)", 1);
    ctx.fillStyle = "rgba(253, 246, 251, 0.88)";
    ctx.fillText(tagTxt, PAD + INNER - 26 - tw + 15, y + 41);
  }

  // Hero bottom-left title + meta
  ctx.textBaseline = "alphabetic";
  ctx.font = font(42, 800);
  ctx.fillStyle = "#ffffff";
  ctx.fillText(g.name || "Grand Theft Auto VI", PAD + 28, y + heroH - 58);

  const metaItems = [];
  const playSec = g.playtime_seconds || g.playtime_sec || 0;
  if (playSec) metaItems.push(fmtPlaytimeHours(playSec, zh));
  if (activeSave?.title) metaItems.push(activeSave.title);
  if (sd.game_clock?.year) {
    const gc = sd.game_clock;
    metaItems.push(
      `${gc.year}/${String(gc.month).padStart(2, "0")}/${String(gc.day).padStart(2, "0")} ${String(gc.hour).padStart(2, "0")}:${String(gc.minute).padStart(2, "0")}`
    );
  }
  if (sd.career?.fog_regions) {
    metaItems.push(zh ? `探索 ${sd.career.fog_regions} 区域` : `${sd.career.fog_regions} regions`);
  }
  ctx.font = font(17, 500);
  ctx.fillStyle = "rgba(244, 232, 242, 0.84)";
  ctx.fillText(metaItems.join("  ·  "), PAD + 28, y + heroH - 26);

  // Hero bottom-right giant story pct
  if (storyPct !== null && storyPct !== undefined) {
    const pctText = fmtPct(storyPct);
    const pGrad = ctx.createLinearGradient(PAD + INNER - 220, y + heroH - 110, PAD + INNER - 28, y + heroH - 40);
    pGrad.addColorStop(0, "#ff6aa5");
    pGrad.addColorStop(1, "#ff9e58");
    ctx.font = font(56, 800);
    ctx.fillStyle = pGrad;
    ctx.textAlign = "right";
    ctx.fillText(pctText, PAD + INNER - 28, y + heroH - 52);
    ctx.font = font(16, 600);
    ctx.fillStyle = "rgba(244, 232, 242, 0.78)";
    ctx.fillText(zh ? "主线进度" : "Story Progress", PAD + INNER - 28, y + heroH - 26);
    ctx.textAlign = "left";
  }
  ctx.restore();
  y += heroH + 22;

  // 2. 4-Column KPI Strip
  const kpiH = 112;
  fillRoundRect(ctx, PAD, y, INNER, kpiH, 16, pal.card, pal.border, 1);
  const kpis = [
    {
      label: zh ? "总完成度" : "Overall",
      val: fmtPct(overallPct),
      sub: "",
      pct: Number(overallPct) || 0,
      color: pal.rose,
    },
    {
      label: zh ? "图鉴发现" : "Compendium",
      val: comp ? `${comp.discovered}` : "—",
      sub: comp ? `/ ${comp.total}` : "",
      pct: comp?.pct || 0,
      color: pal.teal,
    },
    {
      label: zh ? "游戏内挑战" : "Challenges",
      val: chal ? `${chal.completed}` : "—",
      sub: chal ? `/ ${chal.total}` : "",
      pct: chal?.pct || 0,
      color: pal.amber,
    },
    {
      label: zh ? "已解锁奖杯" : "Trophies",
      val: trSum ? `${trSum.earned_count}` : "—",
      sub: trSum ? `/ ${trSum.total_count}` : "",
      pct: trSum?.progress_pct || 0,
      color: pal.coral,
    },
  ];
  const colW = INNER / 4;
  kpis.forEach((k, idx) => {
    const cx = PAD + idx * colW;
    if (idx > 0) {
      ctx.strokeStyle = pal.border;
      ctx.lineWidth = 1;
      ctx.beginPath();
      ctx.moveTo(cx, y + 18);
      ctx.lineTo(cx, y + kpiH - 18);
      ctx.stroke();
    }
    ctx.textBaseline = "alphabetic";
    ctx.font = font(15, 600);
    ctx.fillStyle = pal.inkMuted;
    ctx.fillText(k.label, cx + 22, y + 34);

    ctx.textAlign = "right";
    ctx.fillText(`${Math.round(k.pct)}%`, cx + colW - 22, y + 34);
    ctx.textAlign = "left";

    ctx.font = font(30, 800);
    ctx.fillStyle = pal.ink;
    ctx.fillText(k.val, cx + 22, y + 74);
    if (k.sub) {
      const vw = ctx.measureText(k.val).width;
      ctx.font = font(18, 600);
      ctx.fillStyle = pal.inkMuted;
      ctx.fillText(" " + k.sub, cx + 22 + vw, y + 74);
    }

    const bx = cx + 22;
    const bw = colW - 44;
    fillRoundRect(ctx, bx, y + 88, bw, 5, 2.5, pal.track);
    if (k.pct > 0) {
      fillRoundRect(ctx, bx, y + 88, Math.max(8, (bw * Math.min(100, k.pct)) / 100), 5, 2.5, k.color);
    }
  });
  y += kpiH + 22;

  // 3. Dual Protagonists Side-by-Side
  const charH = 238;
  const halfW = (INNER - 18) / 2;
  const drawMiniChar = (x, title, c, img, accent) => {
    fillRoundRect(ctx, x, y, halfW, charH, 18, pal.card, pal.border, 1);
    // Top subtle accent glow
    const ag = ctx.createLinearGradient(x, y, x + halfW, y + 90);
    ag.addColorStop(0, accent === pal.teal ? pal.tealSoft : pal.roseSoft);
    ag.addColorStop(1, "rgba(0,0,0,0)");
    fillRoundRect(ctx, x + 1, y + 1, halfW - 2, 100, 17, ag);

    // Avatar
    const av = 68;
    fillRoundRect(ctx, x + 22, y + 22, av, av, 14, pal.card2, accent, 1.5);
    if (img) drawImageCover(ctx, img, x + 22, y + 22, av, av, 14, 0.16);

    ctx.textBaseline = "alphabetic";
    ctx.font = font(24, 800);
    ctx.fillStyle = pal.ink;
    ctx.fillText(title, x + 106, y + 52);

    ctx.font = font(15, 500);
    ctx.fillStyle = pal.inkMuted;
    const subParts = [];
    if (c.playtime_sec) subParts.push(fmtTimer(c.playtime_sec, zh));
    if (c.health_state) subParts.push(c.health_state === "Healthy" && zh ? "健康" : c.health_state);
    ctx.fillText(subParts.join(" · ") || (zh ? "主角档案" : "Protagonist"), x + 106, y + 78);

    // Right cash
    ctx.textAlign = "right";
    ctx.font = font(13, 600);
    ctx.fillStyle = pal.inkMuted;
    ctx.fillText(zh ? "当前资产" : "Cash", x + halfW - 22, y + 42);
    ctx.font = font(26, 800);
    ctx.fillStyle = accent;
    ctx.fillText(fmtMoney(c.money, hideMoney), x + halfW - 22, y + 74);
    ctx.textAlign = "left";

    // RPG row
    const rpgY = y + 108;
    const rpgItems = [
      [zh ? "力量" : "STR", `Lv.${c.strength_lv || 1}`],
      [zh ? "有氧" : "CRD", `Lv.${c.cardio_lv || 1}`],
      [zh ? "专注" : "FOC", `Lv.${c.focus_lv || 1}`],
    ];
    if (c.workouts) rpgItems.push([zh ? "健身" : "Gym", `${c.workouts}`]);
    drawPillFlow(ctx, rpgItems, x + 22, rpgY, halfW - 44, {
      fontSize: 14,
      padX: 10,
      pillH: 28,
      gapX: 8,
      gapY: 6,
      bg: pal.card2,
      border: pal.border,
      color: pal.inkDim,
      strongColor: pal.ink,
      maxRows: 1,
    });

    // Divider
    ctx.strokeStyle = pal.border;
    ctx.beginPath();
    ctx.moveTo(x + 22, y + 150);
    ctx.lineTo(x + halfW - 22, y + 150);
    ctx.stroke();

    // 4-stat grid
    const stats = [
      [zh ? "击杀" : "Kills", Number(c.kills || 0).toLocaleString()],
      [zh ? "爆头率" : "Headshot", c.kills ? fmtPct(c.headshot_pct) : "—"],
      [zh ? "生涯收入" : "Earned", fmtMoney(c.earned, hideMoney)],
      [zh ? "生涯花费" : "Spent", c.spent ? fmtMoney(c.spent, hideMoney) : "—"],
    ];
    const sw = (halfW - 44) / 4;
    stats.forEach(([k, v], i) => {
      const sx = x + 22 + i * sw;
      ctx.font = font(13, 600);
      ctx.fillStyle = pal.inkMuted;
      ctx.fillText(k, sx, y + 180);
      ctx.font = font(19, 800);
      ctx.fillStyle = pal.ink;
      ctx.fillText(ellipsize(ctx, v, sw - 6), sx, y + 210);
    });
  };

  drawMiniChar(PAD, zh ? "杰森·杜瓦" : "Jason Duval", jason, jasonImg, pal.teal);
  drawMiniChar(PAD + halfW + 18, zh ? "露西娅·卡米诺斯" : "Lucia Caminos", lucia, luciaImg, pal.rose);
  y += charH + 22;

  // 4. Bond & Couple Progress Card
  const bondH = 238;
  fillRoundRect(ctx, PAD, y, INNER, bondH, 18, pal.card, pal.borderHi, 1.2);
  ctx.textBaseline = "alphabetic";
  ctx.font = font(14, 600);
  ctx.fillStyle = pal.inkMuted;
  ctx.fillText(zh ? "杰森 & 露西娅 · 羁绊" : "Jason & Lucia · Relationship", PAD + 26, y + 34);

  ctx.font = font(26, 800);
  ctx.fillStyle = pal.ink;
  ctx.fillText(bond.current.name, PAD + 26, y + 66);

  ctx.textAlign = "right";
  ctx.font = font(20, 800);
  ctx.fillStyle = pal.rose;
  ctx.fillText(`Lv.${bond.lv} / 4 · ${bond.score}/100`, PAD + INNER - 26, y + 62);
  ctx.textAlign = "left";

  // 4-tier bar
  const segGap = 10;
  const segW = (INNER - 52 - segGap * 3) / 4;
  bond.tiers.forEach((tr, i) => {
    const sx = PAD + 26 + i * (segW + segGap);
    let fill = pal.track;
    if (tr.lv < bond.lv) fill = pal.teal;
    else if (tr.lv === bond.lv) {
      const gBar = ctx.createLinearGradient(sx, 0, sx + segW, 0);
      gBar.addColorStop(0, pal.rose);
      gBar.addColorStop(1, pal.coral);
      fill = gBar;
    }
    fillRoundRect(ctx, sx, y + 84, segW, 7, 3.5, fill);
    ctx.font = font(13, tr.lv === bond.lv ? 700 : 500);
    ctx.fillStyle = tr.lv === bond.lv ? pal.ink : pal.inkMuted;
    ctx.fillText(`Lv.${tr.lv} ${tr.short}`, sx, y + 110);
  });

  // Playtime split bar
  const jSec = Number(couple.jason_time_sec || jason.playtime_sec || 0);
  const lSec = Number(couple.lucia_time_sec || lucia.playtime_sec || 0);
  const splitTot = jSec + lSec;
  const jPct = splitTot > 0 ? Math.round((jSec / splitTot) * 100) : 50;
  ctx.font = font(15, 600);
  ctx.fillStyle = pal.inkDim;
  ctx.fillText(
    `${zh ? "杰森" : "Jason"} ${jPct}% · ${fmtTimer(jSec, zh)}`,
    PAD + 26,
    y + 144
  );
  ctx.textAlign = "right";
  ctx.fillText(
    `${zh ? "露西娅" : "Lucia"} ${100 - jPct}% · ${fmtTimer(lSec, zh)}`,
    PAD + INNER - 26,
    y + 144
  );
  ctx.textAlign = "left";
  fillRoundRect(ctx, PAD + 26, y + 154, INNER - 52, 8, 4, pal.rose);
  fillRoundRect(ctx, PAD + 26, y + 154, Math.max(12, ((INNER - 52) * jPct) / 100), 8, 4, pal.teal);

  // Couple chips
  const coupleChips = [
    couple.holding_hands_sec ? [zh ? "牵手时长" : "Holding Hands", fmtTimer(couple.holding_hands_sec, zh)] : null,
    couple.together_time_sec ? [zh ? "共同游玩" : "Together", fmtTimer(couple.together_time_sec, zh)] : null,
    couple.joint_robberies ? [zh ? "共同抢劫" : "Joint Robberies", `${couple.joint_robberies} ${zh ? "次" : "×"}`] : null,
    couple.joint_gang_ops ? [zh ? "共同袭点" : "Joint Raids", `${couple.joint_gang_ops} ${zh ? "次" : "×"}`] : null,
  ].filter(Boolean);
  if (coupleChips.length) {
    drawPillFlow(ctx, coupleChips, PAD + 26, y + 180, INNER - 52, {
      fontSize: 16,
      padX: 14,
      pillH: 36,
      gapX: 10,
      gapY: 8,
      bg: pal.card2,
      border: pal.border,
      color: pal.inkDim,
      strongColor: pal.ink,
      maxRows: 1,
    });
  }
  y += bondH + 22;

  // 5. My Favorites Visual Grid
  if (hasFavSection) {
    ctx.textBaseline = "alphabetic";
    ctx.font = font(20, 800);
    ctx.fillStyle = pal.ink;
    ctx.fillText(zh ? "我的最爱" : "My Favorites", PAD + 4, y + 24);
    y += 42;

    const favColW = (INNER - 16) / 2;
    const favCardH = 92;
    favVisual.forEach(([, label, item, isWep], i) => {
      const col = i % 2;
      const row = Math.floor(i / 2);
      const fx = PAD + col * (favColW + 16);
      const fy = y + row * (favCardH + 14);
      fillRoundRect(ctx, fx, fy, favColW, favCardH, 16, pal.card, pal.border, 1);

      const tw = 114;
      const th = 68;
      fillRoundRect(ctx, fx + 12, fy + 12, tw, th, 10, pal.thumbBg);
      const img = favImgs[i];
      if (img) {
        if (isWep) drawImageContain(ctx, img, fx + 12, fy + 12, tw, th, 10, 6);
        else drawImageCover(ctx, img, fx + 12, fy + 12, tw, th, 10, 0.5);
      }
      ctx.textBaseline = "alphabetic";
      ctx.font = font(14, 600);
      ctx.fillStyle = pal.inkMuted;
      ctx.fillText(label, fx + 142, fy + 38);
      ctx.font = font(20, 700);
      ctx.fillStyle = pal.ink;
      ctx.fillText(ellipsize(ctx, item.name, favColW - 158), fx + 142, fy + 68);
    });
    if (favVisual.length) {
      const vRows = Math.ceil(favVisual.length / 2);
      y += vRows * favCardH + (vRows - 1) * 14 + 14;
    }
    if (favText.length) {
      drawPillFlow(ctx, favText, PAD, y, INNER, {
        fontSize: 15,
        padX: 14,
        pillH: 36,
        gapX: 10,
        gapY: 8,
        bg: pal.card,
        border: pal.border,
        color: pal.inkMuted,
        strongColor: pal.ink,
        maxRows: 1,
      });
      y += 50;
    }
    y += 12;
  }

  // 6. Lifestyle + Wanted 2-Column Fun Cards
  if (hasLifeWanted) {
    const funH = 276;
    const fColW = (INNER - 18) / 2;

    // Left: Leonida Lifestyle
    fillRoundRect(ctx, PAD, y, fColW, funH, 18, pal.card, pal.border, 1);
    ctx.textBaseline = "alphabetic";
    ctx.font = font(20, 800);
    ctx.fillStyle = pal.ink;
    ctx.fillText(zh ? "雷奥奈达生活志" : "Leonida Lifestyle", PAD + 22, y + 36);
    if (spendTotal > 0 && !hideMoney) {
      ctx.textAlign = "right";
      ctx.font = font(14, 600);
      ctx.fillStyle = pal.inkMuted;
      ctx.fillText(`${zh ? "已追踪消费" : "Spend"} ${fmtMoney(spendTotal)}`, PAD + fColW - 22, y + 36);
      ctx.textAlign = "left";
    }

    let ly = y + 54;
    if (personaTags.length) {
      const ph = drawPillFlow(ctx, personaTags, PAD + 22, ly, fColW - 44, {
        fontSize: 14,
        padX: 12,
        pillH: 30,
        gapX: 8,
        gapY: 8,
        bg: pal.roseSoft,
        border: null,
        color: pal.rose,
        maxRows: 1,
      });
      ly += ph + 16;
    }

    const spendSegs = [
      { label: zh ? "载具" : "Vehicles", val: Number(spending.vehicles || 0), color: pal.teal },
      { label: zh ? "武器" : "Weapons", val: Number(spending.weapons || 0), color: pal.rose },
      { label: zh ? "外观" : "Style", val: Number(spending.appearance || 0), color: pal.amber },
      { label: zh ? "零售" : "Retail", val: Number(spending.food_retail || 0), color: pal.violet },
      { label: zh ? "服务" : "Services", val: Number(spending.services || 0), color: pal.sky },
    ].filter((s) => s.val > 0);

    if (spendTotal > 0 && spendSegs.length) {
      const barW = fColW - 44;
      let bx = PAD + 22;
      spendSegs.forEach((seg, idx) => {
        const sw = Math.max(8, ((barW - (spendSegs.length - 1) * 3) * seg.val) / spendTotal);
        fillRoundRect(ctx, bx, ly, idx === spendSegs.length - 1 ? Math.max(8, PAD + 22 + barW - bx) : sw, 9, 4.5, seg.color);
        bx += sw + 3;
      });
      ly += 24;
      ctx.font = font(13, 600);
      ctx.textBaseline = "alphabetic";
      let legX = PAD + 22;
      let legY = ly + 6;
      spendSegs.forEach((seg) => {
        const txt = hideMoney ? seg.label : `${seg.label} ${fmtMoney(seg.val)}`;
        const itemW = ctx.measureText(txt).width + 24;
        if (legX > PAD + 22 && legX + itemW > PAD + fColW - 22) {
          legX = PAD + 22;
          legY += 22;
        }
        ctx.fillStyle = seg.color;
        ctx.beginPath();
        ctx.arc(legX + 4, legY - 4, 4, 0, Math.PI * 2);
        ctx.fill();
        ctx.fillStyle = pal.inkDim;
        ctx.fillText(txt, legX + 13, legY);
        legX += itemW;
      });
      ly = legY + 18;
    }

    if (lifeChips.length) {
      drawPillFlow(ctx, lifeChips.slice(0, 6), PAD + 22, ly, fColW - 44, {
        fontSize: 13,
        padX: 10,
        pillH: 28,
        gapX: 7,
        gapY: 7,
        bg: pal.card2,
        border: null,
        color: pal.inkMuted,
        strongColor: pal.ink,
        maxRows: 2,
      });
    }

    // Right: Wanted & Survival Highlights
    const rx = PAD + fColW + 18;
    fillRoundRect(ctx, rx, y, fColW, funH, 18, pal.card, pal.border, 1);
    ctx.textBaseline = "alphabetic";
    ctx.font = font(20, 800);
    ctx.fillStyle = pal.ink;
    ctx.fillText(zh ? "通缉与生存高光" : "Wanted & Survival", rx + 22, y + 36);

    if (wanted.max_star_evaded) {
      const badge = zh ? `最高逃脱 ${wanted.max_star_evaded}★` : `Max ${wanted.max_star_evaded}★`;
      ctx.font = font(14, 700);
      const bw = ctx.measureText(badge).width + 22;
      fillRoundRect(ctx, rx + fColW - 22 - bw, y + 16, bw, 28, 14, pal.amberSoft);
      ctx.fillStyle = pal.amber;
      ctx.textBaseline = "middle";
      ctx.fillText(badge, rx + fColW - 22 - bw + 11, y + 30);
    }

    const wTiles = [
      [zh ? "累计被通缉" : "Times Wanted", `${Number(wanted.times_wanted || 0).toLocaleString()} ${zh ? "次" : "×"}`],
      [zh ? "最长逃脱耗时" : "Longest Chase", fmtTimer(wanted.longest_chase_sec, zh)],
      [zh ? "逃脱 / 累计星数" : "Stars Evaded", `${Number(wanted.stars_evaded || 0)} / ${Number(wanted.stars_gained || 0)}`],
      [
        zh ? "被捕 · 阵亡" : "Busted · Deaths",
        `${Number(wanted.busted || 0)} · ${Number(sd.career?.deaths || 0)}`,
      ],
    ];
    const tileW = (fColW - 56) / 2;
    const tileH = 92;
    wTiles.forEach(([k, v], i) => {
      const tx = rx + 22 + (i % 2) * (tileW + 12);
      const ty = y + 60 + Math.floor(i / 2) * (tileH + 12);
      fillRoundRect(ctx, tx, ty, tileW, tileH, 14, pal.card2);
      ctx.textBaseline = "alphabetic";
      ctx.font = font(14, 600);
      ctx.fillStyle = pal.inkMuted;
      ctx.fillText(k, tx + 16, ty + 32);
      ctx.font = font(24, 800);
      ctx.fillStyle = pal.ink;
      ctx.fillText(ellipsize(ctx, v, tileW - 32), tx + 16, ty + 68);
    });

    y += funH + 22;
  }

  // 7. Editorial Footer
  ctx.strokeStyle = pal.border;
  ctx.lineWidth = 1;
  ctx.beginPath();
  ctx.moveTo(PAD, y + 6);
  ctx.lineTo(PAD + INNER, y + 6);
  ctx.stroke();

  ctx.textBaseline = "alphabetic";
  ctx.font = font(15, 700);
  ctx.fillStyle = pal.inkDim;
  ctx.fillText("PlayVault · PS5 Personal Hub", PAD, y + 40);

  ctx.textAlign = "right";
  ctx.font = font(14, 500);
  ctx.fillStyle = pal.inkMuted;
  ctx.fillText(`${g.title_id || "PPSA38500"} · ${formatToday()}`, PAD + INNER, y + 40);
  ctx.textAlign = "left";

  return canvas;
}

async function renderSoloCard(opts) {
  const { progressData, saveDetail: sd, mode, theme, hideMoney, zh, playerName } = opts;
  const pal = PALETTES[theme] || PALETTES.dusk;
  const isJason = mode === "jason";
  const c = isJason ? sd.characters?.jason || {} : sd.characters?.lucia || {};
  const couple = sd.couple || {};
  const bond = resolveBond(sd, zh);
  const accent = isJason ? pal.teal : pal.rose;

  const [portraitImg, wepImg, vehImg] = await Promise.all([
    loadImage(c.avatar_url),
    loadImage(c.favorite_weapon?.image_url),
    loadImage(c.favorite_vehicle?.image_url),
  ]);

  const W = 1440;
  const H = 860;
  const PAD = 48;
  const canvas = document.createElement("canvas");
  canvas.width = W;
  canvas.height = H;
  const ctx = canvas.getContext("2d");

  drawBackground(ctx, W, H, pal);

  // Outer cinema frame
  fillRoundRect(ctx, PAD, PAD, W - PAD * 2, H - PAD * 2, 26, pal.card, pal.borderHi, 1.5);

  // Left full portrait panel
  const px = PAD + 28;
  const py = PAD + 28;
  const pw = 420;
  const ph = H - PAD * 2 - 56;
  fillRoundRect(ctx, px, py, pw, ph, 18, pal.card2, accent, 1.5);
  if (portraitImg) {
    drawImageCover(ctx, portraitImg, px, py, pw, ph, 18, 0.14);
  }
  ctx.save();
  roundRectPath(ctx, px, py, pw, ph, 18);
  ctx.clip();
  const pScrim = ctx.createLinearGradient(0, py + ph - 200, 0, py + ph);
  pScrim.addColorStop(0, "rgba(18, 10, 28, 0)");
  pScrim.addColorStop(1, "rgba(18, 10, 28, 0.92)");
  ctx.fillStyle = pScrim;
  ctx.fillRect(px, py + ph - 200, pw, 200);

  ctx.textBaseline = "alphabetic";
  ctx.font = font(15, 600);
  ctx.fillStyle = "rgba(244, 232, 242, 0.78)";
  ctx.fillText(zh ? "当前持有" : "Current Cash", px + 24, py + ph - 66);
  ctx.font = font(34, 800);
  ctx.fillStyle = "#ffffff";
  ctx.fillText(fmtMoney(c.money, hideMoney), px + 24, py + ph - 26);

  ctx.textAlign = "right";
  ctx.font = font(14, 600);
  ctx.fillStyle = "rgba(244, 232, 242, 0.78)";
  ctx.fillText(zh ? "游玩时长" : "Playtime", px + pw - 24, py + ph - 54);
  ctx.font = font(20, 700);
  ctx.fillStyle = accent;
  ctx.fillText(fmtTimer(c.playtime_sec, zh), px + pw - 24, py + ph - 26);
  ctx.textAlign = "left";
  ctx.restore();

  // Right dossier sheet
  const sx = px + pw + 40;
  const sw = W - PAD - 28 - sx;
  let sy = py + 12;

  ctx.textBaseline = "alphabetic";
  ctx.font = font(13, 700);
  ctx.fillStyle = pal.rose;
  ctx.fillText("GRAND THEFT AUTO VI  ·  PROTAGONIST DOSSIER", sx, sy + 14);

  ctx.textAlign = "right";
  ctx.font = font(14, 600);
  ctx.fillStyle = pal.inkMuted;
  ctx.fillText(
    playerName ? `${playerName} · PlayVault` : "PlayVault · PS5 Hub",
    sx + sw,
    sy + 14
  );
  ctx.textAlign = "left";

  sy += 56;
  ctx.font = font(42, 800);
  ctx.fillStyle = pal.ink;
  const fullName = isJason
    ? zh ? "杰森·杜瓦" : "Jason Duval"
    : zh ? "露西娅·卡米诺斯" : "Lucia Caminos";
  const enSub = isJason ? "JASON DUVAL" : "LUCIA CAMINOS";
  ctx.fillText(fullName, sx, sy);
  if (zh) {
    const nw = ctx.measureText(fullName).width;
    ctx.font = font(16, 700);
    ctx.fillStyle = pal.inkMuted;
    ctx.fillText("  " + enSub, sx + nw, sy - 4);
  }

  // Official 1px rose-pink divider hairline
  sy += 18;
  const rLine = ctx.createLinearGradient(sx, 0, sx + sw, 0);
  rLine.addColorStop(0, pal.rose);
  rLine.addColorStop(1, "rgba(232, 118, 164, 0.08)");
  ctx.fillStyle = rLine;
  ctx.fillRect(sx, sy, sw, 2);
  sy += 20;

  // RPG Fitness Pills + Health State + Bond badge
  const rpgPills = [
    [zh ? "力量" : "Strength", `Lv.${c.strength_lv || 1}/4`],
    [zh ? "有氧" : "Cardio", `Lv.${c.cardio_lv || 1}/4`],
    [zh ? "专注" : "Focus", `Lv.${c.focus_lv || 1}/4`],
  ];
  if (c.workouts) rpgPills.push([zh ? "健身完成" : "Workouts", `${c.workouts}`]);
  if (c.health_state) {
    rpgPills.push([zh ? "状态" : "Health", c.health_state === "Healthy" && zh ? "健康" : c.health_state]);
  }
  rpgPills.push([zh ? "羁绊" : "Bond", `Lv.${bond.lv} ${bond.current.short}`]);

  const pillH = drawPillFlow(ctx, rpgPills, sx, sy, sw, {
    fontSize: 15,
    padX: 13,
    pillH: 34,
    gapX: 9,
    gapY: 8,
    bg: pal.card2,
    border: pal.border,
    color: pal.inkDim,
    strongColor: pal.ink,
    maxRows: 1,
  });
  sy += pillH + 22;

  // 2-Column hairline attribute table
  const rows = [
    [zh ? "总资产" : "Total Cash", fmtMoney(c.money, hideMoney)],
    [zh ? "游玩时长" : "Playtime", fmtTimer(c.playtime_sec, zh)],
    [zh ? "银行存款" : "Bank", fmtMoney(c.bank, hideMoney)],
    [zh ? "随身现金" : "Cash on Hand", fmtMoney(Math.max(0, Number(c.money || 0) - Number(c.bank || 0)), hideMoney)],
    [zh ? "生涯收入" : "Total Earned", fmtMoney(c.earned, hideMoney)],
    [zh ? "生涯花费" : "Total Spent", c.spent ? fmtMoney(c.spent, hideMoney) : "—"],
    [zh ? "击杀数" : "Kills", Number(c.kills || 0).toLocaleString()],
    [zh ? "爆头 / 率" : "Headshots", c.kills ? `${Number(c.headshots || 0).toLocaleString()} (${fmtPct(c.headshot_pct)})` : "0"],
    [zh ? "最远击杀" : "Furthest Kill", c.furthest_kill_m ? `${c.furthest_kill_m} m` : "—"],
    [zh ? "阵亡次数" : "Deaths", Number(c.deaths || 0).toLocaleString()],
    [
      zh ? "参与抢劫" : "Robberies",
      c.clean_robberies
        ? `${Number(c.robberies || 0)} (${zh ? "完美" : "clean"} ${c.clean_robberies})`
        : String(Number(c.robberies || 0)),
    ],
    [
      zh ? "通缉 / 最长逃脱" : "Wanted / Longest",
      c.wanted_times ? `${c.wanted_times} ${zh ? "次" : "×"} · ${fmtTimer(c.wanted_longest_sec, zh)}` : "—",
    ],
  ];

  const colGap = 34;
  const colWidth = (sw - colGap) / 2;
  const rowH = 50;
  rows.forEach(([k, v], i) => {
    const col = i % 2;
    const row = Math.floor(i / 2);
    const rx = sx + col * (colWidth + colGap);
    const ry = sy + row * rowH;

    ctx.textBaseline = "middle";
    ctx.font = font(16, 500);
    ctx.fillStyle = pal.inkMuted;
    ctx.fillText(k, rx, ry + rowH / 2);

    ctx.textAlign = "right";
    ctx.font = font(17, 700);
    ctx.fillStyle = pal.ink;
    ctx.fillText(v, rx + colWidth, ry + rowH / 2);
    ctx.textAlign = "left";

    ctx.strokeStyle = pal.border;
    ctx.lineWidth = 1;
    ctx.beginPath();
    ctx.moveTo(rx, ry + rowH);
    ctx.lineTo(rx + colWidth, ry + rowH);
    ctx.stroke();
  });

  sy += Math.ceil(rows.length / 2) * rowH + 26;

  // Bottom Favorites Row
  const favBoxes = [];
  if (c.favorite_weapon?.name) {
    favBoxes.push({ label: zh ? "最爱武器" : "Favorite Weapon", name: c.favorite_weapon.name, img: wepImg, isWep: true });
  }
  if (c.favorite_vehicle?.name) {
    favBoxes.push({ label: zh ? "最爱载具" : "Favorite Vehicle", name: c.favorite_vehicle.name, img: vehImg, isWep: false });
  }
  if (favBoxes.length < 2 && couple.holding_hands_sec) {
    favBoxes.push({
      label: zh ? "与搭档牵手时长" : "Holding Hands",
      name: `${fmtTimer(couple.holding_hands_sec, zh)} · ${bond.current.short}`,
      img: null,
      isWep: false,
    });
  }

  const fbW = favBoxes.length > 1 ? (sw - 18) / 2 : sw;
  const fbH = 98;
  favBoxes.slice(0, 2).forEach((fb, i) => {
    const fx = sx + i * (fbW + 18);
    fillRoundRect(ctx, fx, sy, fbW, fbH, 16, pal.card2, pal.border, 1);
    let textX = fx + 20;
    if (fb.img) {
      fillRoundRect(ctx, fx + 14, sy + 14, 114, 70, 10, pal.thumbBg);
      if (fb.isWep) drawImageContain(ctx, fb.img, fx + 14, sy + 14, 114, 70, 10, 6);
      else drawImageCover(ctx, fb.img, fx + 14, sy + 14, 114, 70, 10, 0.5);
      textX = fx + 144;
    }
    ctx.textBaseline = "alphabetic";
    ctx.font = font(14, 600);
    ctx.fillStyle = pal.inkMuted;
    ctx.fillText(fb.label, textX, sy + 40);
    ctx.font = font(18, 800);
    ctx.fillStyle = pal.ink;
    ctx.fillText(ellipsize(ctx, fb.name, fx + fbW - textX - 14), textX, sy + 72);
  });

  // Footer micro-stamp
  ctx.textBaseline = "alphabetic";
  ctx.font = font(13, 500);
  ctx.fillStyle = pal.inkMuted;
  ctx.fillText(
    `${progressData?.game?.title_id || "PPSA38500"} · ${formatToday()}`,
    sx,
    py + ph - 6
  );

  return canvas;
}

export async function renderGta6ShareCard(opts) {
  const mode = opts.mode || "duo";
  if (mode === "jason" || mode === "lucia") {
    return renderSoloCard(opts);
  }
  return renderDuoCard(opts);
}

export function canvasToBlob(canvas) {
  return new Promise((resolve, reject) => {
    canvas.toBlob((blob) => {
      if (blob) resolve(blob);
      else reject(new Error("Canvas export failed"));
    }, "image/png");
  });
}

export async function downloadShareCard(canvas, filename) {
  const blob = await canvasToBlob(canvas);
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1500);
}

export async function copyShareCardToClipboard(canvas) {
  if (!navigator.clipboard || typeof ClipboardItem === "undefined") {
    throw new Error("clipboard_unsupported");
  }
  const blob = await canvasToBlob(canvas);
  await navigator.clipboard.write([new ClipboardItem({ "image/png": blob })]);
}
