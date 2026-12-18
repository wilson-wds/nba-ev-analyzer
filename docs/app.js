/**
 * NBA 即時比分與運彩多莊家期望值（EV）分析儀 v2.0 — GitHub Pages 純前端獨立版
 * 直接由手機瀏覽器串接 ESPN 公開 CORS API 與選配 The Odds API（Bet365 / Pinnacle），
 * 並以本機 localStorage 提供離線快取降級，免後端伺服器即可 24 小時永久秒開。
 */

const CFG = {
  HOME_COURT: 2.0,
  DENVER_ALT: 0.8,
  B2B_HOME: -1.5,
  B2B_AWAY: -2.5,
  THREE_IN_FOUR: -1.0,
  REST_PER_DAY: 0.45,
  REST_CAP: 1.2,
  STREAK_PER_GAME: 0.18,
  STREAK_CAP: 1.0,
  SPLIT_WEIGHT: 4.0,
  SPLIT_CAP: 1.8,
  EDGE_ALERT: 2.0,
  KELLY_FRACTION: 0.25,
  LOGISTIC_SCALE: 7.0,
  TOTAL_LOGISTIC_SCALE: 10.0,
  DEFAULT_ODDS: 1.75,
  ESPN_SCOREBOARD: "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
  ESPN_STANDINGS: "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings",
  ESPN_INJURIES: "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
  ESPN_SUMMARY: "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary",
  THE_ODDS_API: "https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
  PREFERRED_BOOKS: ["bet365", "pinnacle", "draftkings", "fanduel", "betmgm", "williamhill_us", "caesars", "bovada"],
  // ECDSA P-256 公開金鑰（僅供驗章，無法簽發憑證）
  PUBLIC_KEY_B64: "BEaT5J60EdRLrls4PtC4KCVEcxIj9seBF1lyJSoRRcZJ05f9XrlWCF//Kw5aVaMIxRiyok03lgjWppDStifFXgs=",
};

// =========================================================================
// 一機一碼授權模組（ECDSA P-256 Web Crypto 驗章 + 網路對時防調錶）
// =========================================================================
let currentLicenseStatus = null;
let _importedPubKey = null;

function getOrCreateMobileDeviceCode() {
  let code = (localStorage.getItem("nba_device_code_v1") || "").trim().toUpperCase();
  if (/^MOB-[0-9A-F]{4}-[0-9A-F]{4}-[0-9A-F]{4}$/.test(code)) return code;
  const buf = new Uint8Array(6);
  crypto.getRandomValues(buf);
  const hex = Array.from(buf).map(b => b.toString(16).padStart(2, "0")).join("").toUpperCase();
  code = `MOB-${hex.slice(0, 4)}-${hex.slice(4, 8)}-${hex.slice(8, 12)}`;
  try { localStorage.setItem("nba_device_code_v1", code); } catch {}
  return code;
}

function b64ToBytes(b64) {
  const bin = atob(b64);
  const arr = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i++) arr[i] = bin.charCodeAt(i);
  return arr;
}

function b64UrlToBytes(seg) {
  const std = seg.replace(/-/g, "+").replace(/_/g, "/");
  const padded = std + "=".repeat((4 - (std.length % 4)) % 4);
  return b64ToBytes(padded);
}

async function getVerifyPublicKey() {
  if (_importedPubKey) return _importedPubKey;
  const raw = b64ToBytes(CFG.PUBLIC_KEY_B64);
  _importedPubKey = await crypto.subtle.importKey(
    "raw", raw, { name: "ECDSA", namedCurve: "P-256" }, false, ["verify"]
  );
  return _importedPubKey;
}

async function fetchNetworkUtcSec() {
  try {
    const d = await fetchJson(CFG.ESPN_INJURIES, 4500);
    if (d && d.timestamp) {
      const ms = Date.parse(d.timestamp);
      if (!Number.isNaN(ms)) return Math.floor(ms / 1000);
    }
  } catch {}
  return null;
}

function formatTsTw(ts) {
  if (!ts) return "永久有效";
  const tw = new Date((ts + 8 * 3600) * 1000);
  const p = n => String(n).padStart(2, "0");
  return `${tw.getUTCFullYear()}-${p(tw.getUTCMonth() + 1)}-${p(tw.getUTCDate())} ${p(tw.getUTCHours())}:${p(tw.getUTCMinutes())}`;
}

async function verifyLicenseTokenClient(token, checkNetwork = true) {
  const myCode = getOrCreateMobileDeviceCode();
  const clean = String(token || "").replace(/\s+/g, "");
  if (!clean) return { valid: false, machine_code: myCode, reason: "尚未啟用授權，請貼上賣家簽發的授權憑證。" };

  const parts = clean.split(".");
  if (parts.length !== 3 || parts[0] !== "NBA1") {
    return { valid: false, machine_code: myCode, reason: "授權憑證格式不正確（必須以 NBA1. 開頭）。" };
  }

  let payloadBytes, sigBytes;
  try {
    payloadBytes = b64UrlToBytes(parts[1]);
    sigBytes = b64UrlToBytes(parts[2]);
    if (sigBytes.length !== 64) throw new Error("sig len");
  } catch {
    return { valid: false, machine_code: myCode, reason: "授權憑證編碼損毀，請確認是否複製完整。" };
  }

  try {
    const pubKey = await getVerifyPublicKey();
    const ok = await crypto.subtle.verify({ name: "ECDSA", hash: "SHA-256" }, pubKey, sigBytes, payloadBytes);
    if (!ok) return { valid: false, machine_code: myCode, reason: "授權憑證無效或已被竄改（數位簽章驗證失敗）。" };
  } catch {
    return { valid: false, machine_code: myCode, reason: "瀏覽器安全驗章失敗，請確認使用 HTTPS 網址開啟。" };
  }

  let payload;
  try {
    payload = JSON.parse(new TextDecoder().decode(payloadBytes));
  } catch {
    return { valid: false, machine_code: myCode, reason: "憑證內容解析失敗。" };
  }

  const boundCode = String(payload.m || "").trim().toUpperCase();
  if (boundCode !== myCode) {
    return { valid: false, machine_code: myCode, reason: `此憑證已綁定其他裝置（${boundCode}），無法於此手機（${myCode}）使用。` };
  }

  const expTs = Number(payload.exp || 0);
  const localTs = Math.floor(Date.now() / 1000);
  const netTs = checkNetwork ? await fetchNetworkUtcSec() : null;
  const hwmTs = Number(localStorage.getItem("nba_license_hwm_ts") || "0") || 0;

  let effectiveNow, timeSource;
  if (netTs !== null) {
    effectiveNow = Math.max(netTs, hwmTs);
    timeSource = "網路對時";
  } else {
    if (hwmTs > 0 && localTs < hwmTs - 300) {
      return { valid: false, machine_code: myCode, reason: "偵測到手機系統時間異常倒退，請校正時間並保持網路連線。" };
    }
    effectiveNow = Math.max(localTs, hwmTs);
    timeSource = "本機校驗";
  }
  if (effectiveNow > hwmTs) {
    try { localStorage.setItem("nba_license_hwm_ts", String(effectiveNow)); } catch {}
  }

  if (expTs === 0) {
    return { valid: true, machine_code: myCode, expires_ts: 0, expires_at_tw: "永久有效", remaining_days: null, note: payload.note || "", time_source: timeSource, badge: "🔑 永久版" };
  }
  const expStr = formatTsTw(expTs);
  if (effectiveNow > expTs) {
    return { valid: false, machine_code: myCode, expires_ts: expTs, expires_at_tw: expStr, reason: `授權已於 ${expStr}（台灣時間）到期，請聯繫賣家續約取得新憑證。` };
  }
  const remDays = Math.max(0, Math.ceil((expTs - effectiveNow) / 86400));
  return { valid: true, machine_code: myCode, expires_ts: expTs, expires_at_tw: expStr, remaining_days: remDays, note: payload.note || "", time_source: timeSource, badge: `🔑 剩${remDays}天` };
}

function copyDeviceCode(statusElId) {
  const code = getOrCreateMobileDeviceCode();
  const el = document.getElementById(statusElId);
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(code).then(() => {
      if (el) { el.style.color = "var(--green)"; el.textContent = `✓ 已複製裝置碼 ${code}，請貼給賣家開通期限！`; }
    }).catch(() => fallbackCopy(code, el));
  } else {
    fallbackCopy(code, el);
  }
}

function fallbackCopy(text, el) {
  const ta = document.createElement("textarea");
  ta.value = text; document.body.appendChild(ta); ta.select();
  try { document.execCommand("copy"); } catch {}
  document.body.removeChild(ta);
  if (el) { el.style.color = "var(--green)"; el.textContent = `✓ 已複製裝置碼 ${text}，請貼給賣家！`; }
}

async function handleActivateLicense(inputId, statusElId) {
  const token = (document.getElementById(inputId).value || "").trim();
  const stEl = document.getElementById(statusElId);
  stEl.style.color = "var(--yellow)";
  stEl.textContent = "正在進行數位簽章與網路時間驗證...";
  const res = await verifyLicenseTokenClient(token, true);
  if (res.valid) {
    try { localStorage.setItem("nba_license_token_v1", token.replace(/\s+/g, "")); } catch {}
    currentLicenseStatus = res;
    document.getElementById("licenseGate").classList.add("unlocked");
    document.getElementById("btnLicensePill").textContent = res.badge;
    closeLicenseModal();
    if (!gamesData.length) loadGames(currentMode);
  } else {
    stEl.style.color = "var(--red)";
    stEl.textContent = `✗ ${res.reason}`;
  }
}

function openLicenseModal() {
  const modal = document.getElementById("licenseModal");
  modal.classList.add("open");
  const st = currentLicenseStatus || { machine_code: getOrCreateMobileDeviceCode(), expires_at_tw: "--", note: "", time_source: "" };
  const noteHtml = st.note ? `<br/>買家備註：<b>${st.note}</b>` : "";
  const remHtml = st.remaining_days != null ? `（剩餘 ${st.remaining_days} 天）` : "";
  document.getElementById("licModalInfo").innerHTML =
    `裝置識別碼：<b>${st.machine_code}</b><br/>有效期限：<b>${st.expires_at_tw}</b> ${remHtml}<br/>驗證方式：${st.time_source || "已驗證"}${noteHtml}`;
  document.getElementById("modalTokenInput").value = "";
  document.getElementById("licModalStatus").textContent = "";
}
function closeLicenseModal() { document.getElementById("licenseModal").classList.remove("open"); }

async function bootstrapAppWithLicense() {
  const code = getOrCreateMobileDeviceCode();
  document.getElementById("gateMachineCode").textContent = code;
  const saved = localStorage.getItem("nba_license_token_v1") || "";
  const stEl = document.getElementById("gateLicStatus");
  if (saved) {
    stEl.style.color = "var(--yellow)";
    stEl.textContent = "正在驗證已儲存之授權憑證...";
  }
  const res = await verifyLicenseTokenClient(saved, true);
  if (res.valid) {
    currentLicenseStatus = res;
    document.getElementById("licenseGate").classList.add("unlocked");
    document.getElementById("btnLicensePill").textContent = res.badge;
    loadGames("today");
  } else {
    document.getElementById("licenseGate").classList.remove("unlocked");
    stEl.style.color = saved ? "var(--red)" : "var(--amber)";
    stEl.textContent = res.reason;
  }
}

const TEAM_BY_ABBR = {
  ATL: ["亞特蘭大老鷹", "老鷹", "ATL"], BOS: ["波士頓塞爾提克", "塞爾提克", "BOS"],
  BKN: ["布魯克林籃網", "籃網", "BKN"], BRK: ["布魯克林籃網", "籃網", "BKN"],
  CHA: ["夏洛特黃蜂", "黃蜂", "CHA"], CHO: ["夏洛特黃蜂", "黃蜂", "CHA"],
  CHI: ["芝加哥公牛", "公牛", "CHI"], CLE: ["克里夫蘭騎士", "騎士", "CLE"],
  DAL: ["達拉斯獨行俠", "獨行俠", "DAL"], DEN: ["丹佛金塊", "金塊", "DEN"],
  DET: ["底特律活塞", "活塞", "DET"], GS: ["金州勇士", "勇士", "GSW"],
  GSW: ["金州勇士", "勇士", "GSW"], HOU: ["休士頓火箭", "火箭", "HOU"],
  IND: ["印第安納溜馬", "溜馬", "IND"], LAC: ["洛杉磯快艇", "快艇", "LAC"],
  LAL: ["洛杉磯湖人", "湖人", "LAL"], MEM: ["曼菲斯灰熊", "灰熊", "MEM"],
  MIA: ["邁阿密熱火", "熱火", "MIA"], MIL: ["密爾瓦基公鹿", "公鹿", "MIL"],
  MIN: ["明尼蘇達灰狼", "灰狼", "MIN"], NO: ["紐奧良鵜鶘", "鵜鶘", "NOP"],
  NOP: ["紐奧良鵜鶘", "鵜鶘", "NOP"], NY: ["紐約尼克", "尼克", "NYK"],
  NYK: ["紐約尼克", "尼克", "NYK"], OKC: ["奧克拉荷馬雷霆", "雷霆", "OKC"],
  ORL: ["奧蘭多魔術", "魔術", "ORL"], PHI: ["費城 76 人", "76人", "PHI"],
  PHX: ["鳳凰城太陽", "太陽", "PHX"], PHO: ["鳳凰城太陽", "太陽", "PHX"],
  POR: ["波特蘭拓荒者", "拓荒者", "POR"], SA: ["聖安東尼奧馬刺", "馬刺", "SAS"],
  SAS: ["聖安東尼奧馬刺", "馬刺", "SAS"], SAC: ["沙加緬度國王", "國王", "SAC"],
  TOR: ["多倫多暴龍", "暴龍", "TOR"], UTA: ["猶他爵士", "爵士", "UTA"],
  UTAH: ["猶他爵士", "爵士", "UTA"], WAS: ["華盛頓巫師", "巫師", "WAS"],
  WSH: ["華盛頓巫師", "巫師", "WAS"],
};

const TEAM_BY_EN = {
  "atlanta hawks": TEAM_BY_ABBR.ATL, "boston celtics": TEAM_BY_ABBR.BOS,
  "brooklyn nets": TEAM_BY_ABBR.BKN, "charlotte hornets": TEAM_BY_ABBR.CHA,
  "chicago bulls": TEAM_BY_ABBR.CHI, "cleveland cavaliers": TEAM_BY_ABBR.CLE,
  "dallas mavericks": TEAM_BY_ABBR.DAL, "denver nuggets": TEAM_BY_ABBR.DEN,
  "detroit pistons": TEAM_BY_ABBR.DET, "golden state warriors": TEAM_BY_ABBR.GSW,
  "houston rockets": TEAM_BY_ABBR.HOU, "indiana pacers": TEAM_BY_ABBR.IND,
  "la clippers": TEAM_BY_ABBR.LAC, "los angeles clippers": TEAM_BY_ABBR.LAC,
  "los angeles lakers": TEAM_BY_ABBR.LAL, "memphis grizzlies": TEAM_BY_ABBR.MEM,
  "miami heat": TEAM_BY_ABBR.MIA, "milwaukee bucks": TEAM_BY_ABBR.MIL,
  "minnesota timberwolves": TEAM_BY_ABBR.MIN, "new orleans pelicans": TEAM_BY_ABBR.NOP,
  "new york knicks": TEAM_BY_ABBR.NYK, "oklahoma city thunder": TEAM_BY_ABBR.OKC,
  "orlando magic": TEAM_BY_ABBR.ORL, "philadelphia 76ers": TEAM_BY_ABBR.PHI,
  "phoenix suns": TEAM_BY_ABBR.PHX, "portland trail blazers": TEAM_BY_ABBR.POR,
  "sacramento kings": TEAM_BY_ABBR.SAC, "san antonio spurs": TEAM_BY_ABBR.SAS,
  "toronto raptors": TEAM_BY_ABBR.TOR, "utah jazz": TEAM_BY_ABBR.UTA,
  "washington wizards": TEAM_BY_ABBR.WAS,
};

const INJ_ZH = {
  out: "缺陣", "day-to-day": "每日觀察", questionable: "出戰成疑",
  doubtful: "不太可能出賽", probable: "大概率出賽", "injured reserve": "傷兵名單",
  suspension: "禁賽", suspended: "禁賽",
};

const BOOK_ZH = {
  bet365: "Bet365", pinnacle: "Pinnacle (平博)", draftkings: "DraftKings",
  fanduel: "FanDuel", betmgm: "BetMGM", williamhill_us: "Caesars / 威廉希爾",
  caesars: "Caesars", bovada: "Bovada", "draft kings": "DraftKings (ESPN)",
};

function translateTeam(abbr = "", enName = "") {
  const a = String(abbr || "").trim().toUpperCase();
  const e = String(enName || "").trim().toLowerCase();
  const hit = TEAM_BY_ABBR[a] || TEAM_BY_EN[e];
  if (hit) return { full: hit[0], short: hit[1], abbr: hit[2] };
  return { full: enName || a || "未知球隊", short: enName || a || "未知", abbr: a || "TBD" };
}

function translateStatus(text = "", state = "") {
  const raw = String(text || "").trim();
  const low = raw.toLowerCase();
  if (!raw) return state === "post" ? "已結束" : state === "in" ? "比賽進行中" : "尚未開賽";
  if (low === "final") return "已結束";
  const otM = low.match(/^final\/(\d*)ot$/);
  if (otM) return otM[1] ? `已結束 (${otM[1]}OT)` : "延長賽結束";
  if (low.includes("halftime")) return "中場休息";
  if (low.includes("postponed")) return "延期";
  if (low.includes("scheduled") || state === "pre") return "尚未開賽";
  const endM = low.match(/end of (\d+)(?:st|nd|rd|th)/);
  if (endM) return `第 ${endM[1]} 節結束`;
  const qM = low.match(/(\d+:\d+(?:\.\d+)?)\s*-\s*(\d+)(?:st|nd|rd|th)/);
  if (qM) return `第 ${qM[2]} 節 ${qM[1]}`;
  const otLive = low.match(/(\d+:\d+(?:\.\d+)?)\s*-\s*(\d*)ot/);
  if (otLive) return `延長賽${otLive[2]} ${otLive[1]}`;
  return raw;
}

function translateInjury(s = "") {
  return INJ_ZH[String(s || "").trim().toLowerCase()] || s || "未知";
}

function translateOddsDetails(details = "") {
  const t = String(details || "").trim();
  if (!t) return "";
  if (t.toUpperCase() === "EVEN") return "平手盤 (PK)";
  const parts = t.split(/\s+/);
  if (parts[0] && TEAM_BY_ABBR[parts[0].toUpperCase()]) {
    return [TEAM_BY_ABBR[parts[0].toUpperCase()][1], ...parts.slice(1)].join(" ");
  }
  return t;
}

function americanToDecimal(val) {
  if (val === null || val === undefined || val === "") return null;
  const str = String(val).trim().toUpperCase();
  if (!str) return null;
  if (str === "EVEN" || str === "EV" || str === "PK") return 2.0;
  const num = Number(str);
  if (!Number.isFinite(num) || num === 0) return null;
  if (num >= 1.01 && num <= 30.0 && !str.startsWith("+") && !str.startsWith("-")) return Number(num.toFixed(3));
  const dec = num > 0 ? 1 + num / 100 : 1 + 100 / Math.abs(num);
  return dec > 1 ? Number(dec.toFixed(3)) : null;
}

function parseSpreadVal(val) {
  if (val === null || val === undefined || val === "") return null;
  const s = String(val).trim().toUpperCase().replace(/^[OU]/, "");
  if (s === "EVEN" || s === "PK") return 0.0;
  const n = Number(s);
  return Number.isFinite(n) ? n : null;
}

function utcIsoToTw(iso) {
  if (!iso) return "時間未定";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  const tw = new Date(d.getTime() + 8 * 3600 * 1000);
  const pad = n => String(n).padStart(2, "0");
  return `${tw.getUTCFullYear()}-${pad(tw.getUTCMonth() + 1)}-${pad(tw.getUTCDate())} ${pad(tw.getUTCHours())}:${pad(tw.getUTCMinutes())} (台灣時間)`;
}

function nowTwStr() {
  const tw = new Date(Date.now() + 8 * 3600 * 1000);
  const pad = n => String(n).padStart(2, "0");
  return `${tw.getUTCFullYear()}-${pad(tw.getUTCMonth() + 1)}-${pad(tw.getUTCDate())} ${pad(tw.getUTCHours())}:${pad(tw.getUTCMinutes())}:${pad(tw.getUTCSeconds())}`;
}

function fetchJson(url, timeoutMs = 10000) {
  const ctrl = new AbortController();
  const id = setTimeout(() => ctrl.abort(), timeoutMs);
  return fetch(url, { signal: ctrl.signal })
    .then(r => { if (!r.ok) throw new Error(`HTTP ${r.status}`); return r.json(); })
    .finally(() => clearTimeout(id));
}

// =========================================================================
// 預測引擎（與 Python engine/predictor.py 公式 100% 同步）
// =========================================================================
function recordToPct(rec) {
  if (!rec || !String(rec).includes("-")) return null;
  const [w, l] = String(rec).split("-").map(x => parseInt(x, 10));
  if (Number.isNaN(w) || Number.isNaN(l) || w + l <= 0) return null;
  return w / (w + l);
}

function parseStreak(s) {
  const m = String(s || "").trim().toUpperCase().match(/^([WL])(\d+)$/);
  if (!m) return 0;
  return (m[1] === "W" ? 1 : -1) * parseInt(m[2], 10);
}

function estimateStrength(rec, splitRec, l10, pointDiff) {
  const oPct = recordToPct(rec);
  const sPct = recordToPct(splitRec);
  const lPct = recordToPct(l10);
  if (pointDiff !== null && pointDiff !== undefined && Number.isFinite(Number(pointDiff))) {
    let rating = Number(pointDiff);
    if (oPct !== null && lPct !== null) {
      rating += Math.max(-1.5, Math.min(1.5, (lPct - oPct) * 5.0));
    }
    return { rating, method: "point_diff", oPct, sPct, lPct };
  }
  const terms = [];
  if (oPct !== null) terms.push([oPct, 0.55]);
  if (sPct !== null) terms.push([sPct, 0.25]);
  if (lPct !== null) terms.push([lPct, 0.20]);
  if (!terms.length) return { rating: 0, method: "default", oPct: null, sPct: null, lPct: null };
  const tw = terms.reduce((a, b) => a + b[1], 0);
  const blended = terms.reduce((a, b) => a + b[0] * b[1], 0) / tw;
  return { rating: (blended - 0.5) * 28.0, method: "record_estimate", oPct, sPct, lPct };
}

function logisticWinProb(margin, scale = CFG.LOGISTIC_SCALE) {
  const exp = Math.max(-50, Math.min(50, -margin / scale));
  return 1 / (1 + Math.exp(exp));
}

function estimateInjurySuggestion(injuries = []) {
  const wMap = { out: 1.2, 缺陣: 1.2, doubtful: 0.8, 不太可能出賽: 0.8, questionable: 0.4, 出戰成疑: 0.4, "day-to-day": 0.3, 每日觀察: 0.3 };
  let h = 0, a = 0;
  for (const it of injuries) {
    const w = wMap[String(it.status || "").toLowerCase()] ?? wMap[String(it.status_en || "").toLowerCase()] ?? 0;
    if (it.side === "home") h += w;
    else if (it.side === "away") a += w;
  }
  return { home: Number(Math.min(h, 8).toFixed(1)), away: Number(Math.min(a, 8).toFixed(1)) };
}

function evaluateGame(game, opts) {
  const raw = game.raw || {};
  const homeShort = raw.home_short || game.home_team;
  const awayShort = raw.away_short || game.away_team;

  const hBd = estimateStrength(game.home_record, game.home_home_record, game.home_last10, raw.home_point_diff);
  const aBd = estimateStrength(game.away_record, game.away_away_record, game.away_last10, raw.away_point_diff);
  const methodLabel = (hBd.method === "point_diff" && aBd.method === "point_diff") ? "場均淨勝分 + 全因子模型" : "戰績勝率估算 + 全因子模型";

  let splitAdj = 0;
  if (hBd.method === "point_diff" && hBd.oPct !== null && hBd.sPct !== null) splitAdj += (hBd.sPct - hBd.oPct) * CFG.SPLIT_WEIGHT;
  if (aBd.method === "point_diff" && aBd.oPct !== null && aBd.sPct !== null) splitAdj -= (aBd.sPct - aBd.oPct) * CFG.SPLIT_WEIGHT;
  splitAdj = Math.max(-CFG.SPLIT_CAP, Math.min(CFG.SPLIT_CAP, splitAdj));

  const momentumAdj = Math.max(-CFG.STREAK_CAP, Math.min(CFG.STREAK_CAP, (parseStreak(raw.home_streak) - parseStreak(raw.away_streak)) * CFG.STREAK_PER_GAME));
  const homeCourt = CFG.HOME_COURT;
  const altAdj = game.home_abbr === "DEN" ? CFG.DENVER_ALT : 0;

  const hB2b = opts.home_b2b ? CFG.B2B_HOME : 0;
  const aB2b = opts.away_b2b ? CFG.B2B_AWAY : 0;
  const h3in4 = raw.home_3in4 ? CFG.THREE_IN_FOUR : 0;
  const a3in4 = raw.away_3in4 ? CFG.THREE_IN_FOUR : 0;
  const fatigue3in4 = h3in4 - a3in4;

  let restAdj = 0;
  if (raw.home_rest_days !== undefined && raw.away_rest_days !== undefined) {
    const hEff = Math.max(1, Math.min(3, Number(raw.home_rest_days)));
    const aEff = Math.max(1, Math.min(3, Number(raw.away_rest_days)));
    restAdj = Math.max(-CFG.REST_CAP, Math.min(CFG.REST_CAP, (hEff - aEff) * CFG.REST_PER_DAY));
  }

  const hInj = -Math.abs(Number(opts.home_injury_penalty || 0));
  const aInj = -Math.abs(Number(opts.away_injury_penalty || 0));

  const predictedMargin = (hBd.rating + homeCourt + altAdj + hB2b + h3in4 + hInj)
    - (aBd.rating + aB2b + a3in4 + aInj) + splitAdj + momentumAdj + restAdj;
  const predictedSpread = -predictedMargin;
  const spread = Number(opts.market_spread);
  const homeEdge = predictedMargin + spread;
  const awayEdge = -homeEdge;

  let side = opts.bet_side || "auto";
  let edge;
  if (side === "home") edge = homeEdge;
  else if (side === "away") edge = awayEdge;
  else {
    side = homeEdge >= 0 ? "home" : "away";
    edge = side === "home" ? homeEdge : awayEdge;
  }

  let usedOdds = Number(opts.decimal_odds || CFG.DEFAULT_ODDS);
  if (!opts.use_manual_odds) {
    if (side === "home" && opts.home_spread_odds > 1) usedOdds = Number(opts.home_spread_odds);
    else if (side === "away" && opts.away_spread_odds > 1) usedOdds = Number(opts.away_spread_odds);
  }
  if (!Number.isFinite(usedOdds) || usedOdds <= 1.0) throw new Error("小數賠率必須大於 1.00（例如 1.90）");

  const fmtSp = v => v > 0 ? `+${v.toFixed(1)}` : v < 0 ? v.toFixed(1) : "PK";
  const sideLabel = side === "home" ? `主隊過盤 (${homeShort} ${fmtSp(spread)})` : `客隊過盤 (${awayShort} ${fmtSp(-spread)})`;

  const winP = logisticWinProb(edge);
  const mlWinP = logisticWinProb(predictedMargin);
  const evDec = winP * usedOdds - 1.0;
  const evPct = evDec * 100.0;
  const kellyPct = evDec > 0 ? Math.min(25, (evDec / (usedOdds - 1)) * CFG.KELLY_FRACTION * 100) : 0;
  const isNotable = edge > CFG.EDGE_ALERT;

  let recommendation = "觀望（無正期望值）", signalLevel = "negative";
  if (isNotable && evPct > 0) { recommendation = "值得關注（正期望值）"; signalLevel = "positive"; }
  else if (isNotable && evPct <= 0) { recommendation = "值得關注（盤口有優勢，但賠率偏低 EV ≤ 0）"; signalLevel = "warning"; }
  else if (evPct > 0) { recommendation = "微幅正 EV（Edge 未達 2.0 分）"; signalLevel = "warning"; }

  // 大小分預測
  let predictedTotal = null, totalEdge = null, totalSideLabel = "", totalWinP = null, totalEvPct = null, totalKellyPct = null;
  if (raw.home_ppg != null && raw.away_ppg != null && raw.home_opp_ppg != null && raw.away_opp_ppg != null) {
    let paceAdj = 0;
    if (opts.home_b2b) paceAdj -= 1.2;
    if (opts.away_b2b) paceAdj -= 1.5;
    if (raw.home_3in4) paceAdj -= 0.8;
    if (raw.away_3in4) paceAdj -= 0.8;
    predictedTotal = Number(((raw.home_ppg + raw.away_opp_ppg) / 2 + (raw.away_ppg + raw.home_opp_ppg) / 2 + paceAdj + (hInj + aInj) * 0.45).toFixed(1));
    if (opts.market_total !== null && opts.market_total !== undefined && opts.market_total !== "" && Number.isFinite(Number(opts.market_total))) {
      const mt = Number(opts.market_total);
      const diff = predictedTotal - mt;
      const isOver = diff >= 0;
      totalEdge = Number(Math.abs(diff).toFixed(2));
      totalSideLabel = isOver ? `大分 (Over ${mt.toFixed(1)})` : `小分 (Under ${mt.toFixed(1)})`;
      const tOdds = isOver ? (opts.over_odds > 1 ? opts.over_odds : CFG.DEFAULT_ODDS) : (opts.under_odds > 1 ? opts.under_odds : CFG.DEFAULT_ODDS);
      totalWinP = logisticWinProb(totalEdge, CFG.TOTAL_LOGISTIC_SCALE);
      const tEv = totalWinP * tOdds - 1;
      totalEvPct = Number((tEv * 100).toFixed(2));
      totalKellyPct = tEv > 0 ? Number(Math.min(25, (tEv / (tOdds - 1)) * CFG.KELLY_FRACTION * 100).toFixed(2)) : 0;
    }
  }

  return {
    home_strength: hBd.rating, away_strength: aBd.rating, strength_method: methodLabel,
    split_adj: splitAdj, momentum_adj: momentumAdj, home_court_adj: homeCourt, altitude_adj: altAdj,
    home_b2b_adj: hB2b, away_b2b_adj: aB2b, fatigue_3in4_adj: fatigue3in4, rest_adj: restAdj,
    home_injury_adj: hInj, away_injury_adj: aInj,
    predicted_margin: predictedMargin, predicted_spread: predictedSpread,
    evaluated_side: side, evaluated_side_label: sideLabel,
    edge, is_notable_edge: isNotable, win_probability: winP, home_ml_win_probability: mlWinP,
    ev_percent: evPct, kelly_fraction_pct: kellyPct,
    recommendation, signal_level: signalLevel,
    market_spread: spread, market_total: opts.market_total != null && opts.market_total !== "" ? Number(opts.market_total) : null,
    decimal_odds: usedOdds, odds_source: opts.odds_source || "莊家即時賠率",
    predicted_total: predictedTotal, total_edge: totalEdge, total_side_label: totalSideLabel,
    total_win_probability: totalWinP, total_ev_percent: totalEvPct, total_kelly_pct: totalKellyPct,
  };
}

function evaluateBookmakersList(game, opts = {}) {
  const books = (game.raw && game.raw.bookmakers) || [];
  const list = [];
  for (const bm of books) {
    if (bm.home_spread === null || bm.home_spread === undefined) continue;
    try {
      const res = evaluateGame(game, {
        home_b2b: opts.home_b2b ?? game.home_b2b,
        away_b2b: opts.away_b2b ?? game.away_b2b,
        home_injury_penalty: opts.home_injury_penalty ?? 0,
        away_injury_penalty: opts.away_injury_penalty ?? 0,
        market_spread: bm.home_spread,
        market_total: bm.over_under,
        home_spread_odds: bm.home_spread_odds,
        away_spread_odds: bm.away_spread_odds,
        over_odds: bm.over_odds,
        under_odds: bm.under_odds,
        bet_side: opts.bet_side || "auto",
        odds_source: bm.bookmaker,
        use_manual_odds: false,
      });
      list.push({
        bookmaker: bm.bookmaker,
        home_spread: bm.home_spread,
        home_spread_odds: bm.home_spread_odds,
        away_spread_odds: bm.away_spread_odds,
        over_under: bm.over_under,
        over_odds: bm.over_odds,
        under_odds: bm.under_odds,
        best_side_label: res.evaluated_side_label,
        best_odds: res.decimal_odds,
        edge: res.edge,
        ev_percent: res.ev_percent,
        kelly_fraction_pct: res.kelly_fraction_pct,
        raw_book: bm,
      });
    } catch {}
  }
  list.sort((a, b) => (b.ev_percent ?? -9999) - (a.ev_percent ?? -9999));
  return list;
}

// =========================================================================
// ESPN + The Odds API 即時資料抓取（支援 localStorage 離線降級）
// =========================================================================
function parseEspnBooks(oddsList) {
  if (!Array.isArray(oddsList)) return [];
  const out = [];
  for (const e of oddsList) {
    const rawName = (e.provider && (e.provider.displayName || e.provider.name)) || "ESPN 參考盤";
    const key = rawName.toLowerCase().replace(/\s+/g, "_");
    const ps = e.pointSpread || {};
    const homeSpread = parseSpreadVal(ps.home?.close?.line) ?? parseSpreadVal(e.spread);
    const openSpread = parseSpreadVal(ps.home?.open?.line);
    const hOdds = americanToDecimal(ps.home?.close?.odds) ?? americanToDecimal(e.homeTeamOdds?.spreadOdds);
    const aOdds = americanToDecimal(ps.away?.close?.odds) ?? americanToDecimal(e.awayTeamOdds?.spreadOdds);
    const ou = parseSpreadVal(e.overUnder) ?? parseSpreadVal(e.total?.over?.close?.line);
    const oOdds = americanToDecimal(e.total?.over?.close?.odds) ?? americanToDecimal(e.overOdds);
    const uOdds = americanToDecimal(e.total?.under?.close?.odds) ?? americanToDecimal(e.underOdds);
    if (homeSpread === null && ou === null) continue;
    out.push({
      bookmaker_key: key,
      bookmaker: BOOK_ZH[rawName.toLowerCase()] || rawName,
      home_spread: homeSpread, open_spread: openSpread,
      home_spread_odds: hOdds, away_spread_odds: aOdds,
      over_under: ou, over_odds: oOdds, under_odds: uOdds,
      details_zh: translateOddsDetails(e.details || ""),
    });
  }
  return out;
}

async function fetchMultiOddsSafe(apiKey) {
  if (!apiKey) return { map: {}, warn: "" };
  try {
    const url = `${CFG.THE_ODDS_API}?apiKey=${encodeURIComponent(apiKey)}&regions=eu,uk,us,au&markets=spreads,totals,h2h&oddsFormat=decimal`;
    const list = await fetchJson(url, 10000);
    if (!Array.isArray(list)) return { map: {}, warn: "多莊家格式異常" };
    const map = {};
    for (const ev of list) {
      const h = translateTeam("", ev.home_team);
      const a = translateTeam("", ev.away_team);
      const bms = [];
      for (const bm of ev.bookmakers || []) {
        const k = String(bm.key || "").toLowerCase();
        let hSp = null, hOd = null, aOd = null, ou = null, oOd = null, uOd = null;
        for (const m of bm.markets || []) {
          if (m.key === "spreads") {
            for (const o of m.outcomes || []) {
              if (String(o.name || "").toLowerCase() === String(ev.home_team || "").toLowerCase()) { hSp = parseSpreadVal(o.point); hOd = americanToDecimal(o.price); }
              else if (String(o.name || "").toLowerCase() === String(ev.away_team || "").toLowerCase()) { aOd = americanToDecimal(o.price); }
            }
          } else if (m.key === "totals") {
            for (const o of m.outcomes || []) {
              if (String(o.name || "").toLowerCase() === "over") { ou = parseSpreadVal(o.point); oOd = americanToDecimal(o.price); }
              else if (String(o.name || "").toLowerCase() === "under") { if (ou === null) ou = parseSpreadVal(o.point); uOd = americanToDecimal(o.price); }
            }
          }
        }
        if (hSp !== null || ou !== null) {
          bms.push({
            bookmaker_key: k, bookmaker: BOOK_ZH[k] || bm.title || k,
            home_spread: hSp, open_spread: null, home_spread_odds: hOd, away_spread_odds: aOd,
            over_under: ou, over_odds: oOd, under_odds: uOd, details_zh: "",
          });
        }
      }
      bms.sort((x, y) => {
        const ix = CFG.PREFERRED_BOOKS.indexOf(x.bookmaker_key);
        const iy = CFG.PREFERRED_BOOKS.indexOf(y.bookmaker_key);
        return (ix === -1 ? 999 : ix) - (iy === -1 ? 999 : iy);
      });
      if (bms.length) map[`${a.abbr}_${h.abbr}`] = bms;
    }
    return { map, warn: "" };
  } catch (e) {
    return { map: {}, warn: "多莊家 API 連線異常，已使用 ESPN 免費盤口" };
  }
}

async function fetchStandingsSafe() {
  const res = {};
  try {
    const d = await fetchJson(CFG.ESPN_STANDINGS);
    for (const conf of d.children || []) {
      for (const ent of conf.standings?.entries || []) {
        const t = translateTeam(ent.team?.abbreviation, ent.team?.displayName);
        const info = { last10: "", point_diff: null, ppg: null, opp_ppg: null, streak: "", seed: "" };
        for (const st of ent.stats || []) {
          const nm = String(st.name || "").toLowerCase();
          const ab = String(st.abbreviation || "").toUpperCase();
          if (ab === "L10" || nm.includes("last ten")) info.last10 = st.displayValue || "";
          else if (nm === "differential") info.point_diff = Number(st.value);
          else if (nm === "avgpointsfor") info.ppg = Number(st.value);
          else if (nm === "avgpointsagainst") info.opp_ppg = Number(st.value);
          else if (nm === "streak") info.streak = st.displayValue || "";
          else if (nm === "playoffseed") info.seed = st.displayValue || "";
        }
        res[t.abbr] = info;
      }
    }
  } catch {}
  return res;
}

async function fetchInjuriesSafe() {
  const map = {};
  try {
    const d = await fetchJson(CFG.ESPN_INJURIES);
    for (const tb of d.injuries || []) {
      const t = translateTeam("", tb.displayName);
      const list = (tb.injuries || []).map(it => ({
        player: it.athlete?.displayName || "",
        position: it.athlete?.position?.abbreviation || "",
        status: translateInjury(it.status),
        status_en: it.status || "",
      })).filter(x => x.player);
      if (tb.id) map[`id:${tb.id}`] = list;
      if (t.abbr) map[`abbr:${t.abbr}`] = list;
    }
  } catch {}
  return map;
}

async function fetchRecentScheduleSafe(slateDate) {
  const days = { 1: new Set(), 2: new Set(), 3: new Set() };
  const base = new Date(`${slateDate}T12:00:00Z`);
  if (Number.isNaN(base.getTime())) return days;
  await Promise.all([1, 2, 3].map(async offset => {
    try {
      const dt = new Date(base.getTime() - offset * 86400000);
      const ymd = `${dt.getUTCFullYear()}${String(dt.getUTCMonth() + 1).padStart(2, "0")}${String(dt.getUTCDate()).padStart(2, "0")}`;
      const d = await fetchJson(`${CFG.ESPN_SCOREBOARD}?dates=${ymd}`, 8000);
      for (const ev of d.events || []) {
        for (const c of ev.competitions?.[0]?.competitors || []) {
          const t = translateTeam(c.team?.abbreviation, c.team?.displayName);
          if (t.abbr) days[offset].add(t.abbr);
        }
      }
    } catch {}
  }));
  return days;
}

function getDemoGames() {
  const today = nowTwStr().slice(0, 10);
  return [
    {
      game_id: "DEMO_DEN_LAL", start_time_tw: `${today} 10:00 (台灣時間)`, status: "尚未開賽 (模擬)",
      home_team: "丹佛金塊", home_abbr: "DEN", home_record: "20-7", home_home_record: "12-2", home_last10: "8-2",
      away_team: "洛杉磯湖人", away_abbr: "LAL", away_record: "16-11", away_away_record: "6-7", away_last10: "5-5",
      home_b2b: false, away_b2b: true, ref_spread: -5.5, ref_over_under: 231.5, odds_details: "金塊 -5.5",
      injuries: [
        { side: "away", team: "湖人", abbr: "LAL", player: "Anthony Davis", position: "PF", status: "出戰成疑", status_en: "Questionable" },
        { side: "home", team: "金塊", abbr: "DEN", player: "Aaron Gordon", position: "PF", status: "每日觀察", status_en: "Day-To-Day" },
      ],
      raw: {
        home_short: "金塊", away_short: "湖人", game_state: "pre", home_score: null, away_score: null,
        home_linescores: [], away_linescores: [], home_point_diff: 6.4, away_point_diff: 1.2,
        home_ppg: 118.2, away_ppg: 113.4, home_opp_ppg: 111.8, away_opp_ppg: 112.2,
        home_streak: "W4", away_streak: "L2", home_rest_days: 2, away_rest_days: 0, home_3in4: false, away_3in4: true,
        open_spread: -4.5,
        bookmakers: [
          { bookmaker_key: "pinnacle", bookmaker: "Pinnacle (平博・模擬)", home_spread: -5.5, home_spread_odds: 1.95, away_spread_odds: 1.93, over_under: 232.0, over_odds: 1.94, under_odds: 1.92 },
          { bookmaker_key: "bet365", bookmaker: "Bet365 (模擬)", home_spread: -5.5, home_spread_odds: 1.91, away_spread_odds: 1.91, over_under: 231.5, over_odds: 1.91, under_odds: 1.91 },
          { bookmaker_key: "draftkings", bookmaker: "DraftKings (模擬)", home_spread: -6.0, home_spread_odds: 1.92, away_spread_odds: 1.90, over_under: 231.5, over_odds: 1.90, under_odds: 1.92 },
        ],
      },
    },
    {
      game_id: "DEMO_BOS_NYK", start_time_tw: `${today} 08:30 (台灣時間)`, status: "第 3 節 04:18 (LIVE)",
      home_team: "波士頓塞爾提克", home_abbr: "BOS", home_record: "22-5", home_home_record: "13-1", home_last10: "9-1",
      away_team: "紐約尼克", away_abbr: "NYK", away_record: "18-9", away_away_record: "8-6", away_last10: "7-3",
      home_b2b: true, away_b2b: false, ref_spread: -6.5, ref_over_under: 224.0, odds_details: "塞爾提克 -6.5",
      injuries: [{ side: "home", team: "塞爾提克", abbr: "BOS", player: "Kristaps Porzingis", position: "C", status: "缺陣", status_en: "Out" }],
      raw: {
        home_short: "塞爾提克", away_short: "尼克", game_state: "in", home_score: 84, away_score: 79,
        home_linescores: [31, 28, 25], away_linescores: [27, 29, 23], home_point_diff: 9.1, away_point_diff: 4.3,
        home_ppg: 120.4, away_ppg: 115.6, home_opp_ppg: 111.3, away_opp_ppg: 111.3,
        home_streak: "W5", away_streak: "W2", home_rest_days: 0, away_rest_days: 2, home_3in4: false, away_3in4: false,
        open_spread: -7.0,
        bookmakers: [{ bookmaker_key: "bet365", bookmaker: "Bet365 (模擬)", home_spread: -6.5, home_spread_odds: 1.90, away_spread_odds: 1.92, over_under: 224.0, over_odds: 1.91, under_odds: 1.91 }],
      },
    },
    {
      game_id: "DEMO_OKC_GSW", start_time_tw: `${today} 09:00 (台灣時間)`, status: "已結束",
      home_team: "奧克拉荷馬雷霆", home_abbr: "OKC", home_record: "21-5", home_home_record: "11-2", home_last10: "8-2",
      away_team: "金州勇士", away_abbr: "GSW", away_record: "15-11", away_away_record: "7-6", away_last10: "4-6",
      home_b2b: false, away_b2b: false, ref_spread: -7.0, ref_over_under: 226.5, odds_details: "雷霆 -7.0",
      injuries: [],
      raw: {
        home_short: "雷霆", away_short: "勇士", game_state: "post", home_score: 118, away_score: 109,
        home_linescores: [29, 32, 27, 30], away_linescores: [26, 28, 29, 26], home_point_diff: 8.5, away_point_diff: 2.1,
        home_ppg: 117.0, away_ppg: 114.2, home_opp_ppg: 108.5, away_opp_ppg: 112.1,
        home_streak: "W3", away_streak: "L1", home_rest_days: 1, away_rest_days: 1, home_3in4: false, away_3in4: false,
        bookmakers: [{ bookmaker_key: "draftkings", bookmaker: "DraftKings (模擬)", home_spread: -7.0, home_spread_odds: 1.91, away_spread_odds: 1.91, over_under: 226.5, over_odds: 1.90, under_odds: 1.92 }],
      },
    },
  ];
}

async function fetchSlateDirect(mode) {
  if (mode === "demo") {
    const games = getDemoGames().map(enrichGame);
    return { source: "demo", message: `已載入模擬測試資料（共 ${games.length} 場，含即時比分與多莊家比價）`, games };
  }

  let dateParam = "";
  if (mode === "tomorrow") {
    const usEast = new Date(Date.now() - 4 * 3600 * 1000);
    dateParam = `${usEast.getUTCFullYear()}${String(usEast.getUTCMonth() + 1).padStart(2, "0")}${String(usEast.getUTCDate()).padStart(2, "0")}`;
  }

  const sbUrl = dateParam ? `${CFG.ESPN_SCOREBOARD}?dates=${dateParam}` : CFG.ESPN_SCOREBOARD;
  const apiKey = (localStorage.getItem("nba_the_odds_api_key") || "").trim();

  try {
    const sbData = await fetchJson(sbUrl, 10000);
    const slateDate = sbData.day?.date || nowTwStr().slice(0, 10);
    const [standings, injuries, recent, multiRes] = await Promise.all([
      fetchStandingsSafe(),
      fetchInjuriesSafe(),
      fetchRecentScheduleSafe(slateDate),
      fetchMultiOddsSafe(apiKey),
    ]);

    const games = [];
    for (const ev of sbData.events || []) {
      const comp = ev.competitions?.[0];
      if (!comp) continue;
      const hC = (comp.competitors || []).find(c => c.homeAway === "home");
      const aC = (comp.competitors || []).find(c => c.homeAway === "away");
      if (!hC || !aC) continue;

      const hT = translateTeam(hC.team?.abbreviation, hC.team?.displayName);
      const aT = translateTeam(aC.team?.abbreviation, aC.team?.displayName);
      const getRec = (c, type) => (c.records || []).find(r => (r.type || "").toLowerCase() === type || (r.name || "").toLowerCase() === type)?.summary || "";
      const hSt = standings[hT.abbr] || {};
      const aSt = standings[aT.abbr] || {};

      const restInfo = abbr => {
        const p1 = recent[1].has(abbr), p2 = recent[2].has(abbr), p3 = recent[3].has(abbr);
        const rest = p1 ? 0 : p2 ? 1 : p3 ? 2 : 3;
        return { rest, b2b: p1, t3in4: (p1 + p2 + p3) >= 2 };
      };
      const hR = restInfo(hT.abbr), aR = restInfo(aT.abbr);

      const espnBooks = parseEspnBooks(comp.odds);
      const extBooks = multiRes.map[`${aT.abbr}_${hT.abbr}`] || [];
      const seen = new Set();
      const books = [];
      for (const b of [...extBooks, ...espnBooks]) {
        const k = String(b.bookmaker_key || "").replace(/_/g, "");
        if (!seen.has(k)) { seen.add(k); books.push(b); }
      }
      const primary = books[0] || {};
      const refSpread = primary.home_spread ?? null;
      const refOu = primary.over_under ?? null;
      let detailsZh = primary.details_zh || "";
      if (!detailsZh && refSpread !== null) {
        detailsZh = refSpread === 0 ? "平手盤 (PK)" : refSpread < 0 ? `${hT.short} ${refSpread.toFixed(1)}` : `${aT.short} ${(-refSpread).toFixed(1)}`;
      }

      const hInj = (injuries[`id:${hC.team?.id}`] || injuries[`abbr:${hT.abbr}`] || []).map(x => ({ side: "home", team: hT.short, abbr: hT.abbr, ...x }));
      const aInj = (injuries[`id:${aC.team?.id}`] || injuries[`abbr:${aT.abbr}`] || []).map(x => ({ side: "away", team: aT.short, abbr: aT.abbr, ...x }));

      const state = String(ev.status?.type?.state || "pre").toLowerCase();
      const statusZh = translateStatus(ev.status?.type?.shortDetail || ev.status?.type?.description, state);

      const g = enrichGame({
        game_id: String(ev.id),
        start_time_tw: utcIsoToTw(ev.date),
        status: statusZh,
        home_team: hT.full, home_abbr: hT.abbr,
        home_record: getRec(hC, "total") || "0-0", home_home_record: getRec(hC, "home") || "-", home_last10: hSt.last10 || "-",
        away_team: aT.full, away_abbr: aT.abbr,
        away_record: getRec(aC, "total") || "0-0", away_away_record: getRec(aC, "road") || "-", away_last10: aSt.last10 || "-",
        home_b2b: hR.b2b, away_b2b: aR.b2b,
        ref_spread: refSpread, ref_over_under: refOu, odds_details: detailsZh,
        injuries: [...hInj, ...aInj],
        raw: {
          home_short: hT.short, away_short: aT.short, game_state: state,
          home_score: hC.score != null && hC.score !== "" ? parseInt(hC.score, 10) : null,
          away_score: aC.score != null && aC.score !== "" ? parseInt(aC.score, 10) : null,
          home_linescores: (hC.linescores || []).map(x => Math.round(Number(x.value))),
          away_linescores: (aC.linescores || []).map(x => Math.round(Number(x.value))),
          home_point_diff: hSt.point_diff ?? null, away_point_diff: aSt.point_diff ?? null,
          home_ppg: hSt.ppg ?? null, away_ppg: aSt.ppg ?? null,
          home_opp_ppg: hSt.opp_ppg ?? null, away_opp_ppg: aSt.opp_ppg ?? null,
          home_streak: hSt.streak || "", away_streak: aSt.streak || "",
          home_rest_days: hR.rest, away_rest_days: aR.rest, home_3in4: hR.t3in4, away_3in4: aR.t3in4,
          open_spread: primary.open_spread ?? null, bookmakers: books,
        },
      });
      games.push(g);
    }

    const nowStr = nowTwStr();
    if (games.length) {
      try { localStorage.setItem(`nba_cache_${mode}`, JSON.stringify({ updated_at: nowStr, games })); } catch {}
    }
    const liveCnt = games.filter(g => g.raw.game_state === "in").length;
    const finalCnt = games.filter(g => g.raw.game_state === "post").length;
    const bookTag = Object.keys(multiRes.map).length ? "｜多莊家賠率" : "｜ESPN/DraftKings 賠率";
    const warn = multiRes.warn ? `（${multiRes.warn}）` : "";
    return {
      source: "espn_live",
      message: games.length ? `已更新 ${slateDate} 共 ${games.length} 場（進行中 ${liveCnt}/結束 ${finalCnt}）${bookTag}${warn}｜${nowStr.slice(11)}` : `目前無 ${slateDate} 排定賽程，可切「明日盤口」或「模擬模式」`,
      games,
    };
  } catch (err) {
    // 斷網自動降級載入本機快取
    try {
      const cached = JSON.parse(localStorage.getItem(`nba_cache_${mode}`) || localStorage.getItem("nba_cache_today") || "null");
      if (cached && Array.isArray(cached.games) && cached.games.length) {
        return { source: "sqlite_cache", message: `網路逾時，已載入本機快取（${cached.games.length} 場，更新於 ${cached.updated_at}）`, games: cached.games };
      }
    } catch {}
    return { source: "empty", message: `連線異常（${err.message}），可切換「模擬模式」預覽功能`, games: [] };
  }
}

function enrichGame(g) {
  return {
    ...g,
    injury_suggestion: estimateInjurySuggestion(g.injuries || []),
    bookmaker_evals: evaluateBookmakersList(g),
  };
}

// =========================================================================
// UI 狀態與互動控制
// =========================================================================
let currentMode = "today";
let gamesData = [];
let currentGame = null;
let activeBook = null;
let betSide = "auto";
let autoRefreshTimer = null;

function fmtStreak(s) {
  const m = String(s || "").trim().toUpperCase().match(/^([WL])(\d+)$/);
  return m ? (m[1] === "W" ? `${m[2]}連勝` : `${m[2]}連敗`) : "-";
}
function fmtNum(v, signed = false) {
  if (v === null || v === undefined || v === "") return "--";
  const n = Number(v);
  if (Number.isNaN(n)) return "--";
  return signed && n > 0 ? `+${n.toFixed(1)}` : n.toFixed(1);
}

function setStatus(source, msg) {
  const pill = document.getElementById("sourcePill");
  document.getElementById("statusText").textContent = msg;
  const map = { espn_live: ["ESPN 即時", "live"], sqlite_cache: ["本機快取", "cache"], demo: ["模擬模式", "demo"], empty: ["離線", "empty"], loading: ["更新中...", ""] };
  const [label, cls] = map[source] || ["狀態", ""];
  pill.textContent = label;
  pill.className = "source-pill " + cls;
}

function switchMode(mode) {
  currentMode = mode;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.mode === mode));
  closeDetail();
  loadGames(mode);
}

async function loadGames(mode) {
  setStatus("loading", "正在直連 ESPN 抓取即時比分、傷病、休兵天數與莊家賠率...");
  const res = await fetchSlateDirect(mode);
  gamesData = res.games || [];
  setStatus(res.source, res.message);
  renderGamesList();
  if (currentGame) {
    const upd = gamesData.find(g => g.game_id === currentGame.game_id);
    if (upd) openDetail(upd, true);
  }
}

function renderGamesList() {
  const wrap = document.getElementById("gamesList");
  if (!gamesData.length) {
    wrap.innerHTML = `<div class="loading-box">此時段暫無排定賽程。<br/>可點上方「明日盤口賽程」或「模擬模式」。</div>`;
    return;
  }
  wrap.innerHTML = gamesData.map(g => {
    const raw = g.raw || {};
    const state = raw.game_state || "pre";
    const hasScore = (state === "in" || state === "post") && raw.away_score !== null && raw.home_score !== null;
    const statusCls = state === "in" ? "in" : (state === "post" ? "post" : "pre");
    const statusLabel = state === "in" ? `● LIVE ${g.status}` : g.status;
    const timeShort = (g.start_time_tw || "").replace(" (台灣時間)", "");

    const badges = [];
    if (g.odds_details) badges.push(`<span class="badge yellow">${g.odds_details}</span>`);
    if (g.away_b2b) badges.push(`<span class="badge red">${raw.away_short || "客"} B2B</span>`);
    if (g.home_b2b) badges.push(`<span class="badge red">${raw.home_short || "主"} B2B</span>`);
    if (g.home_abbr === "DEN") badges.push(`<span class="badge yellow">丹佛高海拔</span>`);

    const topEval = (g.bookmaker_evals || [])[0];
    let evBadge = `<span class="badge">點入分析 →</span>`;
    if (topEval && topEval.ev_percent != null) {
      evBadge = `<span class="badge ${topEval.ev_percent > 0 ? "green" : "red"}">最佳 EV ${topEval.ev_percent > 0 ? "+" : ""}${topEval.ev_percent.toFixed(1)}%</span>`;
    }

    return `
      <article class="game-card ${state === "in" ? "live" : ""}" onclick="openDetailById('${g.game_id}')">
        <div class="gc-head"><span class="status-tag ${statusCls}">${statusLabel}</span><span>${timeShort}</span></div>
        <div class="gc-teams">
          <div class="team-row">
            <div class="team-left"><span class="role-tag">客</span><span class="team-name">${g.away_team}</span><span class="team-rec">${g.away_record || ""}</span></div>
            <span class="team-score ${hasScore ? "" : "muted"}">${hasScore ? raw.away_score : "客"}</span>
          </div>
          <div class="team-row">
            <div class="team-left"><span class="role-tag">主</span><span class="team-name">${g.home_team}</span><span class="team-rec">${g.home_record || ""}</span></div>
            <span class="team-score ${hasScore ? "" : "muted"}">${hasScore ? raw.home_score : "主"}</span>
          </div>
        </div>
        <div class="gc-foot"><div class="badges">${badges.join("") || '<span class="badge">無疲勞警示</span>'}</div>${evBadge}</div>
      </article>`;
  }).join("");
}

function openDetailById(gid) {
  const g = gamesData.find(x => x.game_id === gid);
  if (g) openDetail(g, false);
}

function openDetail(g, keepInputs) {
  currentGame = g;
  const raw = g.raw || {};
  document.getElementById("listView").classList.add("hidden");
  document.getElementById("detailView").classList.add("open");
  if (!keepInputs) window.scrollTo({ top: 0, behavior: "instant" });

  document.getElementById("detailStartTime").textContent = g.start_time_tw || "";
  document.getElementById("dAwayName").textContent = g.away_team;
  document.getElementById("dAwaySub").textContent = `客隊 ${g.away_record || "-"} ｜ 客場 ${g.away_away_record || "-"}`;
  document.getElementById("dHomeName").textContent = g.home_team;
  document.getElementById("dHomeSub").textContent = `主隊 ${g.home_record || "-"} ｜ 主場 ${g.home_home_record || "-"}`;

  const state = raw.game_state || "pre";
  const hasScore = (state === "in" || state === "post") && raw.away_score !== null && raw.home_score !== null;
  document.getElementById("dScoreBig").textContent = hasScore ? `${raw.away_score} : ${raw.home_score}` : "VS";
  const stEl = document.getElementById("dLiveStatus");
  stEl.textContent = state === "in" ? `● LIVE ${g.status}` : (state === "post" ? `最終比分｜${g.status}` : g.status);
  stEl.style.color = state === "in" ? "var(--red)" : (state === "post" ? "var(--green)" : "var(--text-sec)");

  const lsWrap = document.getElementById("linescoreWrap");
  const aLs = raw.away_linescores || [], hLs = raw.home_linescores || [];
  if (aLs.length && hLs.length) {
    const cols = Math.max(aLs.length, hLs.length);
    const qHdr = Array.from({ length: cols }, (_, i) => `<th>${i < 4 ? "Q" + (i + 1) : "OT" + (i - 3)}</th>`).join("");
    const aCells = Array.from({ length: cols }, (_, i) => `<td>${aLs[i] ?? "-"}</td>`).join("");
    const hCells = Array.from({ length: cols }, (_, i) => `<td>${hLs[i] ?? "-"}</td>`).join("");
    lsWrap.innerHTML = `<table><thead><tr><th class="left">各節</th>${qHdr}<th>總分</th></tr></thead><tbody>
      <tr><td class="left">${raw.away_short}</td>${aCells}<td style="color:var(--yellow);font-weight:800">${raw.away_score}</td></tr>
      <tr><td class="left">${raw.home_short}</td>${hCells}<td style="color:var(--yellow);font-weight:800">${raw.home_score}</td></tr>
    </tbody></table>`;
    lsWrap.style.display = "block";
  } else { lsWrap.style.display = "none"; }

  const bArr = [];
  if (g.home_b2b) bArr.push(`<span class="badge red">主隊 ${raw.home_short} B2B (-1.5)</span>`);
  if (g.away_b2b) bArr.push(`<span class="badge red">客隊 ${raw.away_short} B2B (-2.5)</span>`);
  if (raw.home_3in4) bArr.push(`<span class="badge yellow">${raw.home_short} 4天3戰 (-1.0)</span>`);
  if (raw.away_3in4) bArr.push(`<span class="badge yellow">${raw.away_short} 4天3戰 (-1.0)</span>`);
  if (g.home_abbr === "DEN") bArr.push(`<span class="badge yellow">丹佛高海拔 (+0.8)</span>`);
  if (raw.home_rest_days != null && raw.away_rest_days != null) bArr.push(`<span class="badge">休兵：主${raw.home_rest_days}天 / 客${raw.away_rest_days}天</span>`);
  if (raw.open_spread != null && g.ref_spread != null && raw.open_spread !== g.ref_spread) bArr.push(`<span class="badge blue">盤口異動 ${fmtNum(raw.open_spread, true)} → ${fmtNum(g.ref_spread, true)}</span>`);
  document.getElementById("dBadges").innerHTML = bArr.join("") || `<span class="badge">雙方無特別疲勞警示</span>`;

  document.getElementById("dStatsBody").innerHTML = `
    <tr><td class="left" style="font-weight:800">${raw.away_short} (客)</td><td>${g.away_record}</td><td>${g.away_away_record}</td><td>${g.away_last10}</td><td>${fmtNum(raw.away_ppg)}</td><td>${fmtNum(raw.away_opp_ppg)}</td><td>${fmtNum(raw.away_point_diff, true)}</td><td>${fmtStreak(raw.away_streak)} / 休${raw.away_rest_days ?? "?"}天</td></tr>
    <tr><td class="left" style="font-weight:800">${raw.home_short} (主)</td><td>${g.home_record}</td><td>${g.home_home_record}</td><td>${g.home_last10}</td><td>${fmtNum(raw.home_ppg)}</td><td>${fmtNum(raw.home_opp_ppg)}</td><td>${fmtNum(raw.home_point_diff, true)}</td><td>${fmtStreak(raw.home_streak)} / 休${raw.home_rest_days ?? "?"}天</td></tr>`;

  const inj = g.injuries || [];
  const sug = g.injury_suggestion || { home: 0, away: 0 };
  document.getElementById("dInjTitle").textContent = `傷病情報（${inj.length} 筆｜建議 主-${sug.home} / 客-${sug.away}）`;
  document.getElementById("dInjList").innerHTML = inj.length
    ? inj.slice(0, 18).map(it => `• [${it.team || it.abbr}] <b>${it.player}</b>${it.position ? "(" + it.position + ")" : ""} - ${it.status}`).join("<br/>")
    : "目前雙方無回報傷病名單。";

  loadGameDetailStats(g);

  if (!keepInputs) {
    document.getElementById("chkHomeB2B").checked = !!g.home_b2b;
    document.getElementById("chkAwayB2B").checked = !!g.away_b2b;
    document.getElementById("inpHomeInj").value = "0.0";
    document.getElementById("inpAwayInj").value = "0.0";
    betSide = "auto";
    document.querySelectorAll(".seg-btn").forEach(b => b.classList.toggle("active", b.dataset.side === "auto"));
    document.getElementById("calcError").textContent = "";

    renderBookmakers(g.bookmaker_evals || []);
    const best = (g.bookmaker_evals || [])[0];
    if (best && best.home_spread != null) applyBookmaker(best, false);
    else {
      activeBook = null;
      document.getElementById("inpSpread").value = g.ref_spread ?? "";
      document.getElementById("inpTotal").value = g.ref_over_under ?? "";
      document.getElementById("inpOdds").value = "1.75";
      if (g.ref_spread != null) recalculate(false, true);
      else resetResultUI("此場尚無開盤資訊，請手動填入「主隊讓分盤」與「賠率」後點擊即時計算。");
    }
  }
}

async function loadGameDetailStats(g) {
  const box = document.getElementById("dAdvanced");
  if (g.game_id.startsWith("DEMO_")) {
    box.textContent = "進階攻防（模擬）：投籃 48.5% vs 46.2% ｜ 三分 37.8% vs 35.1% ｜ 籃板 45.2 vs 43.1 ｜ 助攻 28.4 vs 25.8 ｜ ESPN BPI 主隊勝率 61.5%";
    return;
  }
  box.textContent = "正在載入進階攻防數據（投籃% / 三分% / 籃板 / 助攻 / 失誤 / BPI 勝率）...";
  try {
    const d = await fetchJson(`${CFG.ESPN_SUMMARY}?event=${encodeURIComponent(g.game_id)}`, 8000);
    if (!currentGame || currentGame.game_id !== g.game_id) return;
    const ts = {};
    for (const te of d.boxscore?.teams || []) {
      const t = translateTeam(te.team?.abbreviation, te.team?.displayName);
      const m = {};
      for (const s of te.statistics || []) if (s.name && s.displayValue) m[s.name] = s.displayValue;
      ts[t.abbr] = m;
    }
    const aSt = ts[g.away_abbr] || {}, hSt = ts[g.home_abbr] || {};
    const parts = [];
    if (Object.keys(aSt).length || Object.keys(hSt).length) {
      parts.push(`投籃%：${g.raw.away_short} ${aSt.fieldGoalPct ?? "-"}% vs ${g.raw.home_short} ${hSt.fieldGoalPct ?? "-"}%`);
      parts.push(`三分%：${aSt.threePointFieldGoalPct ?? "-"}% vs ${hSt.threePointFieldGoalPct ?? "-"}%`);
      parts.push(`籃板：${aSt.avgRebounds ?? "-"} vs ${hSt.avgRebounds ?? "-"}`);
      parts.push(`助攻：${aSt.avgAssists ?? "-"} vs ${hSt.avgAssists ?? "-"}`);
      parts.push(`失誤：${aSt.avgTotalTurnovers ?? "-"} vs ${hSt.avgTotalTurnovers ?? "-"}`);
    }
    const bpi = d.predictor?.homeTeam?.gameProjection;
    if (bpi != null) parts.push(`ESPN BPI 主隊勝率：${Number(bpi).toFixed(1)}%`);
    const ser = d.seasonseries?.[0]?.seriesScore || d.seasonseries?.[0]?.summary;
    if (ser) parts.push(`本季交手：${ser}`);
    box.textContent = parts.length ? "進階攻防：" + parts.join(" ｜ ") : "暫無此場詳細攻防統計。";
  } catch {
    box.textContent = "進階攻防數據載入逾時，不影響主計算。";
  }
}

function renderBookmakers(evals) {
  const box = document.getElementById("dBookmakers");
  const hasKey = !!(localStorage.getItem("nba_the_odds_api_key") || "").trim();
  document.getElementById("dOddsHint").textContent = hasKey ? "已啟用 Bet365 等多莊家" : "內建 DraftKings（點右上設定 Bet365）";
  if (!evals.length) {
    box.innerHTML = `<div style="font-size:12px;color:var(--text-muted);padding:4px 0;">此場目前無開盤資訊，請於下方手動輸入讓分盤與賠率。</div>`;
    return;
  }
  window._currentBookEvals = evals;
  box.innerHTML = evals.slice(0, 6).map((b, idx) => {
    const isBest = idx === 0 && (b.ev_percent ?? -1) > 0;
    const evColor = (b.ev_percent ?? -1) > 0 ? "var(--green)" : "var(--red)";
    const evTxt = b.ev_percent != null ? `${b.ev_percent > 0 ? "+" : ""}${b.ev_percent.toFixed(2)}%` : "--";
    const oddsPair = (b.home_spread_odds && b.away_spread_odds)
      ? `主 ${b.home_spread_odds.toFixed(2)} / 客 ${b.away_spread_odds.toFixed(2)}`
      : (b.best_odds ? `賠率 ${b.best_odds.toFixed(2)}` : "--");
    return `
      <div class="bm-row ${isBest ? "best" : ""}">
        <div class="bm-info">
          <div class="bm-name">${b.bookmaker} ${isBest ? "★最佳" : ""}</div>
          <div class="bm-sub">主讓 ${fmtNum(b.home_spread, true)} ｜ ${oddsPair} ｜ ${b.best_side_label}</div>
        </div>
        <div class="bm-right">
          <div><div class="bm-ev" style="color:${evColor}">${evTxt}</div><div style="font-size:10px;color:var(--text-muted)">Edge ${fmtNum(b.edge, true)}</div></div>
          <button class="mini-btn" onclick="applyBookmaker(window._currentBookEvals[${idx}], false)">套用</button>
        </div>
      </div>`;
  }).join("");
}

function applyBookmaker(item, saveLog) {
  activeBook = item;
  if (item.home_spread != null) document.getElementById("inpSpread").value = item.home_spread;
  if (item.over_under != null) document.getElementById("inpTotal").value = item.over_under;
  if (item.best_odds != null) document.getElementById("inpOdds").value = item.best_odds.toFixed(2);
  recalculate(saveLog, false);
}

function applyInjurySuggestion() {
  if (!currentGame) return;
  const sug = currentGame.injury_suggestion || { home: 0, away: 0 };
  document.getElementById("inpHomeInj").value = sug.home.toFixed(1);
  document.getElementById("inpAwayInj").value = sug.away.toFixed(1);
  recalculate(false, false);
}

function setBetSide(side) {
  betSide = side;
  document.querySelectorAll(".seg-btn").forEach(b => b.classList.toggle("active", b.dataset.side === side));
  recalculate(false, false);
}

function recalculate(saveLog, useManualOdds) {
  if (!currentGame) return;
  const errEl = document.getElementById("calcError");
  const spRaw = document.getElementById("inpSpread").value.trim();
  const odRaw = document.getElementById("inpOdds").value.trim();
  const totRaw = document.getElementById("inpTotal").value.trim();
  if (!spRaw) { errEl.textContent = "請先輸入「主隊讓分盤」（例如 -5.5 或 +3.5）"; return; }
  const spread = Number(spRaw), odds = Number(odRaw);
  if (Number.isNaN(spread)) { errEl.textContent = "主隊讓分盤必須為有效數字"; return; }
  if (useManualOdds && (Number.isNaN(odds) || odds <= 1.0)) { errEl.textContent = "小數賠率必須大於 1.00（例如 1.90）"; return; }

  errEl.textContent = "";
  const bmRaw = activeBook?.raw_book || {};
  const opts = {
    home_b2b: document.getElementById("chkHomeB2B").checked,
    away_b2b: document.getElementById("chkAwayB2B").checked,
    home_injury_penalty: Number(document.getElementById("inpHomeInj").value || 0),
    away_injury_penalty: Number(document.getElementById("inpAwayInj").value || 0),
    market_spread: spread,
    market_total: totRaw ? Number(totRaw) : null,
    decimal_odds: Number.isNaN(odds) ? CFG.DEFAULT_ODDS : odds,
    home_spread_odds: bmRaw.home_spread_odds ?? null,
    away_spread_odds: bmRaw.away_spread_odds ?? null,
    over_odds: bmRaw.over_odds ?? null,
    under_odds: bmRaw.under_odds ?? null,
    bet_side: betSide,
    odds_source: useManualOdds ? "手動輸入" : (activeBook ? activeBook.bookmaker : "莊家即時賠率"),
    use_manual_odds: useManualOdds,
  };

  try {
    const r = evaluateGame(currentGame, opts);
    if (!useManualOdds) document.getElementById("inpOdds").value = r.decimal_odds.toFixed(2);
    renderPrediction(r);
    renderBookmakers(evaluateBookmakersList(currentGame, opts));
    if (saveLog) {
      try {
        const logs = JSON.parse(localStorage.getItem("nba_analysis_logs") || "[]");
        logs.unshift({ time: nowTwStr(), matchup: `${currentGame.raw.away_short}@${currentGame.raw.home_short}`, side: r.evaluated_side_label, ev: r.ev_percent.toFixed(2), kelly: r.kelly_fraction_pct.toFixed(2) });
        localStorage.setItem("nba_analysis_logs", JSON.stringify(logs.slice(0, 50)));
      } catch {}
      errEl.style.color = "var(--green)";
      errEl.textContent = "✓ 已完成試算並存於手機紀錄！";
      setTimeout(() => { errEl.textContent = ""; errEl.style.color = "var(--red)"; }, 2200);
    }
  } catch (e) {
    errEl.textContent = e.message || "計算失敗";
  }
}

function renderPrediction(r) {
  const homeShort = currentGame?.raw?.home_short || "主隊";
  document.getElementById("mMargin").textContent = `${homeShort} ${fmtNum(r.predicted_margin, true)}`;
  document.getElementById("mMarginSub").textContent = `公平盤 ${fmtNum(r.predicted_spread, true)} ｜ 獨贏 ${(r.home_ml_win_probability * 100).toFixed(1)}%`;

  const edgeEl = document.getElementById("mEdge");
  edgeEl.textContent = `${fmtNum(r.edge, true)} 分`;
  edgeEl.style.color = r.is_notable_edge ? (r.ev_percent > 0 ? "var(--green)" : "var(--yellow)") : (r.edge > 0 ? "var(--white)" : "var(--red)");
  document.getElementById("mEdgeSub").textContent = `${r.evaluated_side_label} ${r.is_notable_edge ? "★值得關注" : ""}`;

  const evEl = document.getElementById("mEv");
  evEl.textContent = `${r.ev_percent > 0 ? "+" : ""}${r.ev_percent.toFixed(2)}%`;
  evEl.style.color = r.ev_percent > 0 ? "var(--green)" : "var(--red)";
  document.getElementById("mEvSub").textContent = `勝率 ${(r.win_probability * 100).toFixed(1)}% ｜ 賠率 ${r.decimal_odds.toFixed(2)}`;

  const kEl = document.getElementById("mKelly");
  kEl.textContent = `${r.kelly_fraction_pct.toFixed(2)}%`;
  kEl.style.color = r.kelly_fraction_pct > 0 ? "var(--yellow)" : "var(--red)";
  document.getElementById("mKellySub").textContent = r.kelly_fraction_pct > 0 ? "1/4 保守凱利資金比例" : "EV ≤ 0，建議觀望";

  document.getElementById("resultBanner").className = "banner " + r.signal_level;
  const recEl = document.getElementById("bRec");
  recEl.textContent = `結論：${r.recommendation} → ${r.evaluated_side_label}（${r.odds_source} ${r.decimal_odds.toFixed(2)}）`;
  recEl.style.color = r.signal_level === "positive" ? "var(--green)" : (r.signal_level === "warning" ? "var(--yellow)" : "var(--red)");

  const totEl = document.getElementById("bTotal");
  if (r.predicted_total != null && r.total_edge != null && r.total_ev_percent != null) {
    totEl.textContent = `大小分：預測 ${r.predicted_total.toFixed(1)} vs 盤口 ${r.market_total.toFixed(1)} → ${r.total_side_label} ｜ EV ${r.total_ev_percent > 0 ? "+" : ""}${r.total_ev_percent.toFixed(2)}% ｜ 1/4 凱利 ${r.total_kelly_pct.toFixed(2)}%`;
    totEl.style.color = r.total_ev_percent > 0 ? "var(--green)" : "var(--text-sec)";
  } else if (r.predicted_total != null) {
    totEl.textContent = `大小分模型推估總分：${r.predicted_total.toFixed(1)} 分（填入盤口大小分即可算大小分 EV%）`;
    totEl.style.color = "var(--text-sec)";
  } else {
    totEl.textContent = "大小分模型：尚無場均得失分數據。";
  }

  const alt = r.altitude_adj ? `+海拔${fmtNum(r.altitude_adj, true)}` : "";
  document.getElementById("bBreak").textContent =
    `全因子拆解（${r.strength_method}）：實力(主${fmtNum(r.home_strength, true)}/客${fmtNum(r.away_strength, true)}) ｜ 主客分化${fmtNum(r.split_adj, true)} ｜ 連勝動能${fmtNum(r.momentum_adj, true)} ｜ 主場${fmtNum(r.home_court_adj, true)}${alt} ｜ B2B(主${fmtNum(r.home_b2b_adj, true)}/客${fmtNum(r.away_b2b_adj, true)}) ｜ 4天3戰${fmtNum(r.fatigue_3in4_adj, true)} ｜ 休兵差${fmtNum(r.rest_adj, true)} ｜ 傷兵(主${fmtNum(r.home_injury_adj, true)}/客${fmtNum(r.away_injury_adj, true)})`;
}

function resetResultUI(msg) {
  ["mMargin", "mEdge", "mEv", "mKelly", "mMarginSub", "mEdgeSub", "mEvSub", "mKellySub"].forEach(id => document.getElementById(id).textContent = "--");
  document.getElementById("resultBanner").className = "banner";
  document.getElementById("bRec").textContent = msg;
  document.getElementById("bRec").style.color = "var(--text-sec)";
  document.getElementById("bTotal").textContent = "大小分模型預測：--";
  document.getElementById("bBreak").textContent = "全因子模型拆解：--";
}

function closeDetail() {
  currentGame = null;
  activeBook = null;
  document.getElementById("detailView").classList.remove("open");
  document.getElementById("listView").classList.remove("hidden");
}

function toggleAutoRefresh() {
  const btn = document.getElementById("btnAutoRefresh");
  if (autoRefreshTimer) {
    clearInterval(autoRefreshTimer);
    autoRefreshTimer = null;
    btn.classList.remove("active");
  } else {
    btn.classList.add("active");
    autoRefreshTimer = setInterval(() => { if (currentMode !== "demo") loadGames(currentMode); }, 60000);
  }
}

function openSettings() {
  document.getElementById("settingsModal").classList.add("open");
  const k = (localStorage.getItem("nba_the_odds_api_key") || "").trim();
  document.getElementById("inpApiKey").value = k;
  document.getElementById("settingsStatus").textContent = k ? "目前已啟用多莊家 API Key（留空按儲存可清空）。" : "目前使用免金鑰 ESPN/DraftKings 即時盤口。";
}
function closeSettings() { document.getElementById("settingsModal").classList.remove("open"); }
function saveSettings() {
  const k = document.getElementById("inpApiKey").value.trim();
  localStorage.setItem("nba_the_odds_api_key", k);
  closeSettings();
  loadGames(currentMode);
}

bootstrapAppWithLicense();
