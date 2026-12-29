"""全域常數、繁體中文隊名與狀態對照、預設權重、API 端點與高對比 UI 配色。"""

from __future__ import annotations

import re
import sys
from pathlib import Path

# ---------------------------------------------------------------------------
# 路徑設定（相容原始碼執行與 PyInstaller 打包成 .exe）
# ---------------------------------------------------------------------------
if getattr(sys, "frozen", False):
    APP_DIR = Path(sys.executable).resolve().parent
else:
    APP_DIR = Path(__file__).resolve().parent

DB_PATH = APP_DIR / "nba_data.db"
LOG_PATH = APP_DIR / "nba_analyzer.log"
TW_PARLAY_JSON_PATH = APP_DIR / "data" / "tw_sports_parlay.json"
TW_PARLAY_MAX_AGE_HOURS: float = 12.0

SPORT_ZH_NAMES: dict[str, str] = {
    "nba": "籃球",
    "basketball": "籃球",
    "soccer": "足球",
    "baseball": "棒球",
    "hockey": "冰球",
    "tennis": "網球",
    "badminton": "羽球",
    "volleyball": "排球",
    "football": "美式足球",
    "esports": "電競",
    "other": "其他運動",
}


def translate_sport_name(sport: str) -> str:
    key = (sport or "other").strip().lower()
    return SPORT_ZH_NAMES.get(key, sport or "其他運動")

APP_TITLE = "NBA & 足球四大聯賽 賽前數據情報與統計分析儀"
APP_VERSION = "2.6.0"

# ---------------------------------------------------------------------------
# 模型權重與預設參數（單位：分）
# ---------------------------------------------------------------------------
HOME_COURT_ADVANTAGE: float = 2.0        # 一般主場優勢 +2.0 分
DENVER_ALTITUDE_BONUS: float = 0.8       # 丹佛金塊高海拔主場額外 +0.8 分
HIGH_ALTITUDE_TEAM_ABBRS: frozenset[str] = frozenset({"DEN"})

B2B_PENALTY_AWAY: float = -2.5           # 客隊背靠背（B2B）疲勞扣分
B2B_PENALTY_HOME: float = -1.5           # 主隊背靠背（B2B）疲勞扣分
THREE_IN_FOUR_PENALTY: float = -1.0      # 4 天內第 3 戰密集賽程疲勞扣分
REST_ADVANTAGE_PER_DAY: float = 0.45     # 休兵天數差加成（上限 ±1.2 分）
REST_ADVANTAGE_CAP: float = 1.2
STREAK_WEIGHT_PER_GAME: float = 0.18     # 連勝／連敗動能加成（上限 ±1.0 分）
STREAK_CAP: float = 1.0
SPLIT_ADVANTAGE_WEIGHT: float = 4.0      # 主客場勝率分化修正權重（上限 ±1.8 分）
SPLIT_ADVANTAGE_CAP: float = 1.8

# 運彩分析門檻與模型參數
EDGE_ALERT_THRESHOLD: float = 2.0        # 盤口價值差 > 2.0 分標記為「值得關注」
TOTAL_EDGE_ALERT_THRESHOLD: float = 3.0  # 大小分盤口價值差 > 3.0 分標記為「值得關注」
KELLY_FRACTION: float = 0.25             # 1/4 凱利公式（保守注碼控制）
LOGISTIC_SCALE: float = 8.5              # 讓分差轉勝率之 Logistic 尺度參數（貼合 NBA 實際分差標準差）
MARKET_EDGE_SHRINKAGE: float = 0.55      # 市場效率收斂係數（避免模型重複計入盤口已反映之公開實力）
MIN_CONFIDENCE_FOR_POSITIVE: int = 60    # 正向 EV 需同時滿足之多因子綜合可信度最低門檻（0~100）
TOTAL_LOGISTIC_SCALE: float = 10.0       # 大小分差轉勝率之 Logistic 尺度參數
DEFAULT_DECIMAL_ODDS: float = 1.75       # 無莊家賠率時之預設小數賠率
LEAGUE_AVG_PPG: float = 113.5            # NBA 聯盟基準場均得分（推估總分用）

# ---------------------------------------------------------------------------
# 足球四大聯賽（英超／西甲／德甲／義甲）設定與泊松模型參數
# ---------------------------------------------------------------------------
SOCCER_LEAGUES: dict[str, dict[str, str | float]] = {
    "eng.1": {
        "name_zh": "英超",
        "full_zh": "英格蘭超級聯賽",
        "odds_sport": "soccer_epl",
        "avg_goals_per_team": 1.48,
        "home_mult": 1.11,
        "away_mult": 0.91,
    },
    "esp.1": {
        "name_zh": "西甲",
        "full_zh": "西班牙甲級聯賽",
        "odds_sport": "soccer_spain_la_liga",
        "avg_goals_per_team": 1.35,
        "home_mult": 1.13,
        "away_mult": 0.90,
    },
    "ger.1": {
        "name_zh": "德甲",
        "full_zh": "德國甲級聯賽",
        "odds_sport": "soccer_germany_bundesliga",
        "avg_goals_per_team": 1.58,
        "home_mult": 1.12,
        "away_mult": 0.91,
    },
    "ita.1": {
        "name_zh": "義甲",
        "full_zh": "義大利甲級聯賽",
        "odds_sport": "soccer_italy_serie_a",
        "avg_goals_per_team": 1.36,
        "home_mult": 1.11,
        "away_mult": 0.91,
    },
}
SOCCER_LEAGUE_ORDER: tuple[str, ...] = ("eng.1", "esp.1", "ger.1", "ita.1")
SOCCER_EDGE_ALERT_THRESHOLD: float = 0.25        # 足球亞洲讓球盤價值差 > 0.25 球標記為值得關注
SOCCER_TOTAL_EDGE_ALERT_THRESHOLD: float = 0.30  # 足球大小球價值差 > 0.30 球標記為值得關注
SOCCER_CONGESTION_PENALTY_HOME: float = -0.18    # 足球主隊一週雙賽/歐戰疲勞（進球預期扣減）
SOCCER_CONGESTION_PENALTY_AWAY: float = -0.22    # 足球客隊一週雙賽/歐戰疲勞
SOCCER_DIXON_COLES_RHO: float = -0.08            # Dixon-Coles 低比分相關性修正係數

ESPN_SOCCER_SCOREBOARD_TMPL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/scoreboard"
)
ESPN_SOCCER_STANDINGS_TMPL = (
    "https://site.api.espn.com/apis/v2/sports/soccer/{league}/standings"
)
ESPN_SOCCER_SUMMARY_TMPL = (
    "https://site.api.espn.com/apis/site/v2/sports/soccer/{league}/summary"
)
THE_ODDS_API_SPORT_TMPL = (
    "https://api.the-odds-api.com/v4/sports/{sport}/odds"
)

# ---------------------------------------------------------------------------
# 網路請求與 API 端點設定
# ---------------------------------------------------------------------------
ESPN_SCOREBOARD_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/scoreboard"
)
ESPN_INJURIES_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/injuries"
)
ESPN_STANDINGS_URL = (
    "https://site.api.espn.com/apis/v2/sports/basketball/nba/standings"
)
ESPN_SUMMARY_URL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/summary"
)
ESPN_TEAM_STATS_URL_TMPL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/statistics"
)
ESPN_TEAM_SCHEDULE_URL_TMPL = (
    "https://site.api.espn.com/apis/site/v2/sports/basketball/nba/teams/{team_id}/schedule"
)
THE_ODDS_API_URL = (
    "https://api.the-odds-api.com/v4/sports/basketball_nba/odds"
)
# 多莊家優先排序（支援 Bet365、Pinnacle、DraftKings、FanDuel、BetMGM、William Hill 等）
PREFERRED_BOOKMAKERS: tuple[str, ...] = (
    "bet365",
    "pinnacle",
    "draftkings",
    "fanduel",
    "betmgm",
    "williamhill_us",
    "caesars",
    "bovada",
)
BOOKMAKER_ZH_NAMES: dict[str, str] = {
    "bet365": "Bet365",
    "pinnacle": "Pinnacle (平博)",
    "draftkings": "DraftKings",
    "fanduel": "FanDuel",
    "betmgm": "BetMGM",
    "williamhill_us": "Caesars / 威廉希爾",
    "caesars": "Caesars",
    "bovada": "Bovada",
    "espn_bet": "ESPN BET",
    "draft kings": "DraftKings (ESPN)",
}

REQUEST_TIMEOUT: int = 10
REQUEST_HEADERS: dict[str, str] = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept": "application/json",
}

# 台灣時間 UTC+8 與自動刷新間隔（毫秒）
TAIWAN_UTC_OFFSET_HOURS: int = 8
AUTO_REFRESH_INTERVAL_MS: int = 60_000

# ---------------------------------------------------------------------------
# NBA 30 支球隊完整繁體中文對照表（縮寫 -> (繁中全名, 繁中簡稱, 標準3碼)）
# ---------------------------------------------------------------------------
NBA_TEAM_BY_ABBR: dict[str, tuple[str, str, str]] = {
    "ATL": ("亞特蘭大老鷹", "老鷹", "ATL"),
    "BOS": ("波士頓塞爾提克", "塞爾提克", "BOS"),
    "BKN": ("布魯克林籃網", "籃網", "BKN"),
    "BRK": ("布魯克林籃網", "籃網", "BKN"),
    "CHA": ("夏洛特黃蜂", "黃蜂", "CHA"),
    "CHO": ("夏洛特黃蜂", "黃蜂", "CHA"),
    "CHI": ("芝加哥公牛", "公牛", "CHI"),
    "CLE": ("克里夫蘭騎士", "騎士", "CLE"),
    "DAL": ("達拉斯獨行俠", "獨行俠", "DAL"),
    "DEN": ("丹佛金塊", "金塊", "DEN"),
    "DET": ("底特律活塞", "活塞", "DET"),
    "GS": ("金州勇士", "勇士", "GSW"),
    "GSW": ("金州勇士", "勇士", "GSW"),
    "HOU": ("休士頓火箭", "火箭", "HOU"),
    "IND": ("印第安納溜馬", "溜馬", "IND"),
    "LAC": ("洛杉磯快艇", "快艇", "LAC"),
    "LAL": ("洛杉磯湖人", "湖人", "LAL"),
    "MEM": ("曼菲斯灰熊", "灰熊", "MEM"),
    "MIA": ("邁阿密熱火", "熱火", "MIA"),
    "MIL": ("密爾瓦基公鹿", "公鹿", "MIL"),
    "MIN": ("明尼蘇達灰狼", "灰狼", "MIN"),
    "NO": ("紐奧良鵜鶘", "鵜鶘", "NOP"),
    "NOP": ("紐奧良鵜鶘", "鵜鶘", "NOP"),
    "NY": ("紐約尼克", "尼克", "NYK"),
    "NYK": ("紐約尼克", "尼克", "NYK"),
    "OKC": ("奧克拉荷馬雷霆", "雷霆", "OKC"),
    "ORL": ("奧蘭多魔術", "魔術", "ORL"),
    "PHI": ("費城 76 人", "76人", "PHI"),
    "PHX": ("鳳凰城太陽", "太陽", "PHX"),
    "PHO": ("鳳凰城太陽", "太陽", "PHX"),
    "POR": ("波特蘭拓荒者", "拓荒者", "POR"),
    "SA": ("聖安東尼奧馬刺", "馬刺", "SAS"),
    "SAS": ("聖安東尼奧馬刺", "馬刺", "SAS"),
    "SAC": ("沙加緬度國王", "國王", "SAC"),
    "TOR": ("多倫多暴龍", "暴龍", "TOR"),
    "UTA": ("猶他爵士", "爵士", "UTA"),
    "UTAH": ("猶他爵士", "爵士", "UTA"),
    "WAS": ("華盛頓巫師", "巫師", "WAS"),
    "WSH": ("華盛頓巫師", "巫師", "WAS"),
}

NBA_TEAM_BY_EN_NAME: dict[str, tuple[str, str, str]] = {
    "atlanta hawks": ("亞特蘭大老鷹", "老鷹", "ATL"),
    "boston celtics": ("波士頓塞爾提克", "塞爾提克", "BOS"),
    "brooklyn nets": ("布魯克林籃網", "籃網", "BKN"),
    "charlotte hornets": ("夏洛特黃蜂", "黃蜂", "CHA"),
    "chicago bulls": ("芝加哥公牛", "公牛", "CHI"),
    "cleveland cavaliers": ("克里夫蘭騎士", "騎士", "CLE"),
    "dallas mavericks": ("達拉斯獨行俠", "獨行俠", "DAL"),
    "denver nuggets": ("丹佛金塊", "金塊", "DEN"),
    "detroit pistons": ("底特律活塞", "活塞", "DET"),
    "golden state warriors": ("金州勇士", "勇士", "GSW"),
    "houston rockets": ("休士頓火箭", "火箭", "HOU"),
    "indiana pacers": ("印第安納溜馬", "溜馬", "IND"),
    "la clippers": ("洛杉磯快艇", "快艇", "LAC"),
    "los angeles clippers": ("洛杉磯快艇", "快艇", "LAC"),
    "los angeles lakers": ("洛杉磯湖人", "湖人", "LAL"),
    "memphis grizzlies": ("曼菲斯灰熊", "灰熊", "MEM"),
    "miami heat": ("邁阿密熱火", "熱火", "MIA"),
    "milwaukee bucks": ("密爾瓦基公鹿", "公鹿", "MIL"),
    "minnesota timberwolves": ("明尼蘇達灰狼", "灰狼", "MIN"),
    "new orleans pelicans": ("紐奧良鵜鶘", "鵜鶘", "NOP"),
    "new york knicks": ("紐約尼克", "尼克", "NYK"),
    "oklahoma city thunder": ("奧克拉荷馬雷霆", "雷霆", "OKC"),
    "orlando magic": ("奧蘭多魔術", "魔術", "ORL"),
    "philadelphia 76ers": ("費城 76 人", "76人", "PHI"),
    "phoenix suns": ("鳳凰城太陽", "太陽", "PHX"),
    "portland trail blazers": ("波特蘭拓荒者", "拓荒者", "POR"),
    "sacramento kings": ("沙加緬度國王", "國王", "SAC"),
    "san antonio spurs": ("聖安東尼奧馬刺", "馬刺", "SAS"),
    "toronto raptors": ("多倫多暴龍", "暴龍", "TOR"),
    "utah jazz": ("猶他爵士", "爵士", "UTA"),
    "washington wizards": ("華盛頓巫師", "巫師", "WAS"),
}

INJURY_STATUS_ZH: dict[str, str] = {
    "out": "缺陣",
    "day-to-day": "每日觀察",
    "questionable": "出戰成疑",
    "doubtful": "不太可能出賽",
    "probable": "大概率出賽",
    "injured reserve": "傷兵名單",
    "suspension": "禁賽",
    "suspended": "禁賽",
}


def translate_team_name(
    *,
    abbr: str = "",
    en_name: str = "",
    short: bool = False,
) -> tuple[str, str]:
    """將球隊縮寫或英文隊名轉為繁體中文，並回傳 (繁中隊名, 標準縮寫)。"""
    abbr_clean = abbr.strip().upper()
    en_clean = en_name.strip().lower()

    info = NBA_TEAM_BY_ABBR.get(abbr_clean) or NBA_TEAM_BY_EN_NAME.get(en_clean)
    if info:
        full_zh, short_zh, std_abbr = info
        return (short_zh if short else full_zh), std_abbr

    # 最後嘗試用英文隊名末尾暱稱比對
    for key, val in NBA_TEAM_BY_EN_NAME.items():
        nickname = key.split()[-1]
        if nickname and nickname in en_clean:
            full_zh, short_zh, std_abbr = val
            return (short_zh if short else full_zh), std_abbr

    return (en_name.strip() or abbr_clean or "未知球隊"), (abbr_clean or "TBD")


def translate_game_status(status_text: str, state: str = "") -> str:
    """將 ESPN 英文比賽狀態（Final / Q3 4:20 / Halftime 等）轉為繁體中文。"""
    raw = (status_text or "").strip()
    low = raw.lower()
    if not raw:
        if state == "post":
            return "已結束"
        if state == "in":
            return "比賽進行中"
        return "尚未開賽"

    if low == "final":
        return "已結束"
    ot_match = re.match(r"^final/(\d*)ot$", low)
    if ot_match:
        ot_num = ot_match.group(1)
        return f"已結束 ({ot_num}OT)" if ot_num else "延長賽結束"
    if "halftime" in low:
        return "中場休息"
    if "postponed" in low:
        return "延期"
    if "canceled" in low or "cancelled" in low:
        return "取消"
    if "delayed" in low:
        return "延遲開賽"
    if "scheduled" in low or state == "pre":
        return "尚未開賽"

    # 處理 "End of 1st" / "End of 2nd"
    end_m = re.search(r"end of (\d+)(?:st|nd|rd|th)", low)
    if end_m:
        return f"第 {end_m.group(1)} 節結束"
    if "end of ot" in low:
        return "延長賽結束"

    # 處理 "4:32 - 3rd" / "3rd Qtr 4:32" / "OT 1:20"
    q_m = re.search(r"(\d+:\d+(?:\.\d+)?)\s*-\s*(\d+)(?:st|nd|rd|th)", low)
    if q_m:
        return f"第 {q_m.group(2)} 節 {q_m.group(1)}"
    ot_live = re.search(r"(\d+:\d+(?:\.\d+)?)\s*-\s*(\d*)ot", low)
    if ot_live:
        num = ot_live.group(2)
        return f"延長賽{num} {ot_live.group(1)}"

    return raw


def translate_injury_status(status_text: str) -> str:
    """將傷病狀態轉為繁體中文。"""
    key = (status_text or "").strip().lower()
    return INJURY_STATUS_ZH.get(key, status_text or "未知")


def translate_odds_details(details: str) -> str:
    """將 'POR -1.5' 或 'EVEN' 等盤口描述中的英文球隊縮寫轉成繁體中文簡稱。"""
    text = (details or "").strip()
    if not text:
        return ""
    if text.upper() == "EVEN":
        return "平手盤 (PK)"
    parts = text.split()
    if parts and parts[0].upper() in NBA_TEAM_BY_ABBR:
        short_zh, _ = translate_team_name(abbr=parts[0], short=True)
        return " ".join([short_zh, *parts[1:]])
    return text


def translate_bookmaker_name(key_or_name: str) -> str:
    """將博彩公司名稱統一為清楚顯示標籤。"""
    clean = (key_or_name or "").strip()
    if not clean:
        return "國際盤口"
    return BOOKMAKER_ZH_NAMES.get(clean.lower(), clean)


# ---------------------------------------------------------------------------
# 足球四大聯賽（英超／西甲／德甲／義甲）繁體中文隊名對照表
# ---------------------------------------------------------------------------
SOCCER_TEAM_BY_EN_NAME: dict[str, tuple[str, str]] = {
    # 英超 Premier League
    "arsenal": ("兵工廠", "兵工廠"),
    "manchester city": ("曼徹斯特城", "曼城"),
    "liverpool": ("利物浦", "利物浦"),
    "chelsea": ("切爾西", "切爾西"),
    "manchester united": ("曼徹斯特聯", "曼聯"),
    "tottenham hotspur": ("托特納姆熱刺", "熱刺"),
    "newcastle united": ("紐卡索聯", "紐卡索"),
    "aston villa": ("阿斯頓維拉", "維拉"),
    "brighton & hove albion": ("布萊頓", "布萊頓"),
    "west ham united": ("西漢姆聯", "西漢姆"),
    "crystal palace": ("水晶宮", "水晶宮"),
    "brentford": ("布倫特福德", "布倫特福德"),
    "fulham": ("富勒姆", "富勒姆"),
    "everton": ("艾佛頓", "艾佛頓"),
    "nottingham forest": ("諾丁漢森林", "森林"),
    "afc bournemouth": ("伯恩茅斯", "伯恩茅斯"),
    "bournemouth": ("伯恩茅斯", "伯恩茅斯"),
    "wolverhampton wanderers": ("狼隊", "狼隊"),
    "leicester city": ("萊斯特城", "萊斯特城"),
    "ipswich town": ("伊普斯維奇", "伊普斯維奇"),
    "southampton": ("南安普頓", "南安普頓"),
    "leeds united": ("里茲聯", "里茲聯"),
    "burnley": ("伯恩利", "伯恩利"),
    "sunderland": ("桑德蘭", "桑德蘭"),
    "hull city": ("赫爾城", "赫爾城"),
    "coventry city": ("科芬特里", "科芬特里"),
    "sheffield united": ("雪菲爾聯", "雪菲爾聯"),
    "luton town": ("盧頓", "盧頓"),
    # 西甲 La Liga
    "real madrid": ("皇家馬德里", "皇馬"),
    "barcelona": ("巴塞隆納", "巴薩"),
    "atlético madrid": ("馬德里競技", "馬競"),
    "atletico madrid": ("馬德里競技", "馬競"),
    "athletic club": ("畢爾包競技", "畢爾包"),
    "athletic bilbao": ("畢爾包競技", "畢爾包"),
    "real sociedad": ("皇家社會", "皇社"),
    "real betis": ("皇家貝提斯", "貝提斯"),
    "villarreal": ("比利亞雷亞爾", "黃潛"),
    "sevilla": ("塞維利亞", "塞維利亞"),
    "valencia": ("瓦倫西亞", "瓦倫西亞"),
    "girona": ("吉羅納", "吉羅納"),
    "celta vigo": ("塞爾塔維戈", "塞爾塔"),
    "osasuna": ("奧薩蘇納", "奧薩蘇納"),
    "rayo vallecano": ("巴列卡諾", "巴列卡諾"),
    "mallorca": ("馬略卡", "馬略卡"),
    "getafe": ("赫塔菲", "赫塔菲"),
    "alavés": ("阿拉維斯", "阿拉維斯"),
    "deportivo alavés": ("阿拉維斯", "阿拉維斯"),
    "alaves": ("阿拉維斯", "阿拉維斯"),
    "espanyol": ("西班牙人", "西班牙人"),
    "las palmas": ("拉斯帕爾馬斯", "拉斯帕爾"),
    "leganés": ("萊加內斯", "萊加內斯"),
    "real valladolid": ("巴拉多利德", "巴拉多利德"),
    "levante": ("萊萬特", "萊萬特"),
    "elche": ("艾爾切", "艾爾切"),
    "racing santander": ("桑坦德競技", "桑坦德"),
    "deportivo": ("拉科魯尼亞", "拉科"),
    "deportivo la coruña": ("拉科魯尼亞", "拉科"),
    "málaga": ("馬拉加", "馬拉加"),
    "malaga": ("馬拉加", "馬拉加"),
    # 德甲 Bundesliga
    "bayern munich": ("拜仁慕尼黑", "拜仁"),
    "fc bayern münchen": ("拜仁慕尼黑", "拜仁"),
    "bayer leverkusen": ("勒沃庫森", "藥廠"),
    "borussia dortmund": ("多特蒙德", "多特"),
    "rb leipzig": ("RB萊比錫", "萊比錫"),
    "eintracht frankfurt": ("法蘭克福", "法蘭克福"),
    "vfb stuttgart": ("斯圖加特", "斯圖加特"),
    "sc freiburg": ("弗萊堡", "弗萊堡"),
    "tsg hoffenheim": ("霍芬海姆", "霍芬海姆"),
    "werder bremen": ("文達不萊梅", "不萊梅"),
    "borussia mönchengladbach": ("門興格拉德巴赫", "門興"),
    "borussia monchengladbach": ("門興格拉德巴赫", "門興"),
    "vfl wolfsburg": ("沃爾夫斯堡", "狼堡"),
    "1. fc union berlin": ("柏林聯", "柏林聯"),
    "union berlin": ("柏林聯", "柏林聯"),
    "fc augsburg": ("奧格斯堡", "奧格斯堡"),
    "mainz": ("美因茨", "美因茨"),
    "1. fsv mainz 05": ("美因茨", "美因茨"),
    "fc cologne": ("科隆", "科隆"),
    "1. fc köln": ("科隆", "科隆"),
    "hamburg sv": ("漢堡", "漢堡"),
    "hamburger sv": ("漢堡", "漢堡"),
    "schalke 04": ("沙爾克04", "沙爾克"),
    "fc schalke 04": ("沙爾克04", "沙爾克"),
    "sc paderborn 07": ("帕德博恩", "帕德博恩"),
    "sv elversberg": ("艾爾弗斯貝格", "艾爾弗斯"),
    "1. fc heidenheim 1846": ("海登海姆", "海登海姆"),
    "heidenheim": ("海登海姆", "海登海姆"),
    "vfl bochum": ("波鴻", "波鴻"),
    "fc st. pauli": ("聖保利", "聖保利"),
    "holstein kiel": ("荷爾斯泰因基爾", "基爾"),
    # 義甲 Serie A
    "internazionale": ("國際米蘭", "國米"),
    "inter milan": ("國際米蘭", "國米"),
    "ac milan": ("AC米蘭", "AC米蘭"),
    "juventus": ("尤文圖斯", "尤文"),
    "napoli": ("拿坡里", "拿坡里"),
    "atalanta": ("亞特蘭大", "亞特蘭大"),
    "as roma": ("羅馬", "羅馬"),
    "lazio": ("拉齊奧", "拉齊奧"),
    "fiorentina": ("佛倫提那", "佛倫提那"),
    "bologna": ("波隆那", "波隆那"),
    "torino": ("杜林", "杜林"),
    "udinese": ("烏迪內斯", "烏迪內斯"),
    "genoa": ("熱那亞", "熱那亞"),
    "cagliari": ("卡利亞里", "卡利亞里"),
    "lecce": ("萊切", "萊切"),
    "monza": ("蒙扎", "蒙扎"),
    "parma": ("帕爾馬", "帕爾馬"),
    "como": ("科莫", "科莫"),
    "venezia": ("威尼斯", "威尼斯"),
    "sassuolo": ("薩索羅", "薩索羅"),
    "frosinone": ("弗羅西諾內", "弗羅西諾內"),
    "empoli": ("恩波利", "恩波利"),
    "hellas verona": ("維羅納", "維羅納"),
    "verona": ("維羅納", "維羅納"),
    "salernitana": ("薩勒尼塔納", "薩勒尼塔納"),
}


def translate_soccer_team_name(
    *,
    abbr: str = "",
    en_name: str = "",
    short: bool = False,
) -> tuple[str, str]:
    """將足球隊英文名稱轉為繁體中文，回傳 (繁中隊名, 縮寫)。"""
    abbr_clean = (abbr or "").strip().upper()
    en_clean = (en_name or "").strip().lower()
    hit = SOCCER_TEAM_BY_EN_NAME.get(en_clean)
    if hit:
        return (hit[1] if short else hit[0]), (abbr_clean or en_clean[:3].upper())
    # 嘗試子字串模糊比對（如 'FC Barcelona' / 'Manchester City FC'）
    for key, val in SOCCER_TEAM_BY_EN_NAME.items():
        if len(key) >= 5 and (key in en_clean or en_clean in key):
            return (val[1] if short else val[0]), (abbr_clean or en_clean[:3].upper())
    fallback = (en_name or abbr_clean or "未知球隊").strip()
    return fallback, (abbr_clean or fallback[:3].upper())


def translate_soccer_status(status_text: str, state: str = "") -> str:
    """將 ESPN 足球比賽狀態（FT / HT / 45'+2' / 67' / Postponed 等）轉為繁體中文。"""
    raw = (status_text or "").strip()
    low = raw.lower()
    if not raw:
        if state == "post":
            return "完場"
        if state == "in":
            return "比賽進行中"
        return "尚未開賽"
    if low in ("ft", "full time", "final") or "full time" in low:
        return "完場"
    if low in ("aet", "ft-pens", "after extra time"):
        return "延長/PK完場"
    if low in ("ht", "halftime") or "halftime" in low:
        return "中場休息"
    if "postponed" in low:
        return "延期"
    if "canceled" in low or "cancelled" in low:
        return "取消"
    if "abandoned" in low:
        return "腰斬"
    if "scheduled" in low or state == "pre":
        return "尚未開賽"
    # 進行中時間如 "67'" 或 "45'+2'"
    if "'" in raw:
        return f"進行中 {raw}"
    return raw


# ---------------------------------------------------------------------------
# 高對比深色主題配色（黃 / 白 / 黑）
# ---------------------------------------------------------------------------
COLORS: dict[str, str] = {
    "bg_main": "#121212",           # 深黑主背景
    "bg_panel": "#1A1A1A",          # 左側欄 / 區塊底色
    "bg_card": "#222222",           # 資訊卡片底色
    "bg_input": "#2B2B2B",          # 輸入框底色
    "border": "#3A3A3A",            # 細邊框線
    "accent_yellow": "#FACC15",     # 高對比亮黃（重點、主按鈕）
    "accent_yellow_hover": "#EAB308",
    "text_primary": "#FFFFFF",      # 純白主文字
    "text_secondary": "#D4D4D8",    # 次要說明文字
    "text_muted": "#9CA3AF",        # 輔助 / 狀態列文字
    "text_on_yellow": "#121212",    # 亮黃底上的深黑字
    "positive_green": "#22C55E",    # 正期望值 / 推薦關注
    "negative_red": "#EF4444",      # 負期望值 / 警示（B2B、傷兵）
    "warning_amber": "#F59E0B",     # 中性提醒
    "live_red": "#DC2626",          # 比賽進行中 LIVE 標記
    "button_secondary": "#2E2E2E",
    "button_secondary_hover": "#3D3D3D",
}
