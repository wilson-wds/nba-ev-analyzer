/**
 * NBA 即時比分與運彩多莊家期望值（EV）分析儀 v2.0 — GitHub Pages 純前端獨立版
 * 直接由手機瀏覽器串接 ESPN 公開 CORS API 與選配 The Odds API（Bet365 / Pinnacle），
 * 並以本機 localStorage 提供離線快取降級，免後端伺服器即可 24 小時永久秒開。
 */

const CFG = {
  HOME_COURT: 2.0,
  DENVER_ALT: 0.8,
  UTAH_ALT: 0.4,
  B2B_HOME: -1.5,
  B2B_AWAY: -2.5,
  THREE_IN_FOUR: -1.0,
  REST_PER_DAY: 0.45,
  REST_CAP: 1.2,
  STREAK_PER_GAME: 0.18,
  STREAK_CAP: 1.0,
  SPLIT_WEIGHT: 4.0,
  SPLIT_CAP: 1.8,
  // 18 因素擴充模型權重與上限（與 Python config.py 100% 同步）
  LINE_MOVE_WEIGHT: 0.25, LINE_MOVE_CAP: 1.0,
  ROTATION_PER_OUT: -0.35, ROTATION_CAP: 1.2,
  REF_HOME_CAP: 0.6, REF_TOTAL_CAP: 1.8,
  PACE_CAP: 0.6,
  FG_WEIGHT: 0.22, FG_CAP: 1.0,
  THREE_WEIGHT: 0.18, THREE_CAP: 0.9,
  TOV_WEIGHT: 0.35, TOV_CAP: 1.0,
  REB_WEIGHT: 0.20, REB_CAP: 0.9,
  FT_WEIGHT: 0.08, FT_CAP: 0.6,
  H2H_PER_WIN: 0.30, H2H_CAP: 0.8,
  TRAVEL_LONG_KM: 1500, TRAVEL_CAP: 1.4,
  EDGE_ALERT: 2.0,
  KELLY_FRACTION: 0.25,
  LOGISTIC_SCALE: 8.5,
  MARKET_EDGE_SHRINKAGE: 0.55,
  MIN_CONFIDENCE_FOR_POSITIVE: 60,
  TOTAL_LOGISTIC_SCALE: 10.0,
  DEFAULT_ODDS: 1.75,
  TW_PARLAY_JSON_URL: "./data/tw_sports_parlay.json",
  TW_PARLAY_MAX_AGE_HOURS: 12,
  SPORT_ZH: {
    nba: "籃球", basketball: "籃球", soccer: "足球", baseball: "棒球",
    hockey: "冰球", tennis: "網球", badminton: "羽球", volleyball: "排球",
    football: "美式足球", esports: "電競", other: "其他運動",
  },
  ESPN_SCOREBOARD: "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard",
  ESPN_STANDINGS: "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings",
  ESPN_INJURIES: "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries",
  ESPN_SUMMARY: "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary",
  THE_ODDS_API: "https://api.the-odds-api.com/v4/sports/basketball_nba/odds",
  PREFERRED_BOOKS: ["bet365", "pinnacle", "draftkings", "fanduel", "betmgm", "williamhill_us", "caesars", "bovada"],
  // 足球四大聯賽設定（英超／西甲／德甲／義甲）
  SOCCER_LEAGUES: {
    "eng.1": { name: "英超", oddsSport: "soccer_epl", avg: 1.48, homeMult: 1.11, awayMult: 0.91 },
    "esp.1": { name: "西甲", oddsSport: "soccer_spain_la_liga", avg: 1.35, homeMult: 1.13, awayMult: 0.90 },
    "ger.1": { name: "德甲", oddsSport: "soccer_germany_bundesliga", avg: 1.58, homeMult: 1.12, awayMult: 0.91 },
    "ita.1": { name: "義甲", oddsSport: "soccer_italy_serie_a", avg: 1.36, homeMult: 1.11, awayMult: 0.91 },
  },
  SOCCER_ORDER: ["eng.1", "esp.1", "ger.1", "ita.1"],
  SOCCER_EDGE_ALERT: 0.25,
  SOCCER_CONG_HOME: -0.18,
  SOCCER_CONG_AWAY: -0.22,
  SOCCER_RHO: -0.08,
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

function isProUnlocked() {
  return !!(currentLicenseStatus && currentLicenseStatus.valid);
}

function isGameUnlocked(g) {
  if (isProUnlocked()) return true;
  if (!g || !gamesData.length) return false;
  return String(g.game_id) === String(gamesData[0].game_id);
}

function updateModeStatusBar() {
  const bar = document.getElementById("modeStatusBar");
  const txt = document.getElementById("modeStatusText");
  const btn = document.getElementById("btnModeUnlock");
  const pill = document.getElementById("btnLicensePill");
  if (isProUnlocked()) {
    const st = currentLicenseStatus;
    if (bar) { bar.style.background = "#102116"; bar.style.borderColor = "var(--green)"; }
    if (txt) { txt.style.color = "var(--green)"; txt.textContent = `✓ 已開通完整版（${st.expires_at_tw}${st.remaining_days != null ? "・剩" + st.remaining_days + "天" : ""}）`; }
    if (btn) { btn.textContent = "授權狀態"; btn.className = "mini-btn sec"; }
    if (pill) pill.textContent = st.badge || "🔑 完整版";
  } else {
    if (bar) { bar.style.background = "#1d1a0f"; bar.style.borderColor = "var(--yellow)"; }
    if (txt) { txt.style.color = "var(--yellow)"; txt.textContent = "目前為體驗模式（免費瀏覽賽程＋第 1 場完整示範）"; }
    if (btn) { btn.textContent = "🔓 立即開通完整版"; btn.className = "mini-btn"; }
    if (pill) pill.textContent = "🔓 體驗中";
  }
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
    updateModeStatusBar();
    closeLicenseModal();
    renderGamesList();
    if (currentGame) openDetail(currentGame, false);
    else if (!gamesData.length) loadGames(currentMode);
  } else {
    stEl.style.color = "var(--red)";
    stEl.textContent = `✗ ${res.reason}`;
  }
}

function openLicenseModal(promptMsg = "") {
  const modal = document.getElementById("licenseModal");
  modal.classList.add("open");
  const isPro = isProUnlocked();
  const st = currentLicenseStatus || { machine_code: getOrCreateMobileDeviceCode(), expires_at_tw: "尚未開通", note: "", time_source: "" };
  const titleEl = document.getElementById("licModalTitle");
  if (titleEl) titleEl.textContent = isPro ? "✓ 已開通完整版 — 授權狀態與續約" : "🔒 開通完整版（輸入開通碼立即解鎖）";
  const pEl = document.getElementById("licModalPrompt");
  if (pEl) pEl.textContent = promptMsg || (isPro ? "目前為完整版授權，全場次數據與功能皆已解鎖。" : "輸入開通碼即可解鎖當日全場次進階分析與匯出功能！");
  const noteHtml = st.note ? `<br/>買家備註：<b>${st.note}</b>` : "";
  const remHtml = st.remaining_days != null ? `（剩餘 ${st.remaining_days} 天）` : "";
  document.getElementById("licModalInfo").innerHTML =
    `裝置識別碼：<b>${st.machine_code || getOrCreateMobileDeviceCode()}</b><br/>目前狀態：<b>${isPro ? (st.expires_at_tw + " " + remHtml) : "體驗模式（尚未開通）"}</b>${noteHtml}`;
  document.getElementById("modalTokenInput").value = "";
  document.getElementById("licModalStatus").textContent = "";
}
function closeLicenseModal() { document.getElementById("licenseModal").classList.remove("open"); }

async function bootstrapAppWithLicense() {
  const code = getOrCreateMobileDeviceCode();
  const gateCodeEl = document.getElementById("gateMachineCode");
  if (gateCodeEl) gateCodeEl.textContent = code;
  // 解除啟動門檻：不論是否已授權皆直接關閉門禁層並載入賽程列表
  const gate = document.getElementById("licenseGate");
  if (gate) gate.classList.add("unlocked");

  const saved = localStorage.getItem("nba_license_token_v1") || "";
  if (saved) {
    const res = await verifyLicenseTokenClient(saved, true);
    currentLicenseStatus = res;
  } else {
    currentLicenseStatus = { valid: false, machine_code: code, reason: "體驗模式" };
  }
  updateModeStatusBar();
  loadGames("today");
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

const SOCCER_TEAM_EN = {
  "arsenal": ["兵工廠", "兵工廠"], "manchester city": ["曼徹斯特城", "曼城"],
  "liverpool": ["利物浦", "利物浦"], "chelsea": ["切爾西", "切爾西"],
  "manchester united": ["曼徹斯特聯", "曼聯"], "tottenham hotspur": ["托特納姆熱刺", "熱刺"],
  "newcastle united": ["紐卡索聯", "紐卡索"], "aston villa": ["阿斯頓維拉", "維拉"],
  "brighton & hove albion": ["布萊頓", "布萊頓"], "west ham united": ["西漢姆聯", "西漢姆"],
  "crystal palace": ["水晶宮", "水晶宮"], "brentford": ["布倫特福德", "布倫特福德"],
  "fulham": ["富勒姆", "富勒姆"], "everton": ["艾佛頓", "艾佛頓"],
  "nottingham forest": ["諾丁漢森林", "森林"], "afc bournemouth": ["伯恩茅斯", "伯恩茅斯"],
  "bournemouth": ["伯恩茅斯", "伯恩茅斯"], "wolverhampton wanderers": ["狼隊", "狼隊"],
  "leicester city": ["萊斯特城", "萊斯特城"], "ipswich town": ["伊普斯維奇", "伊普斯維奇"],
  "southampton": ["南安普頓", "南安普頓"], "leeds united": ["里茲聯", "里茲聯"],
  "burnley": ["伯恩利", "伯恩利"], "sunderland": ["桑德蘭", "桑德蘭"],
  "hull city": ["赫爾城", "赫爾城"], "coventry city": ["科芬特里", "科芬特里"],
  "real madrid": ["皇家馬德里", "皇馬"], "barcelona": ["巴塞隆納", "巴薩"],
  "atlético madrid": ["馬德里競技", "馬競"], "atletico madrid": ["馬德里競技", "馬競"],
  "athletic club": ["畢爾包競技", "畢爾包"], "real sociedad": ["皇家社會", "皇社"],
  "real betis": ["皇家貝提斯", "貝提斯"], "villarreal": ["比利亞雷亞爾", "黃潛"],
  "sevilla": ["塞維利亞", "塞維利亞"], "valencia": ["瓦倫西亞", "瓦倫西亞"],
  "girona": ["吉羅納", "吉羅納"], "celta vigo": ["塞爾塔維戈", "塞爾塔"],
  "osasuna": ["奧薩蘇納", "奧薩蘇納"], "rayo vallecano": ["巴列卡諾", "巴列卡諾"],
  "mallorca": ["馬略卡", "馬略卡"], "getafe": ["赫塔菲", "赫塔菲"],
  "alavés": ["阿拉維斯", "阿拉維斯"], "alaves": ["阿拉維斯", "阿拉維斯"],
  "espanyol": ["西班牙人", "西班牙人"], "levante": ["萊萬特", "萊萬特"],
  "elche": ["艾爾切", "艾爾切"], "racing santander": ["桑坦德競技", "桑坦德"],
  "deportivo": ["拉科魯尼亞", "拉科"], "málaga": ["馬拉加", "馬拉加"],
  "bayern munich": ["拜仁慕尼黑", "拜仁"], "bayer leverkusen": ["勒沃庫森", "藥廠"],
  "borussia dortmund": ["多特蒙德", "多特"], "rb leipzig": ["RB萊比錫", "萊比錫"],
  "eintracht frankfurt": ["法蘭克福", "法蘭克福"], "vfb stuttgart": ["斯圖加特", "斯圖加特"],
  "sc freiburg": ["弗萊堡", "弗萊堡"], "tsg hoffenheim": ["霍芬海姆", "霍芬海姆"],
  "werder bremen": ["文達不萊梅", "不萊梅"], "borussia mönchengladbach": ["門興格拉德巴赫", "門興"],
  "vfl wolfsburg": ["沃爾夫斯堡", "狼堡"], "1. fc union berlin": ["柏林聯", "柏林聯"],
  "fc augsburg": ["奧格斯堡", "奧格斯堡"], "mainz": ["美因茨", "美因茨"],
  "fc cologne": ["科隆", "科隆"], "hamburg sv": ["漢堡", "漢堡"],
  "schalke 04": ["沙爾克04", "沙爾克"], "sc paderborn 07": ["帕德博恩", "帕德博恩"],
  "sv elversberg": ["艾爾弗斯貝格", "艾爾弗斯"], "fc st. pauli": ["聖保利", "聖保利"],
  "internazionale": ["國際米蘭", "國米"], "inter milan": ["國際米蘭", "國米"],
  "ac milan": ["AC米蘭", "AC米蘭"], "juventus": ["尤文圖斯", "尤文"],
  "napoli": ["拿坡里", "拿坡里"], "atalanta": ["亞特蘭大", "亞特蘭大"],
  "as roma": ["羅馬", "羅馬"], "lazio": ["拉齊奧", "拉齊奧"],
  "fiorentina": ["佛倫提那", "佛倫提那"], "bologna": ["波隆那", "波隆那"],
  "torino": ["杜林", "杜林"], "udinese": ["烏迪內斯", "烏迪內斯"],
  "genoa": ["熱那亞", "熱那亞"], "cagliari": ["卡利亞里", "卡利亞里"],
  "lecce": ["萊切", "萊切"], "monza": ["蒙扎", "蒙扎"],
  "parma": ["帕爾馬", "帕爾馬"], "como": ["科莫", "科莫"],
  "venezia": ["威尼斯", "威尼斯"], "sassuolo": ["薩索羅", "薩索羅"],
  "frosinone": ["弗羅西諾內", "弗羅西諾內"], "empoli": ["恩波利", "恩波利"],
  "hellas verona": ["維羅納", "維羅納"],
};

function translateSoccerTeam(abbr = "", enName = "") {
  const a = String(abbr || "").trim().toUpperCase();
  const e = String(enName || "").trim().toLowerCase();
  let hit = SOCCER_TEAM_EN[e];
  if (!hit) {
    for (const [k, v] of Object.entries(SOCCER_TEAM_EN)) {
      if (k.length >= 5 && (e.includes(k) || k.includes(e))) { hit = v; break; }
    }
  }
  if (hit) return { full: hit[0], short: hit[1], abbr: a || e.slice(0, 3).toUpperCase() };
  const fb = enName || a || "未知球隊";
  return { full: fb, short: fb, abbr: a || fb.slice(0, 3).toUpperCase() };
}

function translateSoccerStatus(text = "", state = "") {
  const raw = String(text || "").trim();
  const low = raw.toLowerCase();
  if (!raw) return state === "post" ? "完場" : state === "in" ? "進行中" : "尚未開賽";
  if (low === "ft" || low.includes("full time") || low === "final") return "完場";
  if (low === "ht" || low.includes("halftime")) return "中場休息";
  if (low.includes("postponed")) return "延期";
  if (low.includes("scheduled") || state === "pre") return "尚未開賽";
  if (raw.includes("'")) return `進行中 ${raw}`;
  return raw;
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

const NBA_ARENAS = {
  ATL:[33.7573,-84.3963,1050,-5], BOS:[42.3662,-71.0621,20,-5], BKN:[40.6826,-73.9754,50,-5],
  CHA:[35.2251,-80.8392,750,-5], CHI:[41.8807,-87.6742,600,-6], CLE:[41.4965,-81.6882,650,-5],
  DAL:[32.7905,-96.8103,430,-6], DEN:[39.7487,-105.0077,5280,-7], DET:[42.3411,-83.0553,600,-5],
  GSW:[37.7680,-122.3877,15,-8], HOU:[29.7508,-95.3621,50,-6], IND:[39.7639,-86.1555,715,-5],
  LAC:[33.9445,-118.3426,130,-8], LAL:[34.0430,-118.2673,270,-8], MEM:[35.1382,-90.0505,260,-6],
  MIA:[25.7814,-80.1870,10,-5], MIL:[43.0451,-87.9172,610,-6], MIN:[44.9795,-93.2761,830,-6],
  NOP:[29.9490,-90.0821,5,-6], NYK:[40.7505,-73.9934,40,-5], OKC:[35.4634,-97.5151,1200,-6],
  ORL:[28.5392,-81.3839,95,-5], PHI:[39.9012,-75.1720,30,-5], PHX:[33.4457,-112.0712,1085,-7],
  POR:[45.5316,-122.6668,50,-8], SAC:[38.5802,-121.4997,30,-8], SAS:[29.4270,-98.4375,650,-6],
  TOR:[43.6435,-79.3791,250,-5], UTA:[40.7683,-111.9011,4226,-7], WAS:[38.8981,-77.0209,50,-5],
};
const NBA_REF_TENDENCY = {
  "scott foster":[0.25,0.8], "tony brothers":[0.20,1.1], "marc davis":[0.15,0.6],
  "zach zarba":[-0.10,-0.5], "bill kennedy":[0.10,0.4], "josh tiven":[0.15,0.5],
  "james capers":[0.05,-0.4], "david guthrie":[-0.05,-0.3], "ben taylor":[0.18,0.7],
  "curtis blair":[0.10,0.4], "eric dalen":[0.08,0.3], "ed malloy":[0.12,0.5],
  "kevin scott":[-0.08,-0.4], "sean wright":[0.05,0.3], "courtney kirkland":[0.12,0.6],
  "john goble":[-0.05,-0.2], "rodney mott":[0.10,0.5], "tre maddox":[-0.10,0.2],
};
function clamp18(v, lim) { return Math.max(-lim, Math.min(lim, v)); }
function normPct18(v) {
  if (v === null || v === undefined || v === "" || !Number.isFinite(Number(v))) return null;
  const n = Number(v);
  return (n > 0 && n <= 1) ? n * 100 : n;
}
function calcTravelInfo18(fromAbbr, toAbbr) {
  const f = String(fromAbbr || "").trim().toUpperCase(), t = String(toAbbr || "").trim().toUpperCase();
  const a = NBA_ARENAS[f], b = NBA_ARENAS[t];
  if (!a || !b || f === t) return { km: 0, tz: 0 };
  const rad = d => d * Math.PI / 180;
  const dp = rad(b[0] - a[0]), dl = rad(b[1] - a[1]);
  const h = Math.sin(dp / 2) ** 2 + Math.cos(rad(a[0])) * Math.cos(rad(b[0])) * Math.sin(dl / 2) ** 2;
  return { km: Math.round(2 * 6371 * Math.asin(Math.min(1, Math.sqrt(h)))), tz: Math.abs(b[3] - a[3]) };
}
function getAltitudeBonus18(homeAbbr, awayAbbr) {
  const h = String(homeAbbr || "").trim().toUpperCase(), a = String(awayAbbr || "").trim().toUpperCase();
  const base = h === "DEN" ? CFG.DENVER_ALT : (h === "UTA" ? CFG.UTAH_ALT : 0);
  if (!base) return 0;
  return ((a === "DEN" || a === "UTA") && a !== h) ? Number((base * 0.5).toFixed(2)) : base;
}
function evalRefereeCrew18(officials = []) {
  let hs = 0, ts = 0, cnt = 0;
  for (const name of (officials || [])) {
    const hit = NBA_REF_TENDENCY[String(name || "").trim().toLowerCase()];
    if (hit) { hs += hit[0]; ts += hit[1]; cnt++; }
  }
  if (!cnt) return { home: 0, total: 0 };
  return { home: Number(clamp18(hs, CFG.REF_HOME_CAP).toFixed(2)), total: Number(clamp18(ts, CFG.REF_TOTAL_CAP).toFixed(2)) };
}
function parseH2hDiff18(series, homeAbbr, awayAbbr) {
  const txt = String(series || "").trim();
  if (!txt || /tied|平手/i.test(txt)) return 0;
  const m = txt.match(/(\d+)\s*-\s*(\d+)/);
  if (!m) return 0;
  const diff = Math.abs(parseInt(m[1], 10) - parseInt(m[2], 10));
  if (!diff) return 0;
  const lm = txt.match(/^\s*([A-Za-z]{2,4})\b/);
  if (lm) {
    const lead = translateTeam(lm[1].toUpperCase(), "").abbr;
    if (lead === homeAbbr) return diff;
    if (lead === awayAbbr) return -diff;
  }
  return 0;
}

function evaluateGame(game, opts) {
  const raw = game.raw || {};
  const sport = String(game.sport || raw.sport || "nba").toLowerCase();
  const canon = String(raw.canonical_sport || sport).toLowerCase();
  if (canon === "soccer" || sport === "soccer") return evaluateSoccerGame(game, opts);
  if (canon !== "nba" && canon !== "basketball" && sport !== "nba" && sport !== "basketball") {
    return evaluateGenericSportGame(game, opts);
  }
  const homeShort = raw.home_short || game.home_team;
  const awayShort = raw.away_short || game.away_team;
  const homeAbbr = translateTeam(game.home_abbr, game.home_team).abbr;
  const awayAbbr = translateTeam(game.away_abbr, game.away_team).abbr;

  const hPd = raw.home_point_diff ?? (raw.home_ppg != null && raw.home_opp_ppg != null ? raw.home_ppg - raw.home_opp_ppg : null);
  const aPd = raw.away_point_diff ?? (raw.away_ppg != null && raw.away_opp_ppg != null ? raw.away_ppg - raw.away_opp_ppg : null);
  const hBd = estimateStrength(game.home_record, game.home_home_record, game.home_last10, hPd);
  const aBd = estimateStrength(game.away_record, game.away_away_record, game.away_last10, aPd);
  const methodLabel = (hBd.method === "point_diff" && aBd.method === "point_diff") ? "場均淨勝分 + 18因素全模型" : "戰績勝率估算 + 18因素全模型";

  let splitAdj = 0;
  if (hBd.method === "point_diff" && hBd.oPct !== null && hBd.sPct !== null) splitAdj += (hBd.sPct - hBd.oPct) * CFG.SPLIT_WEIGHT;
  if (aBd.method === "point_diff" && aBd.oPct !== null && aBd.sPct !== null) splitAdj -= (aBd.sPct - aBd.oPct) * CFG.SPLIT_WEIGHT;
  splitAdj = clamp18(splitAdj, CFG.SPLIT_CAP);

  const momentumAdj = clamp18((parseStreak(raw.home_streak) - parseStreak(raw.away_streak)) * CFG.STREAK_PER_GAME, CFG.STREAK_CAP);
  const homeCourt = CFG.HOME_COURT;
  const altAdj = getAltitudeBonus18(homeAbbr, awayAbbr);

  const hB2b = opts.home_b2b ? CFG.B2B_HOME : 0;
  const aB2b = opts.away_b2b ? CFG.B2B_AWAY : 0;
  const h3in4 = raw.home_3in4 ? CFG.THREE_IN_FOUR : 0;
  const a3in4 = raw.away_3in4 ? CFG.THREE_IN_FOUR : 0;
  const fatigue3in4 = h3in4 - a3in4;

  let restAdj = 0;
  if (raw.home_rest_days !== undefined && raw.home_rest_days !== null && raw.away_rest_days !== undefined && raw.away_rest_days !== null) {
    const hEff = Math.max(1, Math.min(3, Number(raw.home_rest_days)));
    const aEff = Math.max(1, Math.min(3, Number(raw.away_rest_days)));
    restAdj = clamp18((hEff - aEff) * CFG.REST_PER_DAY, CFG.REST_CAP);
  }

  const hInj = -Math.abs(Number(opts.home_injury_penalty || 0));
  const aInj = -Math.abs(Number(opts.away_injury_penalty || 0));

  // 18 因素擴充項：陣容輪替、裁判、盤口移動、節奏、FG%、3P%、TOV、REB、FT%、H2H、旅行距離
  const hRot = Number(raw.home_rotation_out || 0), aRot = Number(raw.away_rotation_out || 0);
  let rotAdj = 0;
  if (hRot > 0 || aRot > 0) rotAdj = clamp18((hRot - aRot) * CFG.ROTATION_PER_OUT, CFG.ROTATION_CAP);
  const refEval = evalRefereeCrew18(raw.officials || []);
  const refereeAdj = refEval.home, refereeTotalAdj = refEval.total;
  const spread = Number(opts.market_spread);
  let lineMoveAdj = 0;
  if (raw.open_spread != null && Number.isFinite(Number(raw.open_spread))) {
    lineMoveAdj = clamp18((Number(raw.open_spread) - spread) * CFG.LINE_MOVE_WEIGHT, CFG.LINE_MOVE_CAP);
  }
  const hPace = raw.home_pace ?? (raw.home_ppg != null && raw.home_opp_ppg != null ? (raw.home_ppg + raw.home_opp_ppg) * 0.44 : null);
  const aPace = raw.away_pace ?? (raw.away_ppg != null && raw.away_opp_ppg != null ? (raw.away_ppg + raw.away_opp_ppg) * 0.44 : null);
  const paceMarginAdj = (hPace != null && aPace != null) ? clamp18((hPace - aPace) * 0.05, CFG.PACE_CAP) : 0;
  const hFg = normPct18(raw.home_fg_pct), aFg = normPct18(raw.away_fg_pct);
  const fgAdj = (hFg != null && aFg != null) ? clamp18((hFg - aFg) * CFG.FG_WEIGHT, CFG.FG_CAP) : 0;
  const h3p = normPct18(raw.home_3p_pct), a3p = normPct18(raw.away_3p_pct);
  const threeAdj = (h3p != null && a3p != null) ? clamp18((h3p - a3p) * CFG.THREE_WEIGHT, CFG.THREE_CAP) : 0;
  const tovAdj = (raw.home_tov != null && raw.away_tov != null) ? clamp18((Number(raw.away_tov) - Number(raw.home_tov)) * CFG.TOV_WEIGHT, CFG.TOV_CAP) : 0;
  const rebAdj = (raw.home_reb != null && raw.away_reb != null) ? clamp18((Number(raw.home_reb) - Number(raw.away_reb)) * CFG.REB_WEIGHT, CFG.REB_CAP) : 0;
  const hFt = normPct18(raw.home_ft_pct), aFt = normPct18(raw.away_ft_pct);
  const ftAdj = (hFt != null && aFt != null) ? clamp18((hFt - aFt) * CFG.FT_WEIGHT, CFG.FT_CAP) : 0;
  const h2hAdj = clamp18(parseH2hDiff18(raw.season_series, homeAbbr, awayAbbr) * CFG.H2H_PER_WIN, CFG.H2H_CAP);
  const travel = calcTravelInfo18(raw.away_prev_venue_abbr || awayAbbr, homeAbbr);
  let travelAdj = 0;
  if (travel.km >= CFG.TRAVEL_LONG_KM || travel.tz >= 2) {
    let rawT = Math.max(0, (travel.km - 1000) / 2500) * 0.65 + travel.tz * 0.22;
    if (opts.away_b2b) rawT *= 1.35;
    travelAdj = Math.min(CFG.TRAVEL_CAP, Number(rawT.toFixed(3)));
  }

  const predictedMargin = (hBd.rating + homeCourt + altAdj + hB2b + h3in4 + hInj)
    - (aBd.rating + aB2b + a3in4 + aInj)
    + splitAdj + momentumAdj + restAdj + refereeAdj + lineMoveAdj + rotAdj + paceMarginAdj
    + fgAdj + threeAdj + tovAdj + rebAdj + ftAdj + h2hAdj + travelAdj;
  const predictedSpread = -predictedMargin;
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

  // 多因子綜合可信度檢核（正期望值不只看賠率：綜合體能／傷兵／近況／主客分化／盤口走勢）
  let confScore = 68;
  const confReasons = [];
  const isHomeSide = side === "home";
  if (hBd.method === "point_diff" && aBd.method === "point_diff") { confScore += 6; confReasons.push("淨勝分完整"); }
  else { confScore -= 10; confReasons.push("缺少場均淨勝分"); }

  const myB2b = isHomeSide ? opts.home_b2b : opts.away_b2b;
  const oppB2b = isHomeSide ? opts.away_b2b : opts.home_b2b;
  const my3in4 = isHomeSide ? raw.home_3in4 : raw.away_3in4;
  const opp3in4 = isHomeSide ? raw.away_3in4 : raw.home_3in4;
  if (myB2b) { confScore -= 14; confReasons.push("我方B2B疲勞風險"); }
  else if (oppB2b) { confScore += 8; confReasons.push("對手B2B體能劣勢"); }
  if (my3in4) { confScore -= 8; confReasons.push("我方4天3戰"); }
  else if (opp3in4) { confScore += 5; confReasons.push("對手4天3戰"); }

  const sRest = isHomeSide ? restAdj : -restAdj;
  if (sRest >= 0.4) { confScore += 5; confReasons.push("休兵天數佔優"); }
  else if (sRest <= -0.4) { confScore -= 6; confReasons.push("休兵天數劣勢"); }

  const myL10 = isHomeSide ? hBd.l10Pct : aBd.l10Pct;
  const oppL10 = isHomeSide ? aBd.l10Pct : hBd.l10Pct;
  if (myL10 != null && oppL10 != null) {
    if (myL10 - oppL10 >= 0.2) { confScore += 7; confReasons.push("近10場狀態領先"); }
    else if (myL10 - oppL10 <= -0.2) { confScore -= 8; confReasons.push("近10場處於下風"); }
  }
  const sSplit = isHomeSide ? splitAdj : -splitAdj;
  if (sSplit >= 0.4) { confScore += 4; confReasons.push("主客分化有利"); }
  else if (sSplit <= -0.4) { confScore -= 5; confReasons.push("主客分化不利"); }

  const myInjCnt = (game.injuries || []).filter(x => x.side === (isHomeSide ? "home" : "away")).length;
  const myInjPen = Math.abs(isHomeSide ? hInj : aInj);
  if (myInjCnt >= 3 && myInjPen < 0.5) { confScore -= 10; confReasons.push(`我方傷兵${myInjCnt}名風險`); }
  else if (myInjCnt >= 1 && myInjPen === 0) { confScore -= 4; confReasons.push(`我方傷兵${myInjCnt}名待留意`); }

  if (raw.open_spread != null && Number.isFinite(Number(raw.open_spread))) {
    const mv = Number(raw.open_spread) - spread;
    const aligned = isHomeSide ? mv : -mv;
    if (aligned >= 0.5) { confScore += 6; confReasons.push("盤口走勢同向"); }
    else if (aligned <= -0.5) { confScore -= 9; confReasons.push("盤口資金反向警示"); }
  }
  confScore = Math.max(15, Math.min(98, Math.round(confScore)));
  if (!confReasons.length) confReasons.push("基本面中性平衡");

  const calEdge = edge * CFG.MARKET_EDGE_SHRINKAGE;
  const rawWinP = logisticWinProb(calEdge);
  const confMult = Math.max(0.45, Math.min(1.0, 0.35 + (confScore / 100) * 0.65));
  const winP = 0.5 + (rawWinP - 0.5) * confMult;
  const mlWinP = logisticWinProb(predictedMargin * 0.85);
  const evDec = winP * usedOdds - 1.0;
  const evPct = evDec * 100.0;
  let kellyPct = evDec > 0 ? Math.min(25, (evDec / (usedOdds - 1)) * CFG.KELLY_FRACTION * 100) : 0;
  if (confScore < CFG.MIN_CONFIDENCE_FOR_POSITIVE) kellyPct = Number((kellyPct * 0.5).toFixed(2));
  const isNotable = edge > CFG.EDGE_ALERT;

  let recommendation = "無正向統計偏差（僅供歷史統計參考）", signalLevel = "negative";
  if (isNotable && evPct > 0 && confScore >= CFG.MIN_CONFIDENCE_FOR_POSITIVE) {
    recommendation = `正向統計偏差（多因子確認 ${confScore} 分）`; signalLevel = "positive";
  } else if (evPct > 0 && confScore < CFG.MIN_CONFIDENCE_FOR_POSITIVE) {
    recommendation = `正 EV 但多因子風險偏高（可信度 ${confScore} 分，建議審慎）`; signalLevel = "warning";
  } else if (isNotable && evPct <= 0) {
    recommendation = "盤口偏差達門檻（但賠率換算 EV ≤ 0）"; signalLevel = "warning";
  } else if (evPct > 0) {
    recommendation = `微幅正向偏差（Edge 未達門檻｜可信度 ${confScore} 分）`; signalLevel = "warning";
  }
  const confidenceSummary = `多因子可信度 ${confScore}/100（${confReasons.slice(0, 4).join("｜")}）`;

  // 大小分預測
  let predictedTotal = null, totalEdge = null, totalSideLabel = "", totalWinP = null, totalEvPct = null, totalKellyPct = null;
  if (raw.home_ppg != null && raw.away_ppg != null && raw.home_opp_ppg != null && raw.away_opp_ppg != null) {
    let paceAdj = 0;
    if (opts.home_b2b) paceAdj -= 1.2;
    if (opts.away_b2b) paceAdj -= 1.5;
    if (raw.home_3in4) paceAdj -= 0.8;
    if (raw.away_3in4) paceAdj -= 0.8;
    predictedTotal = Number(((raw.home_ppg + raw.away_opp_ppg) / 2 + (raw.away_ppg + raw.home_opp_ppg) / 2 + paceAdj + (hInj + aInj) * 0.45 + refereeTotalAdj).toFixed(1));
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
    sport: "nba", league_name: "NBA",
    confidence_score: confScore, confidence_summary: confidenceSummary,
  };
}

function evaluateGenericSportGame(game, opts) {
  const raw = game.raw || {};
  const sport = String(game.sport || raw.sport || "other").toLowerCase();
  const sportZh = raw.sport_zh || CFG.SPORT_ZH[sport] || "其他運動";
  const leagueName = game.league_name || raw.league_name || sportZh;
  const homeShort = raw.home_short || game.home_team || "主隊";
  const awayShort = raw.away_short || game.away_team || "客隊";
  const spread = Number(opts.market_spread || 0);

  const effHO = !opts.use_manual_odds ? (opts.home_spread_odds || raw.home_spread_odds || raw.home_ml_odds) : null;
  const effAO = !opts.use_manual_odds ? (opts.away_spread_odds || raw.away_spread_odds || raw.away_ml_odds) : null;
  const fbOdds = Number(opts.decimal_odds) > 1 ? Number(opts.decimal_odds) : CFG.DEFAULT_ODDS;
  const hOdds = effHO > 1 ? Number(effHO) : fbOdds;
  const aOdds = effAO > 1 ? Number(effAO) : fbOdds;

  let mktHomeP = 0.5;
  if (effHO > 1 && effAO > 1) {
    const ih = 1 / effHO, ia = 1 / effAO;
    mktHomeP = ih / (ih + ia);
  }

  const hRecP = recordToPct(game.home_record), aRecP = recordToPct(game.away_record);
  const hL10P = recordToPct(game.home_last10), aL10P = recordToPct(game.away_last10);
  const hStrk = parseStreak(raw.home_streak), aStrk = parseStreak(raw.away_streak);

  let deltaP = 0, confScore = 62;
  const confReasons = [];
  if (hRecP != null && aRecP != null) { deltaP += Math.max(-0.08, Math.min(0.08, (hRecP - aRecP) * 0.25)); confScore += 6; confReasons.push("戰績資料完整"); }
  if (hL10P != null && aL10P != null) { deltaP += Math.max(-0.08, Math.min(0.08, (hL10P - aL10P) * 0.22)); confScore += 6; confReasons.push("近10場趨勢納入"); }
  if (hStrk || aStrk) deltaP += Math.max(-0.04, Math.min(0.04, (hStrk - aStrk) * 0.008));
  deltaP += (opts.home_b2b ? -0.03 : 0) + (opts.away_b2b ? 0.03 : 0);
  deltaP += (-Math.abs(Number(opts.home_injury_penalty || 0)) + Math.abs(Number(opts.away_injury_penalty || 0))) * 0.015;

  const modelHomeP = Math.max(0.12, Math.min(0.88, mktHomeP + deltaP));
  const modelAwayP = 1 - modelHomeP;
  const evH = modelHomeP * hOdds - 1, evA = modelAwayP * aOdds - 1;
  let side = opts.bet_side || "auto";
  if (side !== "home" && side !== "away") side = evH >= evA ? "home" : "away";

  const winP = side === "home" ? modelHomeP : modelAwayP;
  const usedOdds = side === "home" ? hOdds : aOdds;
  const probEdge = side === "home" ? (modelHomeP - mktHomeP) : (modelAwayP - (1 - mktHomeP));
  const fmtSp = v => v > 0 ? `+${v.toFixed(1)}` : v < 0 ? v.toFixed(1) : "PK";
  const sideLabel = side === "home"
    ? (Math.abs(spread) < 1e-9 ? `主方勝出 (${homeShort})` : `主方讓分 (${homeShort} ${fmtSp(spread)})`)
    : (Math.abs(spread) < 1e-9 ? `客方勝出 (${awayShort})` : `客方讓分 (${awayShort} ${fmtSp(-spread)})`);

  if (raw.key_metrics && Object.keys(raw.key_metrics).length) { confScore += 6; confReasons.push("含補充情報指標"); }
  if ((side === "home" && opts.home_b2b) || (side === "away" && opts.away_b2b)) { confScore -= 12; confReasons.push("評估方疲勞"); }
  confScore = Math.max(25, Math.min(92, confScore));
  if (!confReasons.length) confReasons.push("市場隱含機率基準");

  const evDec = winP * usedOdds - 1;
  const evPct = Number((evDec * 100).toFixed(2));
  let kellyPct = evDec > 0 ? Number(Math.min(25, (evDec / (usedOdds - 1)) * CFG.KELLY_FRACTION * 100).toFixed(2)) : 0;
  if (confScore < CFG.MIN_CONFIDENCE_FOR_POSITIVE) kellyPct = Number((kellyPct * 0.5).toFixed(2));
  const edgeVal = Number((probEdge * 100).toFixed(2));
  const isNotable = probEdge >= 0.03;

  let recommendation = "無正向統計偏差（僅供歷史統計參考）", signalLevel = "negative";
  if (isNotable && evPct > 0 && confScore >= CFG.MIN_CONFIDENCE_FOR_POSITIVE) {
    recommendation = `正向統計偏差（多因子確認 ${confScore} 分）`; signalLevel = "positive";
  } else if (evPct > 0 && confScore < CFG.MIN_CONFIDENCE_FOR_POSITIVE) {
    recommendation = `正 EV 但多因子風險偏高（可信度 ${confScore} 分，建議審慎）`; signalLevel = "warning";
  } else if (evPct > 0) {
    recommendation = `微幅正向偏差（可信度 ${confScore} 分）`; signalLevel = "warning";
  }

  const predictedMargin = Number(((modelHomeP - 0.5) * 10).toFixed(2));
  return {
    home_strength: hRecP != null ? Number(((hRecP - 0.5) * 10).toFixed(2)) : 0,
    away_strength: aRecP != null ? Number(((aRecP - 0.5) * 10).toFixed(2)) : 0,
    strength_method: `${leagueName} 通用多因子機率模型 (generic_sport_model)`,
    split_adj: 0, momentum_adj: Number(((hStrk - aStrk) * 0.1).toFixed(2)),
    home_court_adj: 0, altitude_adj: 0,
    home_b2b_adj: opts.home_b2b ? -0.5 : 0, away_b2b_adj: opts.away_b2b ? -0.5 : 0,
    fatigue_3in4_adj: 0, rest_adj: 0,
    home_injury_adj: -Math.abs(Number(opts.home_injury_penalty || 0)),
    away_injury_adj: -Math.abs(Number(opts.away_injury_penalty || 0)),
    predicted_margin: predictedMargin, predicted_spread: -predictedMargin,
    evaluated_side: side, evaluated_side_label: sideLabel,
    edge: edgeVal, is_notable_edge: isNotable, win_probability: winP, home_ml_win_probability: modelHomeP,
    ev_percent: evPct, kelly_fraction_pct: kellyPct,
    recommendation, signal_level: signalLevel,
    market_spread: spread, market_total: opts.market_total != null && opts.market_total !== "" ? Number(opts.market_total) : null,
    decimal_odds: usedOdds, odds_source: opts.odds_source || raw.odds_provider || "台灣運彩",
    predicted_total: null, total_edge: null, total_side_label: "",
    total_win_probability: null, total_ev_percent: null, total_kelly_pct: null,
    sport, league_name: leagueName,
    confidence_score: confScore, confidence_summary: `多因子可信度 ${confScore}/100（${confReasons.join("｜")}）`,
  };
}

// =========================================================================
// 足球四大聯賽：泊松 + Dixon-Coles 進球期望與亞洲讓球／大小球／1X2 引擎
// =========================================================================
function poissonPmf(lam, k) {
  if (lam <= 0) return k === 0 ? 1 : 0;
  let fact = 1;
  for (let i = 2; i <= k; i++) fact *= i;
  return Math.exp(-lam) * Math.pow(lam, k) / fact;
}

function buildGoalMatrix(lamH, lamA, maxG = 8) {
  const pH = Array.from({ length: maxG + 1 }, (_, i) => poissonPmf(lamH, i));
  const pA = Array.from({ length: maxG + 1 }, (_, j) => poissonPmf(lamA, j));
  const rho = CFG.SOCCER_RHO;
  const mat = [];
  let sum = 0;
  for (let i = 0; i <= maxG; i++) {
    const row = [];
    for (let j = 0; j <= maxG; j++) {
      let tau = 1;
      if (i === 0 && j === 0) tau = Math.max(0.05, 1 - lamH * lamA * rho);
      else if (i === 0 && j === 1) tau = Math.max(0.05, 1 + lamH * rho);
      else if (i === 1 && j === 0) tau = Math.max(0.05, 1 + lamA * rho);
      else if (i === 1 && j === 1) tau = Math.max(0.05, 1 - rho);
      const v = pH[i] * pA[j] * tau;
      row.push(v); sum += v;
    }
    mat.push(row);
  }
  if (sum > 0) for (let i = 0; i <= maxG; i++) for (let j = 0; j <= maxG; j++) mat[i][j] /= sum;
  return mat;
}

function soccerFormAdj(form = "") {
  const arr = String(form || "").toUpperCase().split("").filter(c => c === "W" || c === "D" || c === "L");
  if (!arr.length) return 0;
  const pts = arr.reduce((s, c) => s + (c === "W" ? 3 : c === "D" ? 1 : 0), 0);
  return Math.max(-0.18, Math.min(0.18, (pts / (arr.length * 3) - 0.46) * 0.36));
}

function asianHandicapProbs(mat, handicap, side) {
  const frac = Math.round((((handicap * 4) % 4) + 4) % 4);
  const lines = (frac === 1 || frac === 3) ? [handicap - 0.25, handicap + 0.25] : [handicap];
  let w = 0, p = 0, l = 0;
  const wt = 1 / lines.length;
  for (const ln of lines) {
    for (let i = 0; i < mat.length; i++) {
      for (let j = 0; j < mat.length; j++) {
        const diff = side === "home" ? (i - j) + ln : (j - i) - ln;
        if (diff > 1e-9) w += mat[i][j] * wt;
        else if (Math.abs(diff) <= 1e-9) p += mat[i][j] * wt;
        else l += mat[i][j] * wt;
      }
    }
  }
  return { w, p, l };
}

function totalGoalsProbs(mat, line, isOver) {
  const frac = Math.round((((line * 4) % 4) + 4) % 4);
  const lines = (frac === 1 || frac === 3) ? [line - 0.25, line + 0.25] : [line];
  let w = 0, p = 0, l = 0;
  const wt = 1 / lines.length;
  for (const ln of lines) {
    for (let i = 0; i < mat.length; i++) {
      for (let j = 0; j < mat.length; j++) {
        const diff = (i + j) - ln;
        if (Math.abs(diff) <= 1e-9) p += mat[i][j] * wt;
        else if ((diff > 0 && isOver) || (diff < 0 && !isOver)) w += mat[i][j] * wt;
        else l += mat[i][j] * wt;
      }
    }
  }
  return { w, p, l };
}

function evaluateSoccerGame(game, opts) {
  const raw = game.raw || {};
  const slug = game.league_slug || raw.league_slug || "eng.1";
  const lcfg = CFG.SOCCER_LEAGUES[slug] || CFG.SOCCER_LEAGUES["eng.1"];
  const leagueName = game.league_name || raw.league_name || lcfg.name;
  const homeShort = raw.home_short || game.home_team;
  const awayShort = raw.away_short || game.away_team;

  let lamH = lcfg.avg * lcfg.homeMult;
  let lamA = lcfg.avg * lcfg.awayMult;
  let methodLabel = `${leagueName} 基準泊松模型`;
  if (raw.home_ppg != null && raw.home_opp_ppg != null && raw.away_ppg != null && raw.away_opp_ppg != null) {
    const hAtt = Math.max(0.45, Math.min(2.2, raw.home_ppg / lcfg.avg));
    const hDef = Math.max(0.45, Math.min(2.2, raw.home_opp_ppg / lcfg.avg));
    const aAtt = Math.max(0.45, Math.min(2.2, raw.away_ppg / lcfg.avg));
    const aDef = Math.max(0.45, Math.min(2.2, raw.away_opp_ppg / lcfg.avg));
    lamH = lcfg.avg * hAtt * aDef * lcfg.homeMult;
    lamA = lcfg.avg * aAtt * hDef * lcfg.awayMult;
    methodLabel = `${leagueName} 泊松進球期望模型 (Dixon-Coles)`;
  }

  const hFormAdj = soccerFormAdj(raw.home_form || game.home_last10);
  const aFormAdj = soccerFormAdj(raw.away_form || game.away_last10);
  const hCong = opts.home_b2b ? CFG.SOCCER_CONG_HOME : 0;
  const aCong = opts.away_b2b ? CFG.SOCCER_CONG_AWAY : 0;
  const hInj = -Math.abs(Number(opts.home_injury_penalty || 0));
  const aInj = -Math.abs(Number(opts.away_injury_penalty || 0));

  lamH = Math.max(0.25, Math.min(4.2, lamH + hFormAdj + hCong + hInj * 0.7 + (aInj < 0 ? Math.abs(aInj) * 0.3 : 0)));
  lamA = Math.max(0.20, Math.min(3.8, lamA + aFormAdj + aCong + aInj * 0.7 + (hInj < 0 ? Math.abs(hInj) * 0.3 : 0)));

  const mat = buildGoalMatrix(lamH, lamA);
  let pHomeWin = 0, pDraw = 0, pAwayWin = 0, pBtts = 0;
  for (let i = 0; i < mat.length; i++) {
    for (let j = 0; j < mat.length; j++) {
      if (i > j) pHomeWin += mat[i][j];
      else if (i === j) pDraw += mat[i][j];
      else pAwayWin += mat[i][j];
      if (i >= 1 && j >= 1) pBtts += mat[i][j];
    }
  }

  const spread = Number(opts.market_spread);
  const predictedMargin = lamH - lamA;
  const predictedSpread = -predictedMargin;
  const homeEdge = predictedMargin + spread;
  const hPr = asianHandicapProbs(mat, spread, "home");
  const aPr = asianHandicapProbs(mat, spread, "away");

  const fallbackOdds = Number(opts.decimal_odds || CFG.DEFAULT_ODDS);
  const hOddsUse = (!opts.use_manual_odds && opts.home_spread_odds > 1) ? Number(opts.home_spread_odds) : fallbackOdds;
  const aOddsUse = (!opts.use_manual_odds && opts.away_spread_odds > 1) ? Number(opts.away_spread_odds) : fallbackOdds;

  let side = opts.bet_side || "auto";
  if (side !== "home" && side !== "away") {
    const evH = hPr.w * (hOddsUse - 1) - hPr.l;
    const evA = aPr.w * (aOddsUse - 1) - aPr.l;
    side = evH >= evA ? "home" : "away";
  }

  const pr = side === "home" ? hPr : aPr;
  const edge = side === "home" ? homeEdge : -homeEdge;
  const usedOdds = side === "home" ? hOddsUse : aOddsUse;
  if (!Number.isFinite(usedOdds) || usedOdds <= 1.0) throw new Error("小數賠率必須大於 1.00");

  const fmtSp = v => Math.abs(v) < 1e-9 ? "0 (平手)" : (v > 0 ? `+${v}` : `${v}`);
  const sideLabel = side === "home" ? `主隊受/讓球 (${homeShort} ${fmtSp(spread)})` : `客隊受/讓球 (${awayShort} ${fmtSp(-spread)})`;

  const evDec = pr.w * (usedOdds - 1) - pr.l;
  const evPct = evDec * 100;
  const kellyPct = evDec > 0 ? Math.min(25, (evDec / (usedOdds - 1)) * CFG.KELLY_FRACTION * 100) : 0;
  const isNotable = edge > CFG.SOCCER_EDGE_ALERT;

  let recommendation = "觀望（無正期望值）", signalLevel = "negative";
  if (isNotable && evPct > 0) { recommendation = "值得關注（正期望值）"; signalLevel = "positive"; }
  else if (isNotable && evPct <= 0) { recommendation = "值得關注（盤口有優勢，但賠率偏低 EV ≤ 0）"; signalLevel = "warning"; }
  else if (evPct > 0) { recommendation = "微幅正 EV（進球盤差未達 0.25 球）"; signalLevel = "warning"; }

  const predictedTotal = Number((lamH + lamA).toFixed(2));
  let totalEdge = null, totalSideLabel = "", totalWinP = null, totalEvPct = null, totalKellyPct = null;
  if (opts.market_total !== null && opts.market_total !== undefined && opts.market_total !== "" && Number.isFinite(Number(opts.market_total))) {
    const mt = Number(opts.market_total);
    const diff = predictedTotal - mt;
    const isOver = diff >= 0;
    totalEdge = Number(Math.abs(diff).toFixed(2));
    totalSideLabel = isOver ? `大球 (Over ${mt})` : `小球 (Under ${mt})`;
    const tOdds = isOver ? (opts.over_odds > 1 ? opts.over_odds : CFG.DEFAULT_ODDS) : (opts.under_odds > 1 ? opts.under_odds : CFG.DEFAULT_ODDS);
    const tp = totalGoalsProbs(mat, mt, isOver);
    totalWinP = tp.w;
    const tEv = tp.w * (tOdds - 1) - tp.l;
    totalEvPct = Number((tEv * 100).toFixed(2));
    totalKellyPct = tEv > 0 ? Number(Math.min(25, (tEv / (tOdds - 1)) * CFG.KELLY_FRACTION * 100).toFixed(2)) : 0;
  }

  let mlBest = "";
  const cands = [];
  if (raw.home_ml_odds > 1) cands.push([`${homeShort}獨贏`, raw.home_ml_odds, (pHomeWin * raw.home_ml_odds - 1) * 100]);
  if (raw.draw_ml_odds > 1) cands.push(["和局", raw.draw_ml_odds, (pDraw * raw.draw_ml_odds - 1) * 100]);
  if (raw.away_ml_odds > 1) cands.push([`${awayShort}獨贏`, raw.away_ml_odds, (pAwayWin * raw.away_ml_odds - 1) * 100]);
  if (cands.length) {
    cands.sort((a, b) => b[2] - a[2]);
    mlBest = ` ｜ 1X2最優：${cands[0][0]} (${cands[0][1].toFixed(2)}, EV ${cands[0][2] > 0 ? "+" : ""}${cands[0][2].toFixed(1)}%)`;
  }
  const soccerNote = `1X2機率：主勝 ${(pHomeWin * 100).toFixed(1)}% / 和局 ${(pDraw * 100).toFixed(1)}% / 客勝 ${(pAwayWin * 100).toFixed(1)}% ｜ 雙方進球(BTTS) ${(pBtts * 100).toFixed(1)}%${mlBest}`;

  return {
    home_strength: (raw.home_ppg ?? 0) - (raw.home_opp_ppg ?? 0),
    away_strength: (raw.away_ppg ?? 0) - (raw.away_opp_ppg ?? 0),
    strength_method: methodLabel, split_adj: 0, momentum_adj: hFormAdj - aFormAdj,
    home_court_adj: (lcfg.homeMult - lcfg.awayMult) * lcfg.avg, altitude_adj: 0,
    home_b2b_adj: hCong, away_b2b_adj: aCong, fatigue_3in4_adj: 0, rest_adj: 0,
    home_injury_adj: hInj, away_injury_adj: aInj,
    predicted_margin: predictedMargin, predicted_spread: predictedSpread,
    evaluated_side: side, evaluated_side_label: sideLabel,
    edge, is_notable_edge: isNotable, win_probability: pr.w, push_probability: pr.p,
    home_ml_win_probability: pHomeWin, draw_probability: pDraw, away_ml_win_probability: pAwayWin, btts_probability: pBtts,
    expected_home_goals: Number(lamH.toFixed(2)), expected_away_goals: Number(lamA.toFixed(2)),
    soccer_1x2_note: soccerNote,
    ev_percent: evPct, kelly_fraction_pct: kellyPct,
    recommendation, signal_level: signalLevel,
    market_spread: spread, market_total: opts.market_total != null && opts.market_total !== "" ? Number(opts.market_total) : null,
    decimal_odds: usedOdds, odds_source: opts.odds_source || "莊家即時賠率",
    predicted_total: predictedTotal, total_edge: totalEdge, total_side_label: totalSideLabel,
    total_win_probability: totalWinP, total_ev_percent: totalEvPct, total_kelly_pct: totalKellyPct,
    sport: "soccer", league_name: leagueName,
  };
}

function formatBettingCopyText(game, r) {
  const raw = game.raw || {};
  const homeShort = raw.home_short || game.home_team;
  if (r.sport === "soccer") {
    const lines = [
      `【${r.league_name} 足球運彩分析建議】${game.start_time_tw || ""}`,
      `對戰：${game.home_team} (主) vs ${game.away_team} (客)`,
      `▶ 讓球建議：${r.recommendation} → ${r.evaluated_side_label}`,
      `  預期進球：主 ${r.expected_home_goals.toFixed(2)} : 客 ${r.expected_away_goals.toFixed(2)}（盤差 Edge ${r.edge > 0 ? "+" : ""}${r.edge.toFixed(2)} 球）`,
      `  過盤勝率：${(r.win_probability * 100).toFixed(1)}%${r.push_probability > 0.005 ? `（走水 ${(r.push_probability * 100).toFixed(1)}%）` : ""} ｜ 賠率：${r.decimal_odds.toFixed(2)}（${r.odds_source}） ｜ EV：${r.ev_percent > 0 ? "+" : ""}${r.ev_percent.toFixed(2)}% ｜ 1/4 凱利：${r.kelly_fraction_pct.toFixed(2)}%`,
    ];
    if (r.predicted_total != null && r.total_ev_percent != null) {
      lines.push(`▶ 大小球建議：${r.total_side_label}（預期 ${r.predicted_total.toFixed(2)} vs 盤口 ${r.market_total}｜EV ${r.total_ev_percent > 0 ? "+" : ""}${r.total_ev_percent.toFixed(2)}%）`);
    }
    if (r.soccer_1x2_note) lines.push(`▶ ${r.soccer_1x2_note}`);
    return lines.join("\n");
  }
  const lines = [
    `【NBA 運彩分析建議】${game.start_time_tw || ""}`,
    `對戰：${game.away_team} (客) @ ${game.home_team} (主)`,
    `▶ 讓分盤建議：${r.recommendation} → ${r.evaluated_side_label}`,
    `  預測分差：${homeShort} ${r.predicted_margin > 0 ? "+" : ""}${r.predicted_margin.toFixed(2)} 分（公平盤 ${r.predicted_spread > 0 ? "+" : ""}${r.predicted_spread.toFixed(1)}｜Edge ${r.edge > 0 ? "+" : ""}${r.edge.toFixed(2)} 分）`,
    `  模型勝率：${(r.win_probability * 100).toFixed(1)}% ｜ 賠率：${r.decimal_odds.toFixed(2)}（${r.odds_source}） ｜ EV：${r.ev_percent > 0 ? "+" : ""}${r.ev_percent.toFixed(2)}% ｜ 1/4 凱利：${r.kelly_fraction_pct.toFixed(2)}%`,
  ];
  if (r.predicted_total != null && r.total_ev_percent != null) {
    lines.push(`▶ 大小分建議：${r.total_side_label}（預測總分 ${r.predicted_total.toFixed(1)} vs 盤口 ${r.market_total.toFixed(1)}｜EV ${r.total_ev_percent > 0 ? "+" : ""}${r.total_ev_percent.toFixed(2)}%）`);
  }
  return lines.join("\n");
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
    const hMl = americanToDecimal(e.moneyline?.home?.close?.odds) ?? americanToDecimal(e.homeTeamOdds?.moneyLine);
    const aMl = americanToDecimal(e.moneyline?.away?.close?.odds) ?? americanToDecimal(e.awayTeamOdds?.moneyLine);
    const dMl = americanToDecimal(e.moneyline?.draw?.close?.odds) ?? americanToDecimal(e.drawOdds?.moneyLine);
    const ou = parseSpreadVal(e.overUnder) ?? parseSpreadVal(e.total?.over?.close?.line);
    const oOdds = americanToDecimal(e.total?.over?.close?.odds) ?? americanToDecimal(e.overOdds);
    const uOdds = americanToDecimal(e.total?.under?.close?.odds) ?? americanToDecimal(e.underOdds);
    if (homeSpread === null && ou === null && hMl === null) continue;
    out.push({
      bookmaker_key: key,
      bookmaker: BOOK_ZH[rawName.toLowerCase()] || rawName,
      home_spread: homeSpread, open_spread: openSpread,
      home_spread_odds: hOdds, away_spread_odds: aOdds,
      home_ml_odds: hMl, draw_ml_odds: dMl, away_ml_odds: aMl,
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
  const days = { 1: new Set(), 2: new Set(), 3: new Set(), 4: new Set(), 5: new Set(), 6: new Set(), 7: new Set() };
  const base = new Date(`${slateDate}T12:00:00Z`);
  if (Number.isNaN(base.getTime())) return days;
  await Promise.all([1, 2, 3, 4, 5, 6, 7].map(async offset => {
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
        home_games_7d: 2, away_games_7d: 4,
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
        home_games_7d: 4, away_games_7d: 2,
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
        home_games_7d: 3, away_games_7d: 3,
        bookmakers: [{ bookmaker_key: "draftkings", bookmaker: "DraftKings (模擬)", home_spread: -7.0, home_spread_odds: 1.91, away_spread_odds: 1.91, over_under: 226.5, over_odds: 1.90, under_odds: 1.92 }],
      },
    },
  ];
}

function getSoccerDemoGames(league = "soccer_all") {
  const today = nowTwStr().slice(0, 10);
  const all = [
    {
      game_id: "DEMO_EPL_ARS_MNC", sport: "soccer", league_slug: "eng.1", league_name: "英超",
      start_time_tw: `${today} 23:30 (台灣時間)`, status: "尚未開賽 (模擬)",
      home_team: "兵工廠", home_abbr: "ARS", home_record: "11勝3平2負", home_home_record: "36分", home_last10: "WWDWW",
      away_team: "曼徹斯特城", away_abbr: "MNC", away_record: "9勝4平3負", away_away_record: "31分", away_last10: "WLWDD",
      home_b2b: false, away_b2b: true, ref_spread: -0.5, ref_over_under: 2.5, odds_details: "[英超] 兵工廠 -0.5",
      injuries: [],
      raw: {
        sport: "soccer", league_slug: "eng.1", league_name: "英超", home_short: "兵工廠", away_short: "曼城",
        game_state: "pre", home_score: null, away_score: null, home_linescores: [], away_linescores: [],
        home_ppg: 2.15, away_ppg: 1.88, home_opp_ppg: 0.88, away_opp_ppg: 1.19,
        home_point_diff: 1.27, away_point_diff: 0.69, home_form: "WWDWW", away_form: "WLWDD", home_seed: "1", away_seed: "3",
        home_ml_odds: 2.06, draw_ml_odds: 3.55, away_ml_odds: 3.75,
        bookmakers: [
          { bookmaker_key: "pinnacle", bookmaker: "Pinnacle (平博・模擬)", home_spread: -0.5, home_spread_odds: 2.06, away_spread_odds: 1.86, over_under: 2.5, over_odds: 1.95, under_odds: 1.93 },
          { bookmaker_key: "bet365", bookmaker: "Bet365 (模擬)", home_spread: -0.5, home_spread_odds: 2.02, away_spread_odds: 1.88, over_under: 2.5, over_odds: 1.92, under_odds: 1.92 },
        ],
      },
    },
    {
      game_id: "DEMO_LIGA_RMA_BAR", sport: "soccer", league_slug: "esp.1", league_name: "西甲",
      start_time_tw: `${today} 04:00 (台灣時間)`, status: "進行中 64' (LIVE)",
      home_team: "皇家馬德里", home_abbr: "RMA", home_record: "11勝3平2負", home_home_record: "36分", home_last10: "WWWDW",
      away_team: "巴塞隆納", away_abbr: "BAR", away_record: "12勝2平2負", away_away_record: "38分", away_last10: "WWWWL",
      home_b2b: false, away_b2b: false, ref_spread: -0.5, ref_over_under: 3.0, odds_details: "[西甲] 皇馬 -0.5",
      injuries: [],
      raw: {
        sport: "soccer", league_slug: "esp.1", league_name: "西甲", home_short: "皇馬", away_short: "巴薩",
        game_state: "in", home_score: 2, away_score: 1, home_linescores: [], away_linescores: [],
        home_ppg: 2.19, away_ppg: 2.44, home_opp_ppg: 0.94, away_opp_ppg: 1.06,
        home_point_diff: 1.25, away_point_diff: 1.38, home_form: "WWWDW", away_form: "WWWWL", home_seed: "2", away_seed: "1",
        home_ml_odds: 2.15, draw_ml_odds: 3.60, away_ml_odds: 3.10,
        bookmakers: [{ bookmaker_key: "bet365", bookmaker: "Bet365 (模擬)", home_spread: -0.5, home_spread_odds: 2.15, away_spread_odds: 1.78, over_under: 3.0, over_odds: 1.88, under_odds: 1.98 }],
      },
    },
    {
      game_id: "DEMO_BUN_MUN_DOR", sport: "soccer", league_slug: "ger.1", league_name: "德甲",
      start_time_tw: `${today} 01:30 (台灣時間)`, status: "尚未開賽 (模擬)",
      home_team: "拜仁慕尼黑", home_abbr: "MUN", home_record: "11勝2平1負", home_home_record: "35分", home_last10: "WWWWW",
      away_team: "多特蒙德", away_abbr: "DOR", away_record: "8勝3平3負", away_away_record: "27分", away_last10: "WDLWW",
      home_b2b: false, away_b2b: false, ref_spread: -1.5, ref_over_under: 3.5, odds_details: "[德甲] 拜仁 -1.5",
      injuries: [],
      raw: {
        sport: "soccer", league_slug: "ger.1", league_name: "德甲", home_short: "拜仁", away_short: "多特",
        game_state: "pre", home_score: null, away_score: null, home_linescores: [], away_linescores: [],
        home_ppg: 2.86, away_ppg: 1.93, home_opp_ppg: 0.93, away_opp_ppg: 1.43,
        home_point_diff: 1.93, away_point_diff: 0.50, home_form: "WWWWW", away_form: "WDLWW", home_seed: "1", away_seed: "4",
        home_ml_odds: 1.42, draw_ml_odds: 4.80, away_ml_odds: 6.50,
        bookmakers: [{ bookmaker_key: "draftkings", bookmaker: "DraftKings (模擬)", home_spread: -1.5, home_spread_odds: 2.05, away_spread_odds: 1.85, over_under: 3.5, over_odds: 1.95, under_odds: 1.90 }],
      },
    },
    {
      game_id: "DEMO_SER_INT_MIL", sport: "soccer", league_slug: "ita.1", league_name: "義甲",
      start_time_tw: `${today} 03:45 (台灣時間)`, status: "完場",
      home_team: "國際米蘭", home_abbr: "INT", home_record: "11勝3平2負", home_home_record: "36分", home_last10: "WDWWW",
      away_team: "AC米蘭", away_abbr: "MIL", away_record: "8勝4平4負", away_away_record: "28分", away_last10: "LDWWL",
      home_b2b: false, away_b2b: false, ref_spread: -0.5, ref_over_under: 2.5, odds_details: "[義甲] 國米 -0.5",
      injuries: [],
      raw: {
        sport: "soccer", league_slug: "ita.1", league_name: "義甲", home_short: "國米", away_short: "AC米蘭",
        game_state: "post", home_score: 2, away_score: 0, home_linescores: [], away_linescores: [],
        home_ppg: 2.12, away_ppg: 1.62, home_opp_ppg: 0.88, away_opp_ppg: 1.19,
        home_point_diff: 1.24, away_point_diff: 0.43, home_form: "WDWWW", away_form: "LDWWL", home_seed: "1", away_seed: "5",
        home_ml_odds: 1.88, draw_ml_odds: 3.50, away_ml_odds: 4.10,
        bookmakers: [{ bookmaker_key: "bet365", bookmaker: "Bet365 (模擬)", home_spread: -0.5, home_spread_odds: 1.88, away_spread_odds: 2.02, over_under: 2.5, over_odds: 1.90, under_odds: 1.95 }],
      },
    },
  ];
  return CFG.SOCCER_LEAGUES[league] ? all.filter(x => x.league_slug === league) : all;
}

async function fetchSoccerSingleLeague(slug, upcoming) {
  const lcfg = CFG.SOCCER_LEAGUES[slug];
  const sbUrl = `https://site.api.espn.com/apis/site/v2/sports/soccer/${slug}/scoreboard`;
  const stUrl = `https://site.api.espn.com/apis/v2/sports/soccer/${slug}/standings`;

  const [sbData, stData] = await Promise.all([
    fetchJson(sbUrl, 10000),
    fetchJson(stUrl, 10000).catch(() => null),
  ]);

  const stMap = {};
  for (const ch of stData?.children || []) {
    for (const ent of ch.standings?.entries || []) {
      const t = ent.team || {};
      const vals = {};
      for (const s of ent.stats || []) vals[String(s.name || "").toLowerCase()] = Number(s.value);
      const gp = vals.gamesplayed || 0;
      const gf = vals.pointsfor || 0;
      const ga = vals.pointsagainst || 0;
      const gd = vals.pointdifferential ?? (gf - ga);
      const info = {
        points: Math.round(vals.points || 0),
        rank: vals.rank ? String(Math.round(vals.rank)) : "",
        record: gp > 0 ? `${Math.round(vals.wins || 0)}勝${Math.round(vals.ties || 0)}平${Math.round(vals.losses || 0)}負` : "-",
        avg_gf: gp > 0 ? Number((gf / gp).toFixed(2)) : null,
        avg_ga: gp > 0 ? Number((ga / gp).toFixed(2)) : null,
        avg_gd: gp > 0 ? Number((gd / gp).toFixed(2)) : null,
      };
      if (t.id) stMap[`id:${t.id}`] = info;
      if (t.abbreviation) stMap[`abbr:${String(t.abbreviation).toUpperCase()}`] = info;
      if (t.displayName) stMap[`name:${String(t.displayName).toLowerCase()}`] = info;
    }
  }

  let events = [];
  if (upcoming) {
    const cal = sbData.leagues?.[0]?.calendar || [];
    const todayUtc = new Date().toISOString().slice(0, 10);
    const nextDates = [];
    for (const entry of cal) {
      const d = String(entry).slice(0, 10);
      if (d >= todayUtc) {
        const ymd = d.replace(/-/g, "");
        if (!nextDates.includes(ymd)) nextDates.push(ymd);
        if (nextDates.length >= 2) break;
      }
    }
    const seen = new Set();
    for (const ev of sbData.events || []) {
      if (ev.status?.type?.state === "pre" && !seen.has(ev.id)) { seen.add(ev.id); events.push(ev); }
    }
    const extra = await Promise.all(nextDates.map(ymd => fetchJson(`${sbUrl}?dates=${ymd}`, 8000).catch(() => null)));
    for (const d of extra) {
      for (const ev of d?.events || []) {
        if (!seen.has(ev.id)) { seen.add(ev.id); events.push(ev); }
      }
    }
  } else {
    events = sbData.events || [];
  }

  const out = [];
  for (const ev of events) {
    const comp = ev.competitions?.[0];
    if (!comp) continue;
    const hC = (comp.competitors || []).find(c => c.homeAway === "home");
    const aC = (comp.competitors || []).find(c => c.homeAway === "away");
    if (!hC || !aC) continue;

    const hT = translateSoccerTeam(hC.team?.abbreviation, hC.team?.displayName);
    const aT = translateSoccerTeam(aC.team?.abbreviation, aC.team?.displayName);
    const hSt = stMap[`id:${hC.team?.id}`] || stMap[`abbr:${hT.abbr}`] || stMap[`name:${String(hC.team?.displayName || "").toLowerCase()}`] || {};
    const aSt = stMap[`id:${aC.team?.id}`] || stMap[`abbr:${aT.abbr}`] || stMap[`name:${String(aC.team?.displayName || "").toLowerCase()}`] || {};

    const books = parseEspnBooks(comp.odds);
    const primary = books[0] || {};
    const refSpread = primary.home_spread ?? null;
    const refOu = primary.over_under ?? null;
    let detailsZh = `[${lcfg.name}] `;
    if (refSpread !== null) detailsZh += refSpread === 0 ? "平手盤 (0)" : refSpread < 0 ? `${hT.short} ${refSpread}` : `${aT.short} ${-refSpread}`;
    else if (refOu !== null) detailsZh += `大小球 ${refOu}`;
    else if (primary.home_ml_odds) detailsZh += `主勝 ${primary.home_ml_odds.toFixed(2)}`;
    else detailsZh += "盤口未開";

    const state = String(ev.status?.type?.state || "pre").toLowerCase();
    const statusZh = translateSoccerStatus(ev.status?.type?.shortDetail || ev.status?.type?.description, state);

    out.push(enrichGame({
      game_id: String(ev.id),
      sport: "soccer", league_slug: slug, league_name: lcfg.name,
      start_time_tw: utcIsoToTw(ev.date), status: statusZh,
      home_team: hT.full, home_abbr: hT.abbr,
      home_record: hSt.record || "-", home_home_record: hSt.points != null ? `${hSt.points}分` : "-", home_last10: hC.form || "-",
      away_team: aT.full, away_abbr: aT.abbr,
      away_record: aSt.record || "-", away_away_record: aSt.points != null ? `${aSt.points}分` : "-", away_last10: aC.form || "-",
      home_b2b: false, away_b2b: false,
      ref_spread: refSpread, ref_over_under: refOu, odds_details: detailsZh,
      injuries: [],
      raw: {
        sport: "soccer", league_slug: slug, league_name: lcfg.name,
        home_short: hT.short, away_short: aT.short, game_state: state,
        home_score: hC.score != null && hC.score !== "" ? parseInt(hC.score, 10) : null,
        away_score: aC.score != null && aC.score !== "" ? parseInt(aC.score, 10) : null,
        home_linescores: [], away_linescores: [],
        home_ppg: hSt.avg_gf ?? null, away_ppg: aSt.avg_gf ?? null,
        home_opp_ppg: hSt.avg_ga ?? null, away_opp_ppg: aSt.avg_ga ?? null,
        home_point_diff: hSt.avg_gd ?? null, away_point_diff: aSt.avg_gd ?? null,
        home_form: hC.form || "", away_form: aC.form || "",
        home_seed: hSt.rank || "", away_seed: aSt.rank || "",
        home_ml_odds: primary.home_ml_odds ?? null, draw_ml_odds: primary.draw_ml_odds ?? null, away_ml_odds: primary.away_ml_odds ?? null,
        bookmakers: books,
      },
    }));
  }
  return out;
}

async function fetchSoccerSlateDirect(mode, league) {
  if (mode === "demo") {
    const games = getSoccerDemoGames(league).map(enrichGame);
    settleHistoryFromGames(games);
    return { source: "demo", message: `已載入足球模擬資料（共 ${games.length} 場，含英超/西甲/德甲/義甲）`, games };
  }
  const slugs = CFG.SOCCER_LEAGUES[league] ? [league] : CFG.SOCCER_ORDER;
  const upcoming = mode === "tomorrow";
  try {
    const batches = await Promise.all(slugs.map(s => fetchSoccerSingleLeague(s, upcoming).catch(() => [])));
    const games = batches.flat();
    const ord = { in: 0, pre: 1, post: 2 };
    games.sort((a, b) => (ord[a.raw.game_state] ?? 1) - (ord[b.raw.game_state] ?? 1) || String(a.start_time_tw).localeCompare(String(b.start_time_tw)));
    const settled = settleHistoryFromGames(games);
    const nowStr = nowTwStr();
    if (games.length) {
      try { localStorage.setItem(`soccer_cache_${league}_${mode}`, JSON.stringify({ updated_at: nowStr, games })); } catch {}
    }
    const label = slugs.length > 1 ? "足球四大聯賽" : CFG.SOCCER_LEAGUES[slugs[0]].name;
    const liveCnt = games.filter(g => g.raw.game_state === "in").length;
    const finalCnt = games.filter(g => g.raw.game_state === "post").length;
    const sTag = settled > 0 ? `｜自動對獎 ${settled} 筆` : "";
    return {
      source: "espn_live",
      message: games.length ? `已更新 ${label} 共 ${games.length} 場（進行中 ${liveCnt}/完場 ${finalCnt}）${sTag}｜${nowStr.slice(11)}` : `目前無 ${label} 排定賽程，可切「明日/近期」或「模擬模式」`,
      games,
    };
  } catch (err) {
    try {
      const cached = JSON.parse(localStorage.getItem(`soccer_cache_${league}_${mode}`) || "null");
      if (cached && cached.games?.length) return { source: "sqlite_cache", message: `網路逾時，已載入足球快取（${cached.games.length} 場）`, games: cached.games };
    } catch {}
    return { source: "empty", message: `足球賽程連線異常（${err.message}），可切換「模擬模式」`, games: [] };
  }
}

function canonicalSportClient(rawSport) {
  const s = String(rawSport || "other").trim().toLowerCase();
  if (["nba", "basketball", "bball"].includes(s)) return "basketball";
  if (["soccer", "football_soccer"].includes(s)) return "soccer";
  if (["baseball", "mlb", "cpbl", "npb", "kbo"].includes(s)) return "baseball";
  if (["hockey", "nhl", "ice_hockey"].includes(s)) return "hockey";
  if (["tennis", "atp", "wta"].includes(s)) return "tennis";
  if (["badminton", "bwf"].includes(s)) return "badminton";
  if (["volleyball"].includes(s)) return "volleyball";
  if (["football", "nfl", "american_football"].includes(s)) return "football";
  if (["esports", "lol", "cs2", "valorant", "dota2"].includes(s)) return "esports";
  return s || "other";
}

async function loadTwParlayGamesClient(targetLeague = "tw_all") {
  try {
    let data = null;
    for (const baseUrl of [CFG.TW_PARLAY_JSON_URL, "./tw_sports_parlay.json"]) {
      try {
        const d = await fetchJson(`${baseUrl}?t=${Date.now()}`, 5000);
        if (d && Array.isArray(d.games)) { data = d; break; }
      } catch {}
    }
    if (!data || !Array.isArray(data.games)) return null;
    if (data.updated_at) {
      const parsedMs = Date.parse(String(data.updated_at).replace(" ", "T") + "+08:00");
      if (!Number.isNaN(parsedMs)) {
        const ageHrs = (Date.now() - parsedMs) / 3600000;
        if (ageHrs > CFG.TW_PARLAY_MAX_AGE_HOURS) return null;
      }
    }
    const want = String(targetLeague || "tw_all").toLowerCase();
    const out = [];
    for (let i = 0; i < data.games.length; i++) {
      const it = data.games[i];
      if (!it || typeof it !== "object") continue;
      let minLegs = Number(it.parlay_min_legs ?? (it.is_single === true ? 1 : 2));
      if (it.is_single === true) minLegs = 1;
      if (minLegs > 2) continue;
      const isSingle = minLegs === 1 || it.is_single === true;
      const rawSp = String(it.sport || "other").toLowerCase();
      const canon = canonicalSportClient(rawSp);
      if (want === "nba" && canon !== "basketball") continue;
      if (want === "soccer_all" && canon !== "soccer") continue;
      if (CFG.SOCCER_LEAGUES[want] && String(it.league_slug || "").toLowerCase() !== want) continue;

      const isSoc = canon === "soccer", isBball = canon === "basketball";
      const hName = it.home_team || "主隊", aName = it.away_team || "客隊";
      const hT = isSoc ? translateSoccerTeam(it.home_abbr, hName) : (isBball ? translateTeam(it.home_abbr, hName) : { full: hName, short: it.home_short || hName, abbr: (it.home_abbr || hName.slice(0, 4)).toUpperCase() });
      const aT = isSoc ? translateSoccerTeam(it.away_abbr, aName) : (isBball ? translateTeam(it.away_abbr, aName) : { full: aName, short: it.away_short || aName, abbr: (it.away_abbr || aName.slice(0, 4)).toUpperCase() });

      const odds = it.tw_odds || {};
      const fac = it.factors || {};
      const parlayLabel = isSingle ? "單場" : `過${minLegs}關`;
      const oddsSource = `台灣運彩 (${parlayLabel})`;
      const spVal = odds.home_spread != null ? Number(odds.home_spread) : ((odds.home_ml_odds && odds.away_ml_odds) ? 0.0 : null);
      const hSpOdds = odds.home_spread_odds ?? (odds.home_spread == null ? odds.home_ml_odds : null);
      const aSpOdds = odds.away_spread_odds ?? (odds.home_spread == null ? odds.away_ml_odds : null);
      const code = String(it.tw_lottery_code || "").trim();
      let detZh = odds.home_spread != null
        ? (Number(odds.home_spread) === 0 ? "平手盤" : Number(odds.home_spread) < 0 ? `${hT.short} ${odds.home_spread}` : `${aT.short} ${-odds.home_spread}`)
        : (odds.home_ml_odds && odds.away_ml_odds ? `不讓分 ${hT.short} ${odds.home_ml_odds}` : "");
      if (code) detZh = detZh ? `[${code}] ${detZh}` : `編號 ${code}`;

      const books = (spVal != null || odds.over_under != null || odds.home_ml_odds != null) ? [{
        bookmaker_key: "tw_sports_lottery", bookmaker: oddsSource,
        home_spread: spVal, open_spread: odds.open_spread ?? null,
        home_spread_odds: hSpOdds, away_spread_odds: aSpOdds,
        home_ml_odds: odds.home_ml_odds ?? null, draw_ml_odds: odds.draw_ml_odds ?? null, away_ml_odds: odds.away_ml_odds ?? null,
        over_under: odds.over_under ?? null, over_odds: odds.over_odds ?? null, under_odds: odds.under_odds ?? null,
        details_zh: detZh,
      }] : [];

      const hDiff = fac.home_point_diff ?? (fac.home_ppg != null && fac.home_opp_ppg != null ? Number((fac.home_ppg - fac.home_opp_ppg).toFixed(2)) : null);
      const aDiff = fac.away_point_diff ?? (fac.away_ppg != null && fac.away_opp_ppg != null ? Number((fac.away_ppg - fac.away_opp_ppg).toFixed(2)) : null);

      out.push(enrichGame({
        game_id: String(it.game_id || `TW_${i}`),
        sport: isBball && rawSp === "nba" ? "nba" : canon,
        league_slug: String(it.league_slug || canon),
        league_name: it.league_name || CFG.SPORT_ZH[canon] || "其他運動",
        start_time_tw: String(it.start_time_tw || "").includes("台灣時間") ? it.start_time_tw : `${it.start_time_tw || ""} (台灣時間)`,
        status: it.status || "尚未開賽",
        home_team: hT.full, home_abbr: hT.abbr,
        home_record: fac.home_record || "-", home_home_record: fac.home_home_record || "-", home_last10: fac.home_last10 || fac.home_form || "-",
        away_team: aT.full, away_abbr: aT.abbr,
        away_record: fac.away_record || "-", away_away_record: fac.away_away_record || "-", away_last10: fac.away_last10 || fac.away_form || "-",
        home_b2b: !!fac.home_b2b, away_b2b: !!fac.away_b2b,
        ref_spread: spVal, ref_over_under: odds.over_under ?? null, odds_details: detZh,
        injuries: it.injuries || [],
        raw: {
          sport: isBball && rawSp === "nba" ? "nba" : canon,
          canonical_sport: canon, sport_zh: CFG.SPORT_ZH[canon] || "其他運動",
          league_slug: String(it.league_slug || canon), league_name: it.league_name || CFG.SPORT_ZH[canon] || "其他運動",
          home_short: hT.short, away_short: aT.short, game_state: it.game_state || "pre",
          home_score: it.home_score ?? null, away_score: it.away_score ?? null,
          home_linescores: [], away_linescores: [],
          home_point_diff: hDiff, away_point_diff: aDiff,
          home_ppg: fac.home_ppg ?? null, away_ppg: fac.away_ppg ?? null,
          home_opp_ppg: fac.home_opp_ppg ?? null, away_opp_ppg: fac.away_opp_ppg ?? null,
          home_streak: fac.home_streak || "", away_streak: fac.away_streak || "",
          home_form: fac.home_form || fac.home_last10 || "", away_form: fac.away_form || fac.away_last10 || "",
          home_rest_days: fac.home_rest_days ?? null, away_rest_days: fac.away_rest_days ?? null,
          home_3in4: !!fac.home_3in4, away_3in4: !!fac.away_3in4,
          home_games_7d: fac.home_games_7d ?? null, away_games_7d: fac.away_games_7d ?? null,
          open_spread: odds.open_spread ?? null, odds_provider: oddsSource,
          home_spread_odds: hSpOdds, away_spread_odds: aSpOdds,
          home_ml_odds: odds.home_ml_odds ?? null, draw_ml_odds: odds.draw_ml_odds ?? null, away_ml_odds: odds.away_ml_odds ?? null,
          over_odds: odds.over_odds ?? null, under_odds: odds.under_odds ?? null,
          bookmakers: books,
          is_tw_lottery: true, tw_lottery_code: code, is_single: isSingle,
          parlay_min_legs: minLegs, parlay_label: parlayLabel,
          news_summary: it.news_summary || "", key_metrics: it.key_metrics || {},
        },
      }));
    }
    if (!out.length) return null;
    out.sort((a, b) => (a.raw.is_single ? 0 : 1) - (b.raw.is_single ? 0 : 1) || String(a.start_time_tw).localeCompare(String(b.start_time_tw)));
    const sCnt = out.filter(g => g.raw.is_single).length;
    return {
      source: "espn_live",
      message: `已載入台灣運彩 2 關內共 ${out.length} 場（單場 ${sCnt} / 過2關 ${out.length - sCnt}｜更新：${String(data.updated_at || "").slice(0, 16)}）`,
      games: out,
    };
  } catch {
    return null;
  }
}

async function fetchSlateDirect(mode) {
  if (mode !== "demo" && mode !== "tomorrow" && currentDataSource === "tw") {
    const twRes = await loadTwParlayGamesClient(currentLeague);
    if (twRes && twRes.games.length) {
      settleHistoryFromGames(twRes.games);
      return twRes;
    }
  }
  if (currentLeague !== "nba" && currentLeague !== "tw_all") return fetchSoccerSlateDirect(mode, currentLeague);
  if (mode === "demo") {
    const games = getDemoGames().map(enrichGame);
    settleHistoryFromGames(games);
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
        let g7 = 0;
        for (let i = 1; i <= 7; i++) if (recent[i]?.has(abbr)) g7++;
        return { rest, b2b: p1, t3in4: (p1 + p2 + p3) >= 2, g7 };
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
          home_team_id: String(hC.team?.id || ""), away_team_id: String(aC.team?.id || ""),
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
          home_games_7d: hR.g7, away_games_7d: aR.g7,
          open_spread: primary.open_spread ?? null, bookmakers: books,
        },
      });
      games.push(g);
    }

    const nowStr = nowTwStr();
    const settled = settleHistoryFromGames(games);
    if (games.length) {
      saveOddsSnapshotsClient(games);
      try { localStorage.setItem(`nba_cache_${mode}`, JSON.stringify({ updated_at: nowStr, games })); } catch {}
    }
    const liveCnt = games.filter(g => g.raw.game_state === "in").length;
    const finalCnt = games.filter(g => g.raw.game_state === "post").length;
    const bookTag = Object.keys(multiRes.map).length ? "｜多莊家賠率" : "｜ESPN/DraftKings 賠率";
    const sTag = settled > 0 ? `｜自動對獎 ${settled} 筆` : "";
    const warn = multiRes.warn ? `（${multiRes.warn}）` : "";
    return {
      source: "espn_live",
      message: games.length ? `已更新 ${slateDate} 共 ${games.length} 場（進行中 ${liveCnt}/結束 ${finalCnt}）${bookTag}${sTag}${warn}｜${nowStr.slice(11)}` : `目前無 ${slateDate} 排定賽程，可切「明日盤口」或「模擬模式」`,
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
// UI 狀態、聯賽切換、歷史紀錄自動對獎與複製功能
// =========================================================================
let currentLeague = "tw_all";
let currentDataSource = "tw"; // "tw" | "espn"
let currentSportFilter = "all";
let currentParlayFilter = "all"; // "all" | "single" | "parlay2"
let currentMode = "today";
let gamesData = [];
let currentGame = null;
let activeBook = null;
let betSide = "auto";
let autoRefreshTimer = null;
let lastCopyText = "";
let historyFilter = "all";

function openGuideModal() { document.getElementById("guideModal").classList.add("open"); }
function closeGuideModal() { document.getElementById("guideModal").classList.remove("open"); }

function switchLeague(league) {
  currentLeague = league;
  document.querySelectorAll(".league-btn").forEach(b => b.classList.toggle("active", b.dataset.league === league));
  if (currentMode === "history") switchMode("today");
  else { closeDetail(); loadGames(currentMode); }
}

function getHistoryLogs() {
  try { return JSON.parse(localStorage.getItem("sports_analysis_logs_v2") || "[]"); } catch { return []; }
}
function saveHistoryLogs(logs) {
  try { localStorage.setItem("sports_analysis_logs_v2", JSON.stringify(logs.slice(0, 150))); } catch {}
}

function evaluateActualOutcomeClient(hScore, aScore, marketSpread, evalSide, marketTotal, totalSideLabel) {
  const diff = (hScore - aScore) + Number(marketSpread || 0);
  let spOut = "push";
  if (Math.abs(diff) > 1e-9) {
    spOut = evalSide === "away" ? (diff < 0 ? "win" : "loss") : (diff > 0 ? "win" : "loss");
  }
  let totOut = "";
  if (marketTotal != null && totalSideLabel) {
    const td = (hScore + aScore) - Number(marketTotal);
    if (Math.abs(td) <= 1e-9) totOut = "push";
    else if (totalSideLabel.includes("大") || totalSideLabel.includes("Over")) totOut = td > 0 ? "win" : "loss";
    else totOut = td < 0 ? "win" : "loss";
  }
  return { spOut, totOut };
}

function settleHistoryFromGames(games) {
  const finalMap = {};
  for (const g of games || []) {
    if (g.raw?.game_state === "post" && g.raw.home_score != null && g.raw.away_score != null) {
      finalMap[g.game_id] = { h: g.raw.home_score, a: g.raw.away_score, st: g.status || "已結束" };
    }
  }
  if (!Object.keys(finalMap).length) return 0;
  const logs = getHistoryLogs();
  let changed = 0;
  for (const log of logs) {
    if (log.spread_outcome && log.spread_outcome !== "pending") continue;
    const hit = finalMap[log.game_id];
    if (!hit) continue;
    const { spOut, totOut } = evaluateActualOutcomeClient(hit.h, hit.a, log.market_spread, log.evaluated_side, log.market_total, log.total_side_label);
    log.actual_home_score = hit.h;
    log.actual_away_score = hit.a;
    log.actual_status = hit.st;
    log.spread_outcome = spOut;
    log.total_outcome = totOut;
    changed++;
  }
  if (changed > 0) saveHistoryLogs(logs);
  return changed;
}

async function syncPendingHistoryScores() {
  const btn = document.getElementById("btnSyncHistory");
  const msgEl = document.getElementById("histSyncMsg");
  const logs = getHistoryLogs();
  const pending = logs.filter(x => (!x.spread_outcome || x.spread_outcome === "pending") && x.game_id && !String(x.game_id).startsWith("DEMO_"));
  if (!pending.length) {
    msgEl.style.color = "var(--green)";
    msgEl.textContent = "所有真實賽事紀錄皆已結算，無待開獎場次！";
    return;
  }
  btn.disabled = true; btn.textContent = "查詢中...";
  msgEl.style.color = "var(--yellow)";
  msgEl.textContent = `正在向 ESPN 查詢 ${pending.length} 筆待開獎賽事比分...`;

  const cache = {};
  let settled = 0;
  for (const rec of pending) {
    const key = `${rec.sport}_${rec.league_slug}_${rec.game_id}`;
    if (!(key in cache)) {
      const url = rec.sport === "soccer" && CFG.SOCCER_LEAGUES[rec.league_slug]
        ? `https://site.api.espn.com/apis/site/v2/sports/soccer/${rec.league_slug}/summary?event=${encodeURIComponent(rec.game_id)}`
        : `${CFG.ESPN_SUMMARY}?event=${encodeURIComponent(rec.game_id)}`;
      try {
        const d = await fetchJson(url, 8000);
        const comp = d.header?.competitions?.[0];
        if (comp?.status?.type?.state === "post") {
          const hC = (comp.competitors || []).find(c => c.homeAway === "home");
          const aC = (comp.competitors || []).find(c => c.homeAway === "away");
          if (hC?.score != null && aC?.score != null) {
            cache[key] = { h: parseInt(hC.score, 10), a: parseInt(aC.score, 10), st: "已完賽" };
          } else cache[key] = null;
        } else cache[key] = null;
      } catch { cache[key] = null; }
    }
    const res = cache[key];
    if (res) {
      const { spOut, totOut } = evaluateActualOutcomeClient(res.h, res.a, rec.market_spread, rec.evaluated_side, rec.market_total, rec.total_side_label);
      rec.actual_home_score = res.h; rec.actual_away_score = res.a; rec.actual_status = res.st;
      rec.spread_outcome = spOut; rec.total_outcome = totOut;
      settled++;
    }
  }
  saveHistoryLogs(logs);
  btn.disabled = false; btn.textContent = "🔄 同步賽果";
  msgEl.style.color = settled > 0 ? "var(--green)" : "var(--text-sec)";
  msgEl.textContent = `自動對獎完成：本次新結算 ${settled} 筆！（未完賽場次將保留待開獎）`;
  renderHistoryView();
}

function setHistoryFilter(f) {
  historyFilter = f;
  document.querySelectorAll("[data-hfilter]").forEach(b => b.classList.toggle("active", b.dataset.hfilter === f));
  renderHistoryView();
}

function renderHistoryView() {
  const allLogs = getHistoryLogs();
  const filtered = allLogs.filter(x => {
    if (historyFilter === "nba") return (x.sport || "nba") === "nba";
    if (historyFilter === "soccer") return x.sport === "soccer";
    if (historyFilter === "pending") return !x.spread_outcome || x.spread_outcome === "pending";
    return true;
  });

  let sw = 0, sl = 0, sp = 0, pend = 0, tw = 0, tl = 0, tp = 0, prof = 0, staked = 0;
  for (const x of filtered) {
    const od = Number(x.decimal_odds || CFG.DEFAULT_ODDS);
    if (x.spread_outcome === "win") { sw++; staked += 1; prof += Math.max(0, od - 1); }
    else if (x.spread_outcome === "loss") { sl++; staked += 1; prof -= 1; }
    else if (x.spread_outcome === "push") sp++;
    else pend++;
    if (x.total_outcome === "win") tw++;
    else if (x.total_outcome === "loss") tl++;
    else if (x.total_outcome === "push") tp++;
  }
  const wr = (sw + sl) > 0 ? `${(sw / (sw + sl) * 100).toFixed(1)}%` : "--";
  const roi = staked > 0 ? `${prof >= 0 ? "+" : ""}${(prof / staked * 100).toFixed(1)}%` : "--";
  const twr = (tw + tl) > 0 ? `${(tw / (tw + tl) * 100).toFixed(1)}%` : "--";

  document.getElementById("hKpiTotal").textContent = `${filtered.length} 筆`;
  document.getElementById("hKpiTotalSub").textContent = `已結算 ${sw + sl + sp} ｜ 待開獎 ${pend}`;
  document.getElementById("hKpiSpread").textContent = `${sw}勝 ${sl}負 ${sp}走`;
  document.getElementById("hKpiSpread").style.color = (sw + sl > 0 && sw / (sw + sl) >= 0.52) ? "var(--green)" : "var(--yellow)";
  document.getElementById("hKpiSpreadSub").textContent = `過盤勝率：${wr}`;
  document.getElementById("hKpiRoi").textContent = `${prof >= 0 ? "+" : ""}${prof.toFixed(2)} U`;
  document.getElementById("hKpiRoi").style.color = prof > 0 ? "var(--green)" : (prof < 0 ? "var(--red)" : "var(--white)");
  document.getElementById("hKpiRoiSub").textContent = `均注 ROI：${roi}`;
  document.getElementById("hKpiOu").textContent = `${tw}勝 ${tl}負 ${tp}走`;
  document.getElementById("hKpiOuSub").textContent = `大小勝率：${twr}`;

  const listEl = document.getElementById("historyList");
  if (!filtered.length) {
    listEl.innerHTML = `<div class="loading-box">尚無符合條件的歷史紀錄。<br/>點選賽事並按「即時計算並寫入紀錄」即可追蹤分析與實際賽果！</div>`;
    return;
  }

  const badgeMap = {
    win: `<span class="badge green">✓ 過盤 (WIN)</span>`,
    loss: `<span class="badge red">✗ 未過盤 (LOSS)</span>`,
    push: `<span class="badge yellow">— 走水 (PUSH)</span>`,
    pending: `<span class="badge">⏳ 待開獎</span>`,
  };
  listEl.innerHTML = filtered.map(rec => {
    const out = rec.spread_outcome || "pending";
    const unit = rec.sport === "soccer" ? "球" : "分";
    const actualTxt = (rec.actual_home_score != null && rec.actual_away_score != null)
      ? `實際比分：主 ${rec.actual_home_score} : 客 ${rec.actual_away_score}（主差 ${rec.actual_home_score - rec.actual_away_score >= 0 ? "+" : ""}${rec.actual_home_score - rec.actual_away_score}｜總分 ${rec.actual_home_score + rec.actual_away_score}）`
      : "實際比分：待開獎（可點上方「同步賽果」或下方手動補登）";
    const totLine = rec.total_side_label ? `<br/>大小預測：${rec.total_side_label}（預測 ${rec.predicted_total ?? "--"}）` : "";
    return `
      <div class="hist-card ${out}">
        <div class="hist-head">
          <div class="hist-title">[${rec.league_name || "NBA"}] ${rec.matchup}</div>
          <div class="hist-meta">${rec.time || ""}</div>
        </div>
        <div class="hist-body">
          分析建議：<b>${rec.evaluated_side_label || ""}</b> ｜ 賠率 ${Number(rec.decimal_odds || 0).toFixed(2)} ｜ 預測差 ${Number(rec.predicted_margin || 0) >= 0 ? "+" : ""}${Number(rec.predicted_margin || 0).toFixed(2)}${unit} ｜ EV ${Number(rec.ev_percent || 0) >= 0 ? "+" : ""}${Number(rec.ev_percent || 0).toFixed(2)}%${totLine}
        </div>
        <div class="hist-actual">
          <span>${actualTxt}</span>
          ${badgeMap[out] || badgeMap.pending}
        </div>
        <div class="hist-actions">
          <button class="mini-btn" onclick="copyHistoryRecord('${rec.id}')">📋 複製</button>
          <button class="mini-btn sec" onclick="manualSettleHistory('${rec.id}')">✏ 手動補賽果</button>
          <button class="mini-btn sec" style="color:#FCA5A5" onclick="deleteHistoryRecord('${rec.id}')">刪除</button>
        </div>
      </div>`;
  }).join("");
}

function copyHistoryRecord(id) {
  const rec = getHistoryLogs().find(x => String(x.id) === String(id));
  if (!rec) return;
  const outZh = { win: "過盤 ✓", loss: "未過盤 ✗", push: "走水 —", pending: "待開獎" }[rec.spread_outcome || "pending"] || "待開獎";
  let txt = rec.copy_summary || `【${rec.league_name || "NBA"}】${rec.matchup} → ${rec.evaluated_side_label} (賠率 ${rec.decimal_odds}, EV ${rec.ev_percent}%)`;
  txt += (rec.actual_home_score != null && rec.actual_away_score != null)
    ? `\n▶ 實際賽果：主 ${rec.actual_home_score} : 客 ${rec.actual_away_score}（判定：${outZh}）`
    : `\n▶ 實際賽果：${outZh}`;
  copyPlainText(txt, () => {
    const el = document.getElementById("histSyncMsg");
    el.style.color = "var(--green)";
    el.textContent = `✓ 已複製「${rec.matchup}」歷史分析與賽果！`;
  });
}

function manualSettleHistory(id) {
  const logs = getHistoryLogs();
  const rec = logs.find(x => String(x.id) === String(id));
  if (!rec) return;
  const hStr = prompt(`輸入【${rec.matchup}】主隊最終得分：`, rec.actual_home_score ?? "");
  if (hStr === null) return;
  const aStr = prompt(`輸入【${rec.matchup}】客隊最終得分：`, rec.actual_away_score ?? "");
  if (aStr === null) return;
  const h = parseInt(hStr, 10), a = parseInt(aStr, 10);
  if (Number.isNaN(h) || Number.isNaN(a) || h < 0 || a < 0) { alert("請輸入有效非負整數比分"); return; }
  const { spOut, totOut } = evaluateActualOutcomeClient(h, a, rec.market_spread, rec.evaluated_side, rec.market_total, rec.total_side_label);
  rec.actual_home_score = h; rec.actual_away_score = a; rec.actual_status = "手動結算";
  rec.spread_outcome = spOut; rec.total_outcome = totOut;
  saveHistoryLogs(logs);
  renderHistoryView();
}

function deleteHistoryRecord(id) {
  if (!confirm("確定刪除此筆歷史分析紀錄？")) return;
  saveHistoryLogs(getHistoryLogs().filter(x => String(x.id) !== String(id)));
  renderHistoryView();
}

function copyPlainText(text, onOk) {
  if (navigator.clipboard && navigator.clipboard.writeText) {
    navigator.clipboard.writeText(text).then(onOk).catch(() => { fallbackCopy(text, null); onOk(); });
  } else { fallbackCopy(text, null); onOk(); }
}

function copyRecommendationText() {
  if (!lastCopyText) return;
  const btn = document.getElementById("btnCopyRec");
  copyPlainText(lastCopyText, () => {
    btn.textContent = "✓ 已複製！";
    setTimeout(() => { btn.textContent = "📋 複製客觀情報"; }, 2000);
  });
}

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
  if (mode === "history" && !isProUnlocked()) {
    openLicenseModal("「歷史紀錄與自動對獎」為完整版專屬功能，請輸入開通碼解鎖！");
    return;
  }
  currentMode = mode;
  document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.mode === mode));
  if (mode === "history") {
    currentGame = null;
    document.getElementById("listView").classList.add("hidden");
    document.getElementById("detailView").classList.remove("open");
    document.getElementById("backtestView")?.classList.remove("open");
    document.getElementById("historyView").classList.add("open");
    renderHistoryView();
    return;
  }
  if (mode === "backtest") {
    currentGame = null;
    document.getElementById("listView").classList.add("hidden");
    document.getElementById("detailView").classList.remove("open");
    document.getElementById("historyView").classList.remove("open");
    document.getElementById("backtestView")?.classList.add("open");
    runBacktestClient();
    return;
  }
  document.getElementById("historyView").classList.remove("open");
  document.getElementById("backtestView")?.classList.remove("open");
  closeDetail();
  loadGames(mode);
}

function toggleDataSourceClient() {
  currentDataSource = currentDataSource === "tw" ? "espn" : "tw";
  const btn = document.getElementById("btnSourceToggle");
  if (btn) {
    btn.textContent = currentDataSource === "tw" ? "🇹🇼 運彩" : "🌐 ESPN";
    btn.classList.toggle("active", currentDataSource === "tw");
  }
  closeDetail();
  loadGames(currentMode);
}

function setParlayFilterClient(pf) {
  currentParlayFilter = pf;
  document.querySelectorAll("[data-pfilter]").forEach(b => b.classList.toggle("active", b.dataset.pfilter === pf));
  renderGamesList();
}

function setSportFilterClient(sk) {
  currentSportFilter = sk;
  renderSportFilterBarClient();
  renderGamesList();
}

function renderSportFilterBarClient() {
  const bar = document.getElementById("sportFilterBar");
  if (!bar) return;
  const counts = {};
  for (const g of gamesData) {
    const canon = canonicalSportClient(g.raw?.canonical_sport || g.sport || "nba");
    counts[canon] = (counts[canon] || 0) + 1;
  }
  const keys = Object.keys(counts);
  if (keys.length <= 1) { bar.innerHTML = ""; return; }
  const items = [{ k: "all", l: "全部運動", c: gamesData.length }, ...keys.map(k => ({ k, l: CFG.SPORT_ZH[k] || k, c: counts[k] }))];
  bar.innerHTML = items.map(it => {
    const act = it.k === currentSportFilter;
    const st = act ? "background:#FACC15;color:#121212;font-weight:900;cursor:pointer;padding:5px 10px;" : "background:#222;color:#D4D4D8;border:1px solid #363636;cursor:pointer;padding:5px 10px;";
    return `<span class="badge" style="${st}" onclick="setSportFilterClient('${it.k}')">${it.l} (${it.c})</span>`;
  }).join("");
}

async function loadGames(mode) {
  if (mode === "history") { renderHistoryView(); return; }
  const label = currentLeague === "tw_all" ? "台灣運彩全運動 2 關內" : (currentLeague === "nba" ? "NBA" : (currentLeague === "soccer_all" ? "足球四大聯賽" : (CFG.SOCCER_LEAGUES[currentLeague]?.name || "足球")));
  setStatus("loading", `正在載入 ${label} 賽程與盤口情報...`);
  const res = await fetchSlateDirect(mode);
  gamesData = res.games || [];
  currentSportFilter = "all";
  setStatus(res.source, res.message);
  renderSportFilterBarClient();
  renderGamesList();
  if (currentGame) {
    const upd = gamesData.find(g => g.game_id === currentGame.game_id);
    if (upd) openDetail(upd, true);
  }
}

function renderGamesList() {
  const wrap = document.getElementById("gamesList");
  const list = gamesData.filter(g => {
    const raw = g.raw || {};
    const canon = canonicalSportClient(raw.canonical_sport || g.sport || "nba");
    if (currentSportFilter !== "all" && canon !== currentSportFilter) return false;
    const isS = !!raw.is_single;
    if (currentParlayFilter === "single" && !isS) return false;
    if (currentParlayFilter === "parlay2" && isS) return false;
    return true;
  });
  if (!list.length) {
    wrap.innerHTML = `<div class="loading-box">目前無符合篩選條件之賽程。<br/>可點上方「全部 2 關內」或切換「模擬模式」。</div>`;
    return;
  }
  wrap.innerHTML = list.map(g => {
    const raw = g.raw || {};
    const state = raw.game_state || "pre";
    const hasScore = (state === "in" || state === "post") && raw.away_score !== null && raw.home_score !== null;
    const statusCls = state === "in" ? "in" : (state === "post" ? "post" : "pre");
    const statusLabel = state === "in" ? `● LIVE ${g.status}` : g.status;
    const timeShort = (g.start_time_tw || "").replace(" (台灣時間)", "");
    const unlocked = isGameUnlocked(g);

    const badges = [];
    if (raw.is_tw_lottery || raw.tw_lottery_code) {
      badges.push(raw.is_single
        ? `<span class="badge" style="background:#22C55E;color:#121212;font-weight:900;">[★ 單場]</span>`
        : `<span class="badge yellow" style="background:#FACC15;color:#121212;font-weight:900;">[過${raw.parlay_min_legs || 2}關]</span>`);
      if (raw.tw_lottery_code) badges.push(`<span class="badge" style="background:#121212;color:#FACC15;border:1px solid #FACC15;">編號 ${raw.tw_lottery_code}</span>`);
      if (g.league_name) badges.push(`<span class="badge">${g.league_name}</span>`);
    }
    if (!isProUnlocked()) {
      badges.push(unlocked
        ? `<span class="badge" style="background:#FFFFFF;color:#121212;font-weight:900;">🔓 免費示範場</span>`
        : `<span class="badge">🔒 完整版解鎖</span>`);
    }
    if (g.odds_details) badges.push(`<span class="badge yellow">${g.odds_details}</span>`);
    if (g.away_b2b) badges.push(`<span class="badge yellow" style="background:#FACC15;color:#121212;font-weight:900;">${raw.away_short || "客"} B2B</span>`);
    if (g.home_b2b) badges.push(`<span class="badge yellow" style="background:#FACC15;color:#121212;font-weight:900;">${raw.home_short || "主"} B2B</span>`);
    if (raw.away_games_7d >= 4) badges.push(`<span class="badge" style="background:#FFFFFF;color:#121212;font-weight:800;">${raw.away_short || "客"}7天${raw.away_games_7d}戰</span>`);
    if (raw.home_games_7d >= 4) badges.push(`<span class="badge" style="background:#FFFFFF;color:#121212;font-weight:800;">${raw.home_short || "主"}7天${raw.home_games_7d}戰</span>`);
    if (raw.away_rest_days != null && raw.home_rest_days != null) {
      badges.push(`<span class="badge" style="background:#121212;color:#FFFFFF;border:1px solid #444;">休 ${raw.away_rest_days}/${raw.home_rest_days}天</span>`);
    }
    if (g.home_abbr === "DEN") badges.push(`<span class="badge yellow">丹佛高海拔</span>`);

    const topEval = (g.bookmaker_evals || [])[0];
    let evBadge = unlocked ? `<span class="badge">查看情報 →</span>` : `<span class="badge yellow">🔒 立即解鎖</span>`;
    if (unlocked && topEval && topEval.ev_percent != null) {
      evBadge = `<span class="badge ${topEval.ev_percent > 0 ? "green" : "red"}">統計 EV ${topEval.ev_percent > 0 ? "+" : ""}${topEval.ev_percent.toFixed(1)}%</span>`;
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
  const isSoccer = (g.sport || raw.sport) === "soccer";
  document.getElementById("historyView").classList.remove("open");
  document.getElementById("listView").classList.add("hidden");
  document.getElementById("detailView").classList.add("open");
  if (!keepInputs) window.scrollTo({ top: 0, behavior: "instant" });

  // 依 NBA / 足球切換欄位標題
  document.getElementById("lblChkHomeB2B").textContent = isSoccer ? "主隊一週雙賽 (-0.18球)" : "主隊 B2B (-1.5)";
  document.getElementById("lblChkAwayB2B").textContent = isSoccer ? "客隊一週雙賽 (-0.22球)" : "客隊 B2B (-2.5)";
  document.getElementById("lblInpHomeInj").textContent = isSoccer ? "主隊傷停扣球（球）" : "主隊傷兵扣分（分）";
  document.getElementById("lblInpAwayInj").textContent = isSoccer ? "客隊傷停扣球（球）" : "客隊傷兵扣分（分）";
  document.getElementById("lblInpSpread").textContent = isSoccer ? "主隊亞洲讓球（主讓負/受讓正）" : "主隊讓分盤（主讓負/受讓正）";
  document.getElementById("lblInpTotal").textContent = isSoccer ? "盤口大小球（如 2.5）" : "盤口大小分（選填，如 226.5）";
  document.getElementById("dStatsHead").innerHTML = isSoccer
    ? `<tr><th class="left">球隊</th><th>戰績</th><th>積分</th><th>近5場</th><th>場均進</th><th>場均失</th><th>淨球</th><th>排名</th></tr>`
    : `<tr><th class="left">球隊</th><th>總戰績</th><th>主/客</th><th>近10場</th><th>得分</th><th>失分</th><th>淨勝</th><th>氣勢/休兵</th></tr>`;

  document.getElementById("detailStartTime").textContent = (isSoccer ? `[${g.league_name || "足球"}] ` : "") + (g.start_time_tw || "");
  document.getElementById("dAwayName").textContent = g.away_team;
  document.getElementById("dAwaySub").textContent = isSoccer ? `客隊 ${g.away_record || "-"} ｜ 積分 ${g.away_away_record || "-"}` : `客隊 ${g.away_record || "-"} ｜ 客場 ${g.away_away_record || "-"}`;
  document.getElementById("dHomeName").textContent = g.home_team;
  document.getElementById("dHomeSub").textContent = isSoccer ? `主隊 ${g.home_record || "-"} ｜ 積分 ${g.home_home_record || "-"}` : `主隊 ${g.home_record || "-"} ｜ 主場 ${g.home_home_record || "-"}`;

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
  if (raw.home_rest_days != null && raw.away_rest_days != null) bArr.push(`<span class="badge">休兵：客${raw.away_rest_days}天 / 主${raw.home_rest_days}天</span>`);
  if (raw.home_games_7d != null && raw.away_games_7d != null) bArr.push(`<span class="badge yellow">近7天賽程：客${raw.away_games_7d}場 / 主${raw.home_games_7d}場</span>`);
  if (raw.open_spread != null && g.ref_spread != null && raw.open_spread !== g.ref_spread) bArr.push(`<span class="badge blue">盤口異動 ${fmtNum(raw.open_spread, true)} → ${fmtNum(g.ref_spread, true)}</span>`);
  document.getElementById("dBadges").innerHTML = bArr.join("") || `<span class="badge">雙方無特別疲勞警示</span>`;

  if (isSoccer) {
    document.getElementById("dStatsBody").innerHTML = `
      <tr><td class="left" style="font-weight:800">${raw.away_short} (客)</td><td>${g.away_record}</td><td>${g.away_away_record}</td><td>${g.away_last10}</td><td>${raw.away_ppg?.toFixed(2) ?? "--"}</td><td>${raw.away_opp_ppg?.toFixed(2) ?? "--"}</td><td>${raw.away_point_diff != null ? (raw.away_point_diff > 0 ? "+" : "") + raw.away_point_diff.toFixed(2) : "--"}</td><td>${raw.away_seed ? "第" + raw.away_seed + "名" : "-"}</td></tr>
      <tr><td class="left" style="font-weight:800">${raw.home_short} (主)</td><td>${g.home_record}</td><td>${g.home_home_record}</td><td>${g.home_last10}</td><td>${raw.home_ppg?.toFixed(2) ?? "--"}</td><td>${raw.home_opp_ppg?.toFixed(2) ?? "--"}</td><td>${raw.home_point_diff != null ? (raw.home_point_diff > 0 ? "+" : "") + raw.home_point_diff.toFixed(2) : "--"}</td><td>${raw.home_seed ? "第" + raw.home_seed + "名" : "-"}</td></tr>`;
  } else {
    document.getElementById("dStatsBody").innerHTML = `
      <tr><td class="left" style="font-weight:800">${raw.away_short} (客)</td><td>${g.away_record}</td><td>${g.away_away_record}</td><td>${g.away_last10}</td><td>${fmtNum(raw.away_ppg)}</td><td>${fmtNum(raw.away_opp_ppg)}</td><td>${fmtNum(raw.away_point_diff, true)}</td><td>${fmtStreak(raw.away_streak)} / 休${raw.away_rest_days ?? "?"}天</td></tr>
      <tr><td class="left" style="font-weight:800">${raw.home_short} (主)</td><td>${g.home_record}</td><td>${g.home_home_record}</td><td>${g.home_last10}</td><td>${fmtNum(raw.home_ppg)}</td><td>${fmtNum(raw.home_opp_ppg)}</td><td>${fmtNum(raw.home_point_diff, true)}</td><td>${fmtStreak(raw.home_streak)} / 休${raw.home_rest_days ?? "?"}天</td></tr>`;
  }

  const proWrap = document.getElementById("detailProWrap");
  const lockCard = document.getElementById("detailLockedCard");
  if (!isGameUnlocked(g)) {
    if (proWrap) proWrap.style.display = "none";
    if (lockCard) lockCard.style.display = "block";
    document.getElementById("dAdvanced").textContent = "🔒 進階四要素、傷兵權重與模型 EV% 計算為完整版專屬，請點擊下方按鈕輸入開通碼解鎖。";
    return;
  }
  if (proWrap) proWrap.style.display = "block";
  if (lockCard) lockCard.style.display = "none";

  // 台灣運彩過關提醒、外部情報摘要與 key_metrics 補充情報
  const newsBox = document.getElementById("dTwNewsBox");
  if (newsBox) {
    const isTw = !!(raw.is_tw_lottery || raw.tw_lottery_code);
    const newsTxt = String(raw.news_summary || "").trim();
    const km = raw.key_metrics || {};
    const kmParts = Object.entries(km).filter(([, v]) => v != null && v !== "").map(([k, v]) => `${k}：${v}`);
    if (isTw || newsTxt || kmParts.length) {
      const hint = isTw
        ? (raw.is_single
          ? `<div style="color:var(--green);font-weight:800;margin-bottom:4px;">★ 本場為台灣運彩【單場】標的（編號 ${raw.tw_lottery_code || "--"}），可獨立評估分析。</div>`
          : `<div style="color:var(--yellow);font-weight:800;margin-bottom:4px;">★ 本場為台灣運彩【過 ${raw.parlay_min_legs || 2} 關】標的（編號 ${raw.tw_lottery_code || "--"}），需搭配另一場高可信度標的組成 2 串 1。</div>`)
        : "";
      const nHtml = newsTxt ? `<div style="margin-bottom:4px;"><b>📰 外部情報摘要：</b>${newsTxt}</div>` : "";
      const kHtml = kmParts.length ? `<div style="color:var(--text-sec);"><b>📌 補充情報指標：</b>${kmParts.join(" ｜ ")}</div>` : "";
      newsBox.innerHTML = hint + nHtml + kHtml;
      newsBox.style.display = "block";
    } else {
      newsBox.style.display = "none";
    }
  }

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

let _currentIntelDetail = null;

function saveOddsSnapshotsClient(games) {
  try {
    const key = "nba_odds_snapshots_v1";
    const store = JSON.parse(localStorage.getItem(key) || "{}");
    const nowStr = nowTwStr();
    const today = nowStr.slice(0, 10);
    for (const g of games || []) {
      if (!g.game_id || String(g.game_id).startsWith("DEMO_")) continue;
      if (g.ref_spread == null && g.ref_over_under == null) continue;
      const arr = store[g.game_id] || [];
      const last = arr[arr.length - 1];
      if (last && String(last.captured_at || "").startsWith(today) && last.home_spread === g.ref_spread && last.over_under === g.ref_over_under) continue;
      arr.push({ captured_at: nowStr, home_spread: g.ref_spread, over_under: g.ref_over_under });
      store[g.game_id] = arr.slice(-12);
    }
    localStorage.setItem(key, JSON.stringify(store));
  } catch {}
}

function getGameSnapshotsClient(gid) {
  try {
    const store = JSON.parse(localStorage.getItem("nba_odds_snapshots_v1") || "{}");
    return store[gid] || [];
  } catch { return []; }
}

function _fmtI(v, suffix = "", fb = "待串接") {
  if (v === null || v === undefined || v === "" || Number.isNaN(Number(v))) return fb;
  return `${Number(v).toFixed(1)}${suffix}`;
}

async function fetchTeamSeasonIntelClient(teamId) {
  const base = { fg_pct: null, three_pct: null, ft_pct: null, efg_pct: null, tov_pct: null, orb_pct: null, ftr: null, pace_est: null, ortg_est: null };
  if (!teamId) return base;
  try {
    const d = await fetchJson(`https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/${teamId}/statistics`, 7000);
    const raw = {};
    const cats = d.results?.stats?.categories || d.splits?.categories || [];
    for (const c of cats) for (const s of c.stats || []) if (s.name && s.value != null) raw[s.name] = Number(s.value);
    const fgm = raw.avgFieldGoalsMade, fga = raw.avgFieldGoalsAttempted, tpm = raw.avgThreePointFieldGoalsMade;
    const fta = raw.avgFreeThrowsAttempted, orb = raw.avgOffensiveRebounds, tov = raw.avgTurnovers ?? raw.avgTotalTurnovers, pts = raw.avgPoints;
    if (raw.fieldGoalPct != null) base.fg_pct = Number(raw.fieldGoalPct.toFixed(1));
    if (raw.threePointFieldGoalPct != null) base.three_pct = Number(raw.threePointFieldGoalPct.toFixed(1));
    if (raw.freeThrowPct != null) base.ft_pct = Number(raw.freeThrowPct.toFixed(1));
    if (fgm != null && fga > 0) {
      base.efg_pct = Number((((fgm + 0.5 * (tpm || 0)) / fga) * 100).toFixed(1));
      if (fta != null) base.ftr = Number(((fta / fga) * 100).toFixed(1));
    }
    if (fga != null && fta != null && tov != null) {
      const poss = fga - (orb || 0) + tov + 0.44 * fta;
      if (poss > 0) {
        base.pace_est = Number(poss.toFixed(1));
        base.tov_pct = Number(((tov / (fga + 0.44 * fta + tov)) * 100).toFixed(1));
        if (pts != null) base.ortg_est = Number(((pts / poss) * 100).toFixed(1));
      }
    }
    if (orb != null) base.orb_pct = Number(((orb / (orb + 33.5)) * 100).toFixed(1));
  } catch {}
  return base;
}

async function fetchTeamRecentGamesClient(teamId) {
  const base = { l5_ppg: null, l5_opp_ppg: null, l5_total: null, l10_ppg: null, l10_opp_ppg: null, l10_total: null };
  if (!teamId) return base;
  try {
    const d = await fetchJson(`https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/${teamId}/schedule`, 7000);
    const fin = [];
    for (const ev of d.events || []) {
      const comp = ev.competitions?.[0];
      if (comp?.status?.type?.state !== "post") continue;
      let my = null, opp = null;
      for (const c of comp.competitors || []) {
        const sc = typeof c.score === "object" ? Number(c.score?.value) : Number(c.score);
        if (Number.isNaN(sc)) continue;
        if (String(c.team?.id) === String(teamId)) my = sc; else opp = sc;
      }
      if (my != null && opp != null) fin.push([my, opp]);
    }
    if (!fin.length) return base;
    const avg = (arr, fn) => Number((arr.reduce((s, x) => s + fn(x), 0) / arr.length).toFixed(1));
    const l10 = fin.slice(-10), l5 = fin.slice(-5);
    base.l10_ppg = avg(l10, x => x[0]); base.l10_opp_ppg = avg(l10, x => x[1]); base.l10_total = avg(l10, x => x[0] + x[1]);
    base.l5_ppg = avg(l5, x => x[0]); base.l5_opp_ppg = avg(l5, x => x[1]); base.l5_total = avg(l5, x => x[0] + x[1]);
  } catch {}
  return base;
}

function renderClientIntelPanel(g, intel) {
  _currentIntelDetail = intel;
  const raw = g.raw || {};
  const aS = raw.away_short || g.away_abbr || "客隊", hS = raw.home_short || g.home_abbr || "主隊";
  const ca = document.getElementById("intelColAway"), ch = document.getElementById("intelColHome");
  if (ca) ca.textContent = `客：${aS}`;
  if (ch) ch.textContent = `主：${hS}`;
  const aIn = intel?.away || {}, hIn = intel?.home || {};
  const aDrtg = (raw.away_opp_ppg && aIn.pace_est) ? (raw.away_opp_ppg / aIn.pace_est) * 100 : null;
  const hDrtg = (raw.home_opp_ppg && hIn.pace_est) ? (raw.home_opp_ppg / hIn.pace_est) * 100 : null;
  const rows = [
    ["整季得分 / 失分", `${_fmtI(raw.away_ppg)} / ${_fmtI(raw.away_opp_ppg)}`, `${_fmtI(raw.home_ppg)} / ${_fmtI(raw.home_opp_ppg)}`],
    ["近 5 場得失分 (總)", `${_fmtI(aIn.l5_ppg)} / ${_fmtI(aIn.l5_opp_ppg)} (${_fmtI(aIn.l5_total)})`, `${_fmtI(hIn.l5_ppg)} / ${_fmtI(hIn.l5_opp_ppg)} (${_fmtI(hIn.l5_total)})`],
    ["近 10 場得失分 (總)", `${_fmtI(aIn.l10_ppg)} / ${_fmtI(aIn.l10_opp_ppg)} (${_fmtI(aIn.l10_total)})`, `${_fmtI(hIn.l10_ppg)} / ${_fmtI(hIn.l10_opp_ppg)} (${_fmtI(hIn.l10_total)})`],
    ["Pace / ORtg・DRtg", `${_fmtI(aIn.pace_est)} ｜ ${_fmtI(aIn.ortg_est)}/${_fmtI(aDrtg)}`, `${_fmtI(hIn.pace_est)} ｜ ${_fmtI(hIn.ortg_est)}/${_fmtI(hDrtg)}`],
    ["四要素 eFG% / TOV%", `${_fmtI(aIn.efg_pct, "%")} / ${_fmtI(aIn.tov_pct, "%")}`, `${_fmtI(hIn.efg_pct, "%")} / ${_fmtI(hIn.tov_pct, "%")}`],
    ["四要素 ORB% / FTr", `${_fmtI(aIn.orb_pct, "%")} / ${_fmtI(aIn.ftr, "%")}`, `${_fmtI(hIn.orb_pct, "%")} / ${_fmtI(hIn.ftr, "%")}`],
    ["FG% / 3P% / FT%", `${_fmtI(aIn.fg_pct, "%")} / ${_fmtI(aIn.three_pct, "%")} / ${_fmtI(aIn.ft_pct, "%")}`, `${_fmtI(hIn.fg_pct, "%")} / ${_fmtI(hIn.three_pct, "%")} / ${_fmtI(hIn.ft_pct, "%")}`],
  ];
  const tb = document.getElementById("dIntelBody");
  if (tb) tb.innerHTML = rows.map(([l, a, h]) => `<tr><td>${a}</td><td style="color:var(--yellow);font-weight:700">${l}</td><td>${h}</td></tr>`).join("");

  const snaps = getGameSnapshotsClient(g.game_id);
  const tBox = document.getElementById("dTrendsBox");
  if (tBox) {
    tBox.innerHTML = snaps.length
      ? `<b>本機盤口快照軌跡（${snaps.length} 筆）：</b>` + snaps.slice(-4).map(s => `${String(s.captured_at || "").slice(5, 16)} (讓${fmtNum(s.home_spread, true)}/總${fmtNum(s.over_under)})`).join(" → ")
      : "本機盤口快照將於每日更新賽程時自動累積（僅供歷史統計與賽事研究參考）。";
  }
}

function openSingleA4ReportClient() {
  if (!currentGame) return;
  if (!isGameUnlocked(currentGame)) {
    openLicenseModal("「匯出單場 A4 情報表」為完整版專屬功能，請輸入開通碼解鎖！");
    return;
  }
  const g = currentGame, raw = g.raw || {}, intel = _currentIntelDetail || {};
  const aIn = intel.away || {}, hIn = intel.home || {};
  const aS = raw.away_short || g.away_abbr, hS = raw.home_short || g.home_abbr;
  const proWrap = document.getElementById("detailProWrap");
  const lockCard = document.getElementById("detailLockedCard");
  if (!isGameUnlocked(g)) {
    if (proWrap) proWrap.style.display = "none";
    if (lockCard) lockCard.style.display = "block";
    document.getElementById("dAdvanced").textContent = "🔒 進階四要素、傷兵權重與模型 EV% 計算為完整版專屬，請點擊下方按鈕輸入開通碼解鎖。";
    return;
  }
  if (proWrap) proWrap.style.display = "block";
  if (lockCard) lockCard.style.display = "none";

  // 台灣運彩過關提醒、外部情報摘要與 key_metrics 補充情報
  const newsBox = document.getElementById("dTwNewsBox");
  if (newsBox) {
    const isTw = !!(raw.is_tw_lottery || raw.tw_lottery_code);
    const newsTxt = String(raw.news_summary || "").trim();
    const km = raw.key_metrics || {};
    const kmParts = Object.entries(km).filter(([, v]) => v != null && v !== "").map(([k, v]) => `${k}：${v}`);
    if (isTw || newsTxt || kmParts.length) {
      const hint = isTw
        ? (raw.is_single
          ? `<div style="color:var(--green);font-weight:800;margin-bottom:4px;">★ 本場為台灣運彩【單場】標的（編號 ${raw.tw_lottery_code || "--"}），可獨立評估分析。</div>`
          : `<div style="color:var(--yellow);font-weight:800;margin-bottom:4px;">★ 本場為台灣運彩【過 ${raw.parlay_min_legs || 2} 關】標的（編號 ${raw.tw_lottery_code || "--"}），需搭配另一場高可信度標的組成 2 串 1。</div>`)
        : "";
      const nHtml = newsTxt ? `<div style="margin-bottom:4px;"><b>📰 外部情報摘要：</b>${newsTxt}</div>` : "";
      const kHtml = kmParts.length ? `<div style="color:var(--text-sec);"><b>📌 補充情報指標：</b>${kmParts.join(" ｜ ")}</div>` : "";
      newsBox.innerHTML = hint + nHtml + kHtml;
      newsBox.style.display = "block";
    } else {
      newsBox.style.display = "none";
    }
  }

  const inj = g.injuries || [];
  const aInj = inj.filter(x => x.side === "away").map(x => `• ${x.player} (${x.position || "-"}) - ${x.status}`).join("<br>") || "無公開傷病回報";
  const hInj = inj.filter(x => x.side === "home").map(x => `• ${x.player} (${x.position || "-"}) - ${x.status}`).join("<br>") || "無公開傷病回報";
  const html = `<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="UTF-8"><title>A4 賽前客觀情報 — ${aS} @ ${hS}</title><style>@page{size:A4 portrait;margin:10mm}body{font-family:"Microsoft JhengHei",sans-serif;font-size:12px;color:#111;margin:0;padding:16px;background:#f3f4f6}.sheet{max-width:210mm;margin:0 auto;background:#fff;padding:16px;border:1px solid #ddd}.bar{background:#111;color:#fff;padding:10px 14px;border-radius:6px;display:flex;justify-content:space-between;align-items:center}table{width:100%;border-collapse:collapse;margin:8px 0;font-size:11px}th,td{border:1px solid #d1d5db;padding:5px;text-align:center}th{background:#f3f4f6}.no-print{max-width:210mm;margin:0 auto 10px;text-align:right}.btn{background:#111;color:#facc15;border:0;padding:8px 16px;border-radius:6px;font-weight:700;cursor:pointer}@media print{body{background:#fff;padding:0}.no-print{display:none}.sheet{border:0;padding:0}.bar,th{-webkit-print-color-adjust:exact;print-color-adjust:exact}}</style></head><body><div class="no-print"><button class="btn" onclick="window.print()">🖨️ 列印 / 另存 A4 PDF</button></div><div class="sheet"><h2 style="margin:0 0 4px;">賽前客觀數據情報簡報（僅供賽事研究）</h2><div style="font-size:11px;color:#555;margin-bottom:8px;">開賽：${g.start_time_tw || ""} ｜ 產出：${nowTwStr()}</div><div class="bar"><div><b style="color:#facc15;font-size:15px;">客：${g.away_team}</b><br><small>${g.away_record}｜客${g.away_away_record}｜近10 ${g.away_last10}</small></div><div style="font-size:18px;font-weight:800;">VS</div><div style="text-align:right"><b style="color:#facc15;font-size:15px;">主：${g.home_team}</b><br><small>${g.home_record}｜主${g.home_home_record}｜近10 ${g.home_last10}</small></div></div><p style="font-size:11px;"><b>賽程疲勞：</b>${g.away_b2b ? aS + " B2B ｜ " : ""}${g.home_b2b ? hS + " B2B ｜ " : ""}休兵 客${raw.away_rest_days ?? "-"}天 / 主${raw.home_rest_days ?? "-"}天 ｜ 近7天 客${raw.away_games_7d ?? "-"}場 / 主${raw.home_games_7d ?? "-"}場 ｜ 參考讓分 ${fmtNum(g.ref_spread, true)} ｜ 大小線 ${fmtNum(g.ref_over_under)}</p><table><thead><tr><th>客觀指標</th><th>客隊：${aS}</th><th>主隊：${hS}</th></tr></thead><tbody><tr><td>整季得分 / 失分</td><td>${_fmtI(raw.away_ppg)} / ${_fmtI(raw.away_opp_ppg)}</td><td>${_fmtI(raw.home_ppg)} / ${_fmtI(raw.home_opp_ppg)}</td></tr><tr><td>近 5 場得失分 (總)</td><td>${_fmtI(aIn.l5_ppg)} / ${_fmtI(aIn.l5_opp_ppg)} (${_fmtI(aIn.l5_total)})</td><td>${_fmtI(hIn.l5_ppg)} / ${_fmtI(hIn.l5_opp_ppg)} (${_fmtI(hIn.l5_total)})</td></tr><tr><td>近 10 場得失分 (總)</td><td>${_fmtI(aIn.l10_ppg)} / ${_fmtI(aIn.l10_opp_ppg)} (${_fmtI(aIn.l10_total)})</td><td>${_fmtI(hIn.l10_ppg)} / ${_fmtI(hIn.l10_opp_ppg)} (${_fmtI(hIn.l10_total)})</td></tr><tr><td>估算 Pace / ORtg</td><td>${_fmtI(aIn.pace_est)} / ${_fmtI(aIn.ortg_est)}</td><td>${_fmtI(hIn.pace_est)} / ${_fmtI(hIn.ortg_est)}</td></tr><tr><td>四要素 eFG% / TOV%</td><td>${_fmtI(aIn.efg_pct, "%")} / ${_fmtI(aIn.tov_pct, "%")}</td><td>${_fmtI(hIn.efg_pct, "%")} / ${_fmtI(hIn.tov_pct, "%")}</td></tr><tr><td>四要素 ORB% / FTr</td><td>${_fmtI(aIn.orb_pct, "%")} / ${_fmtI(aIn.ftr, "%")}</td><td>${_fmtI(hIn.orb_pct, "%")} / ${_fmtI(hIn.ftr, "%")}</td></tr></tbody></table><table><thead><tr><th>客隊傷病（${aS}）</th><th>主隊傷病（${hS}）</th></tr></thead><tbody><tr><td style="text-align:left">${aInj}</td><td style="text-align:left">${hInj}</td></tr></tbody></table><p style="font-size:10px;color:#666;border-top:1px dashed #aaa;padding-top:6px;">免責聲明：本報表所載之客觀數據指標與歷史統計僅供賽事研究參考，不含任何投注建議或獲利保證。</p></div></body></html>`;
  const w = window.open("", "_blank");
  if (w) { w.document.open(); w.document.write(html); w.document.close(); }
}

function openDailyA4ReportClient() {
  if (!isProUnlocked()) {
    openLicenseModal("「匯出當日全賽程 A4 總覽」為完整版專屬功能，請輸入開通碼解鎖！");
    return;
  }
  if (!gamesData.length) { alert("目前無賽事資料，請先更新賽程。"); return; }
  const rows = gamesData.map(g => {
    const raw = g.raw || {};
    const aS = raw.away_short || g.away_abbr, hS = raw.home_short || g.home_abbr;
    const fat = [g.away_b2b ? `${aS} B2B` : "", g.home_b2b ? `${hS} B2B` : "", `休 ${raw.away_rest_days ?? "-"}/${raw.home_rest_days ?? "-"}天`, `7天 ${raw.away_games_7d ?? "-"}/${raw.home_games_7d ?? "-"}場`].filter(Boolean).join(" ｜ ");
    return `<tr><td><b>${aS} @ ${hS}</b><br><small>${(g.start_time_tw || "").replace(" (台灣時間)", "")}</small></td><td>${g.away_record} (客${g.away_away_record})<br>${g.home_record} (主${g.home_home_record})</td><td>${fat}</td><td>主讓 ${fmtNum(g.ref_spread, true)}<br>總分 ${fmtNum(g.ref_over_under)}</td></tr>`;
  }).join("");
  const html = `<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="UTF-8"><title>當日重點賽事 A4 情報總覽</title><style>@page{size:A4 portrait;margin:10mm}body{font-family:"Microsoft JhengHei",sans-serif;font-size:12px;color:#111;margin:0;padding:16px;background:#f3f4f6}.sheet{max-width:210mm;margin:0 auto;background:#fff;padding:16px;border:1px solid #ddd}table{width:100%;border-collapse:collapse;margin:8px 0;font-size:11px}th,td{border:1px solid #d1d5db;padding:5px;text-align:left}th{background:#f3f4f6}.no-print{max-width:210mm;margin:0 auto 10px;text-align:right}.btn{background:#111;color:#facc15;border:0;padding:8px 16px;border-radius:6px;font-weight:700;cursor:pointer}@media print{body{background:#fff;padding:0}.no-print{display:none}.sheet{border:0;padding:0}th{-webkit-print-color-adjust:exact;print-color-adjust:exact}}</style></head><body><div class="no-print"><button class="btn" onclick="window.print()">🖨️ 列印 / 另存 A4 PDF</button></div><div class="sheet"><h2 style="margin:0 0 4px;">當日重點賽事客觀數據情報總覽（共 ${gamesData.length} 場）</h2><div style="font-size:11px;color:#555;margin-bottom:8px;">產出時間：${nowTwStr()} ｜ 客觀數據指標・僅供賽事研究</div><table><thead><tr><th>對戰 / 時間</th><th>戰績與主客分化</th><th>賽程疲勞標籤</th><th>基準盤口</th></tr></thead><tbody>${rows}</tbody></table><p style="font-size:10px;color:#666;border-top:1px dashed #aaa;padding-top:6px;">免責聲明：本報表所載之客觀數據指標與歷史統計僅供賽事研究參考，不含任何投注建議或獲利保證。</p></div></body></html>`;
  const w = window.open("", "_blank");
  if (w) { w.document.open(); w.document.write(html); w.document.close(); }
}

async function loadGameDetailStats(g) {
  const box = document.getElementById("dAdvanced");
  const isSoccer = (g.sport || g.raw?.sport) === "soccer";
  if (String(g.game_id).startsWith("TW_")) {
    box.textContent = "資料來源：台灣運彩全運動情報 JSON（已套用真實賠率與多因子可信度模型）。";
    renderClientIntelPanel(g, {});
    return;
  }
  if (g.game_id.startsWith("DEMO_")) {
    box.textContent = isSoccer
      ? "進階足球數據（模擬）：控球率 56% vs 44% ｜ 射門 15 vs 10 ｜ 射正 6 vs 4 ｜ 角球 7 vs 4"
      : "進階攻防（模擬）：投籃 48.5% vs 46.2% ｜ 三分 37.8% vs 35.1% ｜ 籃板 45.2 vs 43.1 ｜ 助攻 28.4 vs 25.8 ｜ ESPN BPI 主隊勝率 61.5%";
    renderClientIntelPanel(g, isSoccer ? {} : {
      home: { fg_pct: 49.6, three_pct: 38.1, ft_pct: 78.4, efg_pct: 56.2, tov_pct: 12.1, orb_pct: 26.8, ftr: 25.4, pace_est: 99.4, ortg_est: 118.9, l5_ppg: 121.4, l5_opp_ppg: 110.2, l5_total: 231.6, l10_ppg: 119.1, l10_opp_ppg: 111.5, l10_total: 230.6 },
      away: { fg_pct: 47.4, three_pct: 35.6, ft_pct: 79.1, efg_pct: 53.1, tov_pct: 13.8, orb_pct: 23.4, ftr: 28.2, pace_est: 100.6, ortg_est: 112.7, l5_ppg: 110.8, l5_opp_ppg: 114.6, l5_total: 225.4, l10_ppg: 112.9, l10_opp_ppg: 113.1, l10_total: 226.0 },
    });
    return;
  }
  renderClientIntelPanel(g, {});
  box.textContent = isSoccer ? "正在載入足球進階數據（控球率 / 射門 / 射正 / 角球）..." : "正在載入兩隊賽季四要素、近 5/10 場得失分與 BPI...";
  try {
    const url = isSoccer
      ? `https://site.api.espn.com/apis/site/v2/sports/soccer/${g.league_slug || "eng.1"}/summary?event=${encodeURIComponent(g.game_id)}`
      : `${CFG.ESPN_SUMMARY}?event=${encodeURIComponent(g.game_id)}`;
    const d = await fetchJson(url, 8000);
    if (!currentGame || currentGame.game_id !== g.game_id) return;
    if (!isSoccer) {
      const hId = g.raw?.home_team_id || (d.header?.competitions?.[0]?.competitors || []).find(c => c.homeAway === "home")?.team?.id || "";
      const aId = g.raw?.away_team_id || (d.header?.competitions?.[0]?.competitors || []).find(c => c.homeAway === "away")?.team?.id || "";
      Promise.all([
        fetchTeamSeasonIntelClient(hId),
        fetchTeamSeasonIntelClient(aId),
        fetchTeamRecentGamesClient(hId),
        fetchTeamRecentGamesClient(aId),
      ]).then(([hs, as, hr, ar]) => {
        if (currentGame && currentGame.game_id === g.game_id) {
          renderClientIntelPanel(g, { home: { ...hs, ...hr }, away: { ...as, ...ar } });
        }
      }).catch(() => {});
    }
    const ts = {};
    for (const te of d.boxscore?.teams || []) {
      const key = isSoccer ? String(te.team?.abbreviation || "").toUpperCase() : translateTeam(te.team?.abbreviation, te.team?.displayName).abbr;
      const m = {};
      for (const s of te.statistics || []) if (s.name && s.displayValue) m[s.name] = s.displayValue;
      ts[key] = m;
    }
    const aSt = ts[g.away_abbr] || {}, hSt = ts[g.home_abbr] || {};
    const parts = [];
    if (isSoccer && (Object.keys(aSt).length || Object.keys(hSt).length)) {
      parts.push(`控球：${g.raw.home_short} ${hSt.possessionPct ?? "-"}% vs ${g.raw.away_short} ${aSt.possessionPct ?? "-"}%`);
      parts.push(`射門：${hSt.totalShots ?? "-"} vs ${aSt.totalShots ?? "-"}`);
      parts.push(`射正：${hSt.shotsOnTarget ?? "-"} vs ${aSt.shotsOnTarget ?? "-"}`);
      parts.push(`角球：${hSt.wonCorners ?? "-"} vs ${aSt.wonCorners ?? "-"}`);
      parts.push(`黃牌：${hSt.yellowCards ?? "-"} vs ${aSt.yellowCards ?? "-"}`);
    } else if (Object.keys(aSt).length || Object.keys(hSt).length) {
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
      const logs = getHistoryLogs();
      const isSoccer = r.sport === "soccer";
      const isFinal = currentGame.raw?.game_state === "post" && currentGame.raw.home_score != null && currentGame.raw.away_score != null;
      const matchup = isSoccer ? `${currentGame.raw.home_short} vs ${currentGame.raw.away_short}` : `${currentGame.raw.away_short} @ ${currentGame.raw.home_short}`;
      const copyText = formatBettingCopyText(currentGame, r);
      const outRes = isFinal ? evaluateActualOutcomeClient(currentGame.raw.home_score, currentGame.raw.away_score, r.market_spread, r.evaluated_side, r.market_total, r.total_side_label) : { spOut: "pending", totOut: "" };
      logs.unshift({
        id: `${Date.now()}_${Math.random().toString(36).slice(2, 6)}`,
        time: nowTwStr(),
        game_id: currentGame.game_id,
        sport: r.sport || "nba",
        league_slug: currentGame.league_slug || (isSoccer ? "eng.1" : "nba"),
        league_name: r.league_name || "NBA",
        matchup,
        evaluated_side: r.evaluated_side,
        evaluated_side_label: r.evaluated_side_label,
        market_spread: r.market_spread,
        market_total: r.market_total,
        decimal_odds: r.decimal_odds,
        predicted_margin: r.predicted_margin,
        predicted_total: r.predicted_total,
        total_side_label: r.total_side_label,
        edge: r.edge,
        ev_percent: r.ev_percent,
        kelly_fraction_pct: r.kelly_fraction_pct,
        actual_home_score: isFinal ? currentGame.raw.home_score : null,
        actual_away_score: isFinal ? currentGame.raw.away_score : null,
        actual_status: isFinal ? (currentGame.status || "已結束") : "未完賽",
        spread_outcome: outRes.spOut,
        total_outcome: outRes.totOut,
        copy_summary: copyText,
      });
      saveHistoryLogs(logs);
      errEl.style.color = "var(--green)";
      errEl.textContent = "✓ 已完成試算並寫入「📊 歷史紀錄」！";
      setTimeout(() => { errEl.textContent = ""; errEl.style.color = "var(--red)"; }, 2400);
    }
  } catch (e) {
    errEl.textContent = e.message || "計算失敗";
  }
}

function renderPrediction(r) {
  const homeShort = currentGame?.raw?.home_short || "主隊";
  const isSoccer = r.sport === "soccer";
  const unit = isSoccer ? "球" : "分";

  if (isSoccer && r.expected_home_goals != null) {
    document.getElementById("mMargin").textContent = `主 ${r.expected_home_goals.toFixed(2)} : 客 ${r.expected_away_goals.toFixed(2)}`;
    document.getElementById("mMarginSub").textContent = `1X2 主${(r.home_ml_win_probability * 100).toFixed(0)}% / 和${((r.draw_probability || 0) * 100).toFixed(0)}% / 客${((r.away_ml_win_probability || 0) * 100).toFixed(0)}%`;
  } else {
    document.getElementById("mMargin").textContent = `${homeShort} ${fmtNum(r.predicted_margin, true)}`;
    document.getElementById("mMarginSub").textContent = `公平盤 ${fmtNum(r.predicted_spread, true)} ｜ 獨贏 ${(r.home_ml_win_probability * 100).toFixed(1)}%`;
  }

  const edgeEl = document.getElementById("mEdge");
  edgeEl.textContent = `${r.edge > 0 ? "+" : ""}${r.edge.toFixed(2)} ${unit}`;
  edgeEl.style.color = r.is_notable_edge ? (r.ev_percent > 0 ? "var(--green)" : "var(--yellow)") : (r.edge > 0 ? "var(--white)" : "var(--red)");
  document.getElementById("mEdgeSub").textContent = `${r.evaluated_side_label} ${r.is_notable_edge ? "★值得關注" : ""}`;

  const evEl = document.getElementById("mEv");
  evEl.textContent = `${r.ev_percent > 0 ? "+" : ""}${r.ev_percent.toFixed(2)}%`;
  evEl.style.color = r.ev_percent > 0 ? "var(--green)" : "var(--red)";
  const pushTxt = r.push_probability > 0.005 ? `/走${(r.push_probability * 100).toFixed(0)}%` : "";
  document.getElementById("mEvSub").textContent = `勝率 ${(r.win_probability * 100).toFixed(1)}%${pushTxt} ｜ 賠率 ${r.decimal_odds.toFixed(2)}`;

  const kEl = document.getElementById("mKelly");
  kEl.textContent = `${r.kelly_fraction_pct.toFixed(2)}%`;
  kEl.style.color = r.kelly_fraction_pct > 0 ? "var(--yellow)" : "var(--red)";
  document.getElementById("mKellySub").textContent = r.kelly_fraction_pct > 0 ? "1/4 凱利風險比例（研究參考）" : "EV ≤ 0，無正向統計偏差";

  document.getElementById("resultBanner").className = "banner " + r.signal_level;
  const recEl = document.getElementById("bRec");
  recEl.textContent = `統計指標：${r.recommendation} → ${r.evaluated_side_label}（參考 ${r.odds_source} ${r.decimal_odds.toFixed(2)}）`;
  recEl.style.color = r.signal_level === "positive" ? "var(--green)" : (r.signal_level === "warning" ? "var(--yellow)" : "var(--red)");

  const totEl = document.getElementById("bTotal");
  const prec = isSoccer ? 2 : 1;
  if (r.predicted_total != null && r.total_edge != null && r.total_ev_percent != null) {
    totEl.textContent = `${isSoccer ? "大小球" : "大小分"}：預測 ${r.predicted_total.toFixed(prec)} vs 盤口 ${r.market_total} → ${r.total_side_label} ｜ EV ${r.total_ev_percent > 0 ? "+" : ""}${r.total_ev_percent.toFixed(2)}% ｜ 1/4 凱利 ${r.total_kelly_pct.toFixed(2)}%`;
    totEl.style.color = r.total_ev_percent > 0 ? "var(--green)" : "var(--text-sec)";
  } else if (r.predicted_total != null) {
    totEl.textContent = `${isSoccer ? "大小球" : "大小分"}模型推估：${r.predicted_total.toFixed(prec)} ${unit}（填入盤口大小即可算 EV%）`;
    totEl.style.color = "var(--text-sec)";
  } else {
    totEl.textContent = "大小分模型：尚無場均攻防數據。";
  }

  if (isSoccer) {
    document.getElementById("bBreak").textContent = `${r.strength_method} ｜ ${r.soccer_1x2_note}`;
  } else {
    const alt = r.altitude_adj ? `+海拔${fmtNum(r.altitude_adj, true)}` : "";
    const confLine = r.confidence_summary ? `${r.confidence_summary} ｜ ` : "";
    document.getElementById("bBreak").textContent =
      `${confLine}${r.strength_method}：實力(主${fmtNum(r.home_strength, true)}/客${fmtNum(r.away_strength, true)}) ｜ 主客分化${fmtNum(r.split_adj, true)} ｜ 動能${fmtNum(r.momentum_adj, true)} ｜ 主場${fmtNum(r.home_court_adj, true)}${alt} ｜ B2B(主${fmtNum(r.home_b2b_adj, true)}/客${fmtNum(r.away_b2b_adj, true)}) ｜ 傷兵(主${fmtNum(r.home_injury_adj, true)}/客${fmtNum(r.away_injury_adj, true)})`;
  }

  lastCopyText = formatBettingCopyText(currentGame, r);
  const cpBox = document.getElementById("copyPreviewBox");
  if (cpBox) cpBox.value = lastCopyText;
}

function resetResultUI(msg) {
  ["mMargin", "mEdge", "mEv", "mKelly", "mMarginSub", "mEdgeSub", "mEvSub", "mKellySub"].forEach(id => document.getElementById(id).textContent = "--");
  document.getElementById("resultBanner").className = "banner";
  document.getElementById("bRec").textContent = msg;
  document.getElementById("bRec").style.color = "var(--text-sec)";
  document.getElementById("bTotal").textContent = "大小分模型預測：--";
  document.getElementById("bBreak").textContent = "全因子模型拆解：--";
  lastCopyText = "";
  const cpBox = document.getElementById("copyPreviewBox");
  if (cpBox) cpBox.value = "";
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

// =========================================================================
// 策略回測・ROI・最大回撤・資金曲線・風險警示（第 26 號工作單）
// =========================================================================
let btSourceMode = "espn7";
let btStakeMode = "flat";

function setBtSource(src) {
  btSourceMode = src;
  document.querySelectorAll("[data-btsrc]").forEach(b => b.classList.toggle("active", b.dataset.btsrc === src));
  runBacktestClient();
}

function setBtStakeMode(mode) {
  btStakeMode = mode;
  document.querySelectorAll("[data-btstake]").forEach(b => b.classList.toggle("active", b.dataset.btstake === mode));
  runBacktestClient();
}

function _btRollbackRec(rec, won) {
  if (!rec || !String(rec).includes("-")) return rec || "";
  const parts = String(rec).trim().split("-");
  let w = parseInt(parts[0], 10), l = parseInt(parts[1], 10);
  if (Number.isNaN(w) || Number.isNaN(l)) return rec;
  if (won && w > 0) w -= 1;
  else if (!won && l > 0) l -= 1;
  return `${w}-${l}`;
}

function getCachedBacktestHistory() {
  try {
    const arr = JSON.parse(localStorage.getItem("nba_backtest_history_v1") || "[]");
    return Array.isArray(arr) ? arr : [];
  } catch { return []; }
}

function saveCachedBacktestHistory(rows) {
  try { localStorage.setItem("nba_backtest_history_v1", JSON.stringify(rows.slice(-400))); } catch {}
}

async function syncAndRunBacktestClient() {
  if (btSourceMode === "logs") { runBacktestClient(); return; }
  const btn = document.getElementById("btnBtSync");
  const msgEl = document.getElementById("btStatusMsg");
  const days = btSourceMode === "espn14" ? 14 : 7;
  if (btn) { btn.disabled = true; btn.textContent = "同步中..."; }
  msgEl.textContent = `正在抓取 ESPN 近 ${days} 天歷史完賽比分與真實收盤賠率...`;

  try {
    const existing = getCachedBacktestHistory();
    const byId = new Map(existing.map(x => [String(x.game_id), x]));
    const nowTwMs = Date.now() + 8 * 3600 * 1000;
    const leadDays = 3;
    const dates = [];
    for (let off = days + leadDays; off >= 1; off--) {
      const dt = new Date(nowTwMs - off * 86400000);
      const ymd = `${dt.getUTCFullYear()}${String(dt.getUTCMonth() + 1).padStart(2, "0")}${String(dt.getUTCDate()).padStart(2, "0")}`;
      dates.push(ymd);
    }

    // 同步 30 隊 Standings 攻防效率與近 10 場（18 因素）
    const standingsMap = {};
    try {
      const stData = await fetchJson(CFG.ESPN_STANDINGS, 8000);
      for (const conf of stData.children || []) {
        for (const en of conf.standings?.entries || []) {
          const t = translateTeam(en.team?.abbreviation, en.team?.displayName);
          const info = {};
          for (const st of en.stats || []) {
            const nm = String(st.name || "").toLowerCase(), ab = String(st.abbreviation || "").toUpperCase();
            if (ab === "L10" || nm.includes("last ten")) info.last10 = st.displayValue || "";
            else if (nm === "differential" && st.value != null) info.point_diff = Number(st.value);
            else if (nm === "avgpointsfor" && st.value != null) info.ppg = Number(st.value);
            else if (nm === "avgpointsagainst" && st.value != null) info.opp_ppg = Number(st.value);
          }
          standingsMap[t.abbr] = info;
        }
      }
    } catch {}

    const dayEvents = {};
    await Promise.all(dates.map(async ymd => {
      try {
        const d = await fetchJson(`${CFG.ESPN_SCOREBOARD}?dates=${ymd}`, 9000);
        dayEvents[ymd] = d.events || [];
      } catch { dayEvents[ymd] = []; }
    }));

    const playedByIdx = {};
    const lastVenue = {};
    const toFetchOdds = [];
    for (let i = 0; i < dates.length; i++) {
      const ymd = dates[i];
      const todaySet = new Set();
      const venuesToday = {};
      const getFatigue = ab => {
        const p1 = (playedByIdx[i - 1] || new Set()).has(ab);
        const p2 = (playedByIdx[i - 2] || new Set()).has(ab);
        const p3 = (playedByIdx[i - 3] || new Set()).has(ab);
        return { rest: p1 ? 0 : (p2 ? 1 : (p3 ? 2 : 3)), b2b: p1, is3in4: (Number(p1) + Number(p2) + Number(p3)) >= 2 };
      };
      for (const ev of dayEvents[ymd] || []) {
        const comp = ev.competitions?.[0];
        const hC = (comp?.competitors || []).find(c => c.homeAway === "home");
        const aC = (comp?.competitors || []).find(c => c.homeAway === "away");
        if (!hC || !aC) continue;
        const hT = translateTeam(hC.team?.abbreviation, hC.team?.displayName);
        const aT = translateTeam(aC.team?.abbreviation, aC.team?.displayName);
        todaySet.add(hT.abbr); todaySet.add(aT.abbr);
        venuesToday[hT.abbr] = hT.abbr; venuesToday[aT.abbr] = hT.abbr;
        if (i < leadDays) continue;
        if (String(ev.status?.type?.state || "").toLowerCase() !== "post") continue;
        const gid = String(ev.id || "");
        if (!gid || (byId.has(gid) && byId.get(gid).closing_spread != null && byId.get(gid).schema_v === 18)) continue;
        const hSc = parseInt(hC.score, 10), aSc = parseInt(aC.score, 10);
        if (Number.isNaN(hSc) || Number.isNaN(aSc)) continue;
        const getR = (c, t) => (c.records || []).find(r => (r.type || "").toLowerCase() === t || (r.name || "").toLowerCase() === t)?.summary || "";
        const homeWon = hSc > aSc;
        const hf = getFatigue(hT.abbr), af = getFatigue(aT.abbr);
        const hs = standingsMap[hT.abbr] || {}, as = standingsMap[aT.abbr] || {};
        toFetchOdds.push({
          schema_v: 18,
          game_id: gid,
          game_date: `${ymd.slice(0, 4)}-${ymd.slice(4, 6)}-${ymd.slice(6, 8)}`,
          home_team: hT.full, home_short: hT.short, home_abbr: hT.abbr,
          away_team: aT.full, away_short: aT.short, away_abbr: aT.abbr,
          home_record: _btRollbackRec(getR(hC, "total"), homeWon),
          away_record: _btRollbackRec(getR(aC, "total"), !homeWon),
          home_home_record: _btRollbackRec(getR(hC, "home"), homeWon),
          away_away_record: _btRollbackRec(getR(aC, "road"), !homeWon),
          home_last10: hs.last10 || "", away_last10: as.last10 || "",
          home_point_diff: hs.point_diff ?? null, away_point_diff: as.point_diff ?? null,
          home_ppg: hs.ppg ?? null, away_ppg: as.ppg ?? null,
          home_opp_ppg: hs.opp_ppg ?? null, away_opp_ppg: as.opp_ppg ?? null,
          home_b2b: hf.b2b, away_b2b: af.b2b,
          home_3in4: hf.is3in4, away_3in4: af.is3in4,
          home_rest_days: hf.rest, away_rest_days: af.rest,
          away_prev_venue_abbr: lastVenue[aT.abbr] || aT.abbr,
          home_score: hSc, away_score: aSc,
          closing_spread: null, open_spread: null, closing_total: null,
          home_spread_odds: null, away_spread_odds: null, odds_provider: "",
          officials: [], season_series: "", home_rotation_out: 0, away_rotation_out: 0,
        });
      }
      playedByIdx[i] = todaySet;
      Object.assign(lastVenue, venuesToday);
    }

    msgEl.textContent = `找到 ${toFetchOdds.length} 場新完賽，正在擷取收盤盤口移動、裁判、對戰與輪替缺陣（18 因素）...`;
    const batchSize = 6;
    for (let i = 0; i < toFetchOdds.length; i += batchSize) {
      const slice = toFetchOdds.slice(i, i + batchSize);
      await Promise.all(slice.map(async rec => {
        try {
          const sd = await fetchJson(`${CFG.ESPN_SUMMARY}?event=${encodeURIComponent(rec.game_id)}`, 8000);
          const books = parseEspnBooks(sd.pickcenter || []);
          if (books.length) {
            rec.closing_spread = books[0].home_spread;
            rec.open_spread = books[0].open_spread;
            rec.closing_total = books[0].over_under;
            rec.home_spread_odds = books[0].home_spread_odds;
            rec.away_spread_odds = books[0].away_spread_odds;
            rec.odds_provider = books[0].bookmaker;
          }
          rec.officials = (sd.gameInfo?.officials || []).map(o => o.fullName || o.displayName || "").filter(Boolean);
          const s0 = (sd.seasonseries || [])[0];
          if (s0) rec.season_series = s0.summary || s0.seriesScore || "";
          for (const tb of (sd.boxscore?.players || [])) {
            const ab = translateTeam(tb.team?.abbreviation, tb.team?.displayName).abbr;
            let dnp = 0;
            for (const grp of tb.statistics || []) {
              for (const ath of grp.athletes || []) {
                if (ath.didNotPlay && !String(ath.reason || "").toLowerCase().includes("coach")) dnp++;
              }
            }
            if (ab === rec.home_abbr) rec.home_rotation_out = Math.min(6, dnp);
            else if (ab === rec.away_abbr) rec.away_rotation_out = Math.min(6, dnp);
          }
        } catch {}
        byId.set(rec.game_id, rec);
      }));
    }

    const merged = Array.from(byId.values()).sort((a, b) => String(a.game_date).localeCompare(String(b.game_date)) || String(a.game_id).localeCompare(String(b.game_id)));
    saveCachedBacktestHistory(merged);
    msgEl.textContent = `同步完成！本機已快取 ${merged.filter(x => x.closing_spread != null).length} 場含收盤賠率之 NBA 歷史賽事。`;
  } catch (err) {
    msgEl.textContent = `同步異常：${err.message}`;
  } finally {
    if (btn) { btn.disabled = false; btn.textContent = "🔄 同步賽果賠率"; }
    runBacktestClient();
  }
}

function runBacktestClient() {
  const minEv = Number(document.getElementById("btMinEv")?.value || 0);
  const minEdge = Number(document.getElementById("btMinEdge")?.value || 0);
  const initBankroll = Math.max(100, Number(document.getElementById("btBankroll")?.value || 10000));
  const flatStake = Math.max(10, Math.round(initBankroll * 0.02));

  let candidates = [];
  let totalScanned = 0;

  if (btSourceMode === "logs") {
    const logs = getHistoryLogs().filter(x => ["win", "loss", "push"].includes(String(x.spread_outcome || "").toLowerCase())).reverse();
    totalScanned = logs.length;
    for (const it of logs) {
      const ev = Number(it.ev_percent || 0), edge = Number(it.edge || 0);
      if (ev < minEv || edge < minEdge) continue;
      candidates.push({
        game_date: String(it.time || "").slice(0, 10),
        matchup: it.matchup || "",
        side_label: it.evaluated_side_label || "",
        decimal_odds: Number(it.decimal_odds || CFG.DEFAULT_ODDS),
        edge, ev_percent: ev, kelly_pct: Number(it.kelly_fraction_pct || 0),
        actual_home_score: Number(it.actual_home_score || 0),
        actual_away_score: Number(it.actual_away_score || 0),
        outcome: String(it.spread_outcome).toLowerCase(),
      });
    }
  } else {
    const days = btSourceMode === "espn14" ? 14 : 7;
    const cutoffDt = new Date(Date.now() + 8 * 3600 * 1000 - (days + 1) * 86400000);
    const cutoff = `${cutoffDt.getUTCFullYear()}-${String(cutoffDt.getUTCMonth() + 1).padStart(2, "0")}-${String(cutoffDt.getUTCDate()).padStart(2, "0")}`;
    const rows = getCachedBacktestHistory().filter(r => r.closing_spread != null && r.game_date >= cutoff);
    totalScanned = rows.length;
    for (const r of rows) {
      const g = {
        home_team: r.home_team, home_abbr: r.home_abbr, away_team: r.away_team, away_abbr: r.away_abbr,
        home_record: r.home_record, away_record: r.away_record,
        home_home_record: r.home_home_record, away_away_record: r.away_away_record,
        home_last10: r.home_last10 || "", away_last10: r.away_last10 || "",
        home_b2b: !!r.home_b2b, away_b2b: !!r.away_b2b,
        raw: {
          home_short: r.home_short || r.home_team, away_short: r.away_short || r.away_team,
          home_point_diff: r.home_point_diff, away_point_diff: r.away_point_diff,
          home_ppg: r.home_ppg, away_ppg: r.away_ppg,
          home_opp_ppg: r.home_opp_ppg, away_opp_ppg: r.away_opp_ppg,
          home_3in4: !!r.home_3in4, away_3in4: !!r.away_3in4,
          home_rest_days: r.home_rest_days, away_rest_days: r.away_rest_days,
          away_prev_venue_abbr: r.away_prev_venue_abbr || "",
          open_spread: r.open_spread, officials: r.officials || [],
          season_series: r.season_series || "",
          home_rotation_out: r.home_rotation_out || 0, away_rotation_out: r.away_rotation_out || 0,
        },
      };
      try {
        const hRot = Number(r.home_rotation_out || 0), aRot = Number(r.away_rotation_out || 0);
        const pred = evaluateGame(g, {
          home_b2b: !!r.home_b2b, away_b2b: !!r.away_b2b,
          home_injury_penalty: hRot > 0 ? Math.min(3, hRot * 0.45) : 0,
          away_injury_penalty: aRot > 0 ? Math.min(3, aRot * 0.45) : 0,
          market_spread: Number(r.closing_spread),
          market_total: r.closing_total,
          decimal_odds: CFG.DEFAULT_ODDS,
          home_spread_odds: r.home_spread_odds,
          away_spread_odds: r.away_spread_odds,
          bet_side: "auto",
          odds_source: r.odds_provider || "收盤盤",
          use_manual_odds: false,
        });
        if (pred.ev_percent < minEv || pred.edge < minEdge) continue;
        const diff = (Number(r.home_score) - Number(r.away_score)) + Number(r.closing_spread);
        let outcome = "push";
        if (Math.abs(diff) > 1e-9) {
          outcome = pred.evaluated_side === "away" ? (diff < 0 ? "win" : "loss") : (diff > 0 ? "win" : "loss");
        }
        candidates.push({
          game_date: r.game_date,
          matchup: `${g.raw.away_short} @ ${g.raw.home_short}`,
          side_label: pred.evaluated_side_label,
          decimal_odds: pred.decimal_odds,
          edge: pred.edge,
          ev_percent: pred.ev_percent,
          kelly_pct: pred.kelly_fraction_pct,
          actual_home_score: Number(r.home_score),
          actual_away_score: Number(r.away_score),
          outcome,
        });
      } catch {}
    }
  }

  // 模擬資金曲線與 MDD
  let equity = initBankroll, expEq = initBankroll, peak = initBankroll, peakDate = "起始";
  let maxDdPct = 0, maxDdAmt = 0, mddRange = "--";
  let wins = 0, losses = 0, pushes = 0, totalStaked = 0, netProfit = 0, sumEv = 0, sumOdds = 0;
  let curLoss = 0, maxLoss = 0;
  const trades = [];
  const curve = [{ step: 0, date: "起始", equity, expEq, outcome: "start" }];

  for (let i = 0; i < candidates.length; i++) {
    const c = candidates[i];
    const stake = btStakeMode === "kelly"
      ? (c.kelly_pct > 0 ? Math.max(10, equity * Math.min(c.kelly_pct, 5) / 100) : Math.max(10, equity * 0.01))
      : Math.min(flatStake, equity);
    if (stake <= 0) break;
    let profit = 0;
    if (c.outcome === "win") { profit = stake * (c.decimal_odds - 1); wins++; totalStaked += stake; curLoss = 0; }
    else if (c.outcome === "loss") { profit = -stake; losses++; totalStaked += stake; curLoss++; maxLoss = Math.max(maxLoss, curLoss); }
    else { pushes++; }

    equity = Math.max(0, equity + profit);
    expEq += stake * (c.ev_percent / 100);
    netProfit += profit;
    sumEv += c.ev_percent;
    sumOdds += c.decimal_odds;

    if (equity >= peak) { peak = equity; peakDate = c.game_date; }
    const ddAmt = Math.max(0, peak - equity);
    const ddPct = peak > 0 ? (ddAmt / peak) * 100 : 0;
    if (ddPct > maxDdPct) { maxDdPct = ddPct; maxDdAmt = ddAmt; mddRange = `${peakDate}→${c.game_date}`; }

    trades.push({ step: i + 1, ...c, stake, profit, equity, ddPct });
    curve.push({ step: i + 1, date: c.game_date, equity, expEq, outcome: c.outcome });
  }

  const nBets = trades.length;
  const decided = wins + losses;
  const wr = decided > 0 ? (wins / decided) * 100 : null;
  const avgOdds = nBets > 0 ? sumOdds / nBets : null;
  const beWr = avgOdds ? 100 / avgOdds : null;
  const avgEv = nBets > 0 ? sumEv / nBets : null;
  const roi = totalStaked > 0 ? (netProfit / totalStaked) * 100 : null;

  document.getElementById("btKpiBets").textContent = `${nBets} 場`;
  document.getElementById("btKpiBetsSub").textContent = `共掃描 ${totalScanned} 場`;
  const wrEl = document.getElementById("btKpiWr");
  wrEl.textContent = wr != null ? `${wr.toFixed(1)}%` : "--";
  wrEl.style.color = (wr != null && beWr != null && wr >= beWr) ? "var(--green)" : (wr != null ? "var(--red)" : "var(--white)");
  document.getElementById("btKpiWrSub").textContent = `${wins}勝${losses}負${pushes}走${beWr ? `｜兩平${beWr.toFixed(1)}%` : ""}`;

  const evEl = document.getElementById("btKpiEv");
  evEl.textContent = avgEv != null ? `${avgEv > 0 ? "+" : ""}${avgEv.toFixed(2)}%` : "--";
  evEl.style.color = (avgEv || 0) > 0 ? "var(--green)" : "var(--white)";
  document.getElementById("btKpiEvSub").textContent = avgOdds ? `均賠 ${avgOdds.toFixed(2)}` : "--";

  const roiEl = document.getElementById("btKpiRoi");
  roiEl.textContent = roi != null ? `${roi > 0 ? "+" : ""}${roi.toFixed(2)}%` : "--";
  roiEl.style.color = (roi || 0) > 0 ? "var(--green)" : ((roi || 0) < 0 ? "var(--red)" : "var(--white)");
  document.getElementById("btKpiRoiSub").textContent = `損益 ${netProfit >= 0 ? "+" : ""}${Math.round(netProfit)}`;

  const mddEl = document.getElementById("btKpiMdd");
  mddEl.textContent = `-${maxDdPct.toFixed(1)}%`;
  mddEl.style.color = maxDdPct >= 20 ? "var(--red)" : (maxDdPct >= 10 ? "var(--amber)" : "var(--green)");
  document.getElementById("btKpiMddSub").textContent = `-$${Math.round(maxDdAmt)}`;

  const eqEl = document.getElementById("btKpiEq");
  eqEl.textContent = `$${Math.round(equity).toLocaleString()}`;
  eqEl.style.color = equity >= initBankroll ? "var(--green)" : "var(--red)";
  document.getElementById("btKpiEqSub").textContent = `最長連敗 ${maxLoss} 場`;

  renderBacktestSvgChart(curve, initBankroll, equity);
  renderBacktestAlerts({ nBets, roi, avgEv, beWr, maxDdPct, maxDdAmt, mddRange, maxLoss, curLoss });

  document.getElementById("btTradesTitle").textContent = `歷史賽果與收盤賠率明細（${nBets} 筆）`;
  document.getElementById("btTradesBody").innerHTML = nBets ? trades.slice().reverse().map(t => {
    const oTag = t.outcome === "win" ? `<span style="color:var(--green);font-weight:800">✓過</span>` : (t.outcome === "loss" ? `<span style="color:var(--red);font-weight:800">✗倒</span>` : `<span style="color:var(--amber)">—走</span>`);
    const pCol = t.profit > 0 ? "var(--green)" : (t.profit < 0 ? "var(--red)" : "var(--text-sec)");
    return `<tr><td>${t.step}</td><td>${t.game_date.slice(5)}</td><td class="left">${t.matchup}</td><td class="left" style="color:var(--yellow)">${t.side_label}</td><td>${t.decimal_odds.toFixed(2)}</td><td>${t.ev_percent > 0 ? "+" : ""}${t.ev_percent.toFixed(1)}%</td><td>${t.actual_home_score}:${t.actual_away_score}</td><td>${oTag}</td><td style="color:${pCol};font-weight:700">${t.profit >= 0 ? "+" : ""}${Math.round(t.profit)}</td><td>$${Math.round(t.equity).toLocaleString()}</td><td>-${t.ddPct.toFixed(1)}%</td></tr>`;
  }).join("") : `<tr><td colspan="11" style="color:var(--text-muted);padding:16px;">尚無資料，請點右上角「🔄 同步賽果賠率」抓取 ESPN 歷史賽事與收盤賠率。</td></tr>`;
}

function renderBacktestSvgChart(pts, initial, finalEq) {
  const wrap = document.getElementById("btChartWrap");
  if (!wrap) return;
  if (pts.length < 2) {
    wrap.innerHTML = `<div class="loading-box" style="padding:20px;">請點擊「🔄 同步賽果賠率」後繪製資金曲線</div>`;
    return;
  }
  const w = 640, h = 210, pl = 56, pr = 14, pt = 18, pb = 24;
  const pw = w - pl - pr, ph = h - pt - pb, n = pts.length - 1;
  const vals = pts.flatMap(p => [p.equity, p.expEq]).concat([initial]);
  let yMin = Math.min(...vals), yMax = Math.max(...vals);
  const span = Math.max(yMax - yMin, initial * 0.05, 100);
  yMin -= span * 0.08; yMax += span * 0.08;
  const sx = s => pl + (s / Math.max(1, n)) * pw;
  const sy = v => pt + (1 - (v - yMin) / Math.max(1e-6, yMax - yMin)) * ph;

  let grid = "";
  for (let i = 0; i < 5; i++) {
    const gv = yMin + (i / 4) * (yMax - yMin), gy = sy(gv);
    grid += `<line x1="${pl}" y1="${gy.toFixed(1)}" x2="${w - pr}" y2="${gy.toFixed(1)}" stroke="#292929"/>` +
      `<text x="${pl - 6}" y="${(gy + 3).toFixed(1)}" fill="#9CA3AF" font-size="10" text-anchor="end">$${Math.round(gv).toLocaleString()}</text>`;
  }
  const by = sy(initial).toFixed(1);
  const col = finalEq >= initial ? "#22C55E" : "#EF4444";
  const expPts = pts.map(p => `${sx(p.step).toFixed(1)},${sy(p.expEq).toFixed(1)}`).join(" ");
  const actPts = pts.map(p => `${sx(p.step).toFixed(1)},${sy(p.equity).toFixed(1)}`).join(" ");
  const area = `${sx(0).toFixed(1)},${(pt + ph).toFixed(1)} ${actPts} ${sx(n).toFixed(1)},${(pt + ph).toFixed(1)}`;
  const fill = finalEq >= initial ? "rgba(34,197,94,0.14)" : "rgba(239,68,68,0.14)";
  const dots = pts.slice(1).map(p => {
    const dc = p.outcome === "win" ? "#22C55E" : (p.outcome === "loss" ? "#EF4444" : "#F59E0B");
    return `<circle cx="${sx(p.step).toFixed(1)}" cy="${sy(p.equity).toFixed(1)}" r="2.8" fill="${dc}"/>`;
  }).join("");

  wrap.innerHTML = `<svg width="100%" viewBox="0 0 ${w} ${h}" style="background:#141414;border-radius:10px;border:1px solid #333;">
    ${grid}
    <line x1="${pl}" y1="${by}" x2="${w - pr}" y2="${by}" stroke="#6B7280" stroke-dasharray="4,4"/>
    <polyline fill="none" stroke="#60A5FA" stroke-width="1.6" stroke-dasharray="5,3" points="${expPts}"/>
    <polygon fill="${fill}" points="${area}"/>
    <polyline fill="none" stroke="${col}" stroke-width="2.4" points="${actPts}"/>
    ${dots}
    <text x="${pl}" y="${h - 6}" fill="#9CA3AF" font-size="10">起點 (${pts[1].date})</text>
    <text x="${w - pr}" y="${h - 6}" fill="#9CA3AF" font-size="10" text-anchor="end">共 ${n} 場 (${pts[n].date})</text>
  </svg>`;
}

function renderBacktestAlerts(st) {
  const box = document.getElementById("btAlerts");
  if (!box) return;
  const list = [];
  if (st.nBets === 0) {
    list.push({ lvl: "warning", t: "尚無符合條件的歷史回測場次", m: "請點擊上方「🔄 同步賽果賠率」抓取 ESPN 完賽比分與收盤賠率，或放寬 EV%／Edge 門檻。" });
  } else {
    if (st.maxDdPct >= 20) list.push({ lvl: "danger", t: `高風險警示：最大回撤 -${st.maxDdPct.toFixed(1)}%（-$${Math.round(st.maxDdAmt)}）`, m: `資金於 ${st.mddRange} 跌幅逾 20%，建議降低單注比例或調高進場門檻。` });
    else if (st.maxDdPct >= 10) list.push({ lvl: "warning", t: `回撤注意：最大回撤 -${st.maxDdPct.toFixed(1)}%`, m: `區間 ${st.mddRange} 達 10% 以上波動，建議維持單注本金 1%～2%。` });
    if (st.maxLoss >= 5 || st.curLoss >= 3) list.push({ lvl: "warning", t: `連敗波動警示：最長連敗 ${st.maxLoss} 場（目前 ${st.curLoss} 場）`, m: "連敗為機率常態，切忌加倍凹單。" });
    if (st.roi != null && st.roi < 0) list.push({ lvl: "danger", t: `負報酬警示：區間總 ROI ${st.roi.toFixed(2)}%`, m: `目前條件實際報酬為負${st.beWr ? `（兩平勝率需 ${st.beWr.toFixed(1)}%）` : ""}，建議拉高 Edge/EV 門檻。` });
    if (st.nBets >= 10 && st.avgEv != null && st.roi != null && (st.avgEv - st.roi) >= 8) list.push({ lvl: "warning", t: `模型校準落差提醒：理論 EV ${st.avgEv.toFixed(1)}% vs 實際 ROI ${st.roi.toFixed(1)}%`, m: "歷史回測未含臨場傷兵微調，實戰請務必搭配傷兵扣分。" });
    if (st.nBets < 20) list.push({ lvl: "warning", t: `樣本偏少提醒（僅 ${st.nBets} 場）`, m: "小於 20 場受單場運氣影響大，建議切換「ESPN 近14天」累積樣本。" });
    if (!list.some(x => x.lvl === "danger") && st.roi != null && st.roi > 0) list.unshift({ lvl: "ok", t: `策略穩健：ROI +${st.roi.toFixed(2)}% ｜ 最大回撤 -${st.maxDdPct.toFixed(1)}%`, m: "歷史回測呈現正報酬且回撤可控，僅供研究參考，不代表未來績效。" });
  }
  const sty = {
    danger: "background:#3b1616;border:1px solid #ef4444;color:#fecaca;",
    warning: "background:#352912;border:1px solid #f59e0b;color:#fde68a;",
    ok: "background:#132c1d;border:1px solid #22c55e;color:#bbf7d0;",
  };
  box.innerHTML = list.map(a => `<div style="${sty[a.lvl]}border-radius:8px;padding:9px 11px;margin-bottom:6px;font-size:12px;line-height:1.5;"><b>${a.t}</b><br/><span style="color:var(--text-sec)">${a.m}</span></div>`).join("");
}

bootstrapAppWithLicense();
