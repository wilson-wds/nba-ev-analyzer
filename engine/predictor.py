"""NBA 運彩 18 因素全因子預測與期望值（EV）核心計算引擎。

純 Python 實作（僅使用標準庫 math、re、dataclasses），零外部數值套件依賴，
確保 PyInstaller 打包體積精簡且 100% 穩定。

完整納入 18 項賽前核心影響因素：
1. 傷兵（手動／自動傷兵扣分與名單風險）
2. 休息天數（主客隊休兵天數差）
3. 主客場（主場基準優勢 + 主客場戰績分化）
4. 裁判（執法裁判組主客哨與大小分吹判尺度）
5. 盤口移動（開盤 → 即時／收盤讓分異動方向）
6. 陣容輪替（輪替缺陣深度與板凳厚度修正）
7. 節奏（兩隊攻防節奏錯位與總分預估）
8. 命中率（投籃命中率 FG% 差距）
9. 三分（三分命中率 3P% 差距）
10. 失誤（場均失誤控制差距）
11. 籃板（場均籃板掌握差距）
12. 罰球（罰球命中率 FT% 差距）
13. 對戰（本季歷史交手淨勝場優勢）
14. 攻防效率（場均淨勝分 DIFF／得失分差估算）
15. 近 10 場狀態（近 10 場勝率與連勝連敗動能）
16. 背靠背（B2B 疲勞與 4 天 3 戰密集賽程）
17. 旅行距離（Haversine 跨城飛行公里數與跨時區疲勞）
18. 海拔（丹佛 +0.8／猶他 +0.4 高海拔主場優勢）
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from typing import Any

import config


@dataclass(frozen=True)
class TeamStrengthBreakdown:
    """單隊基礎實力估算明細。"""

    rating: float
    method: str  # "point_diff" | "record_estimate" | "default"
    overall_win_pct: float | None
    split_win_pct: float | None
    last10_win_pct: float | None


@dataclass(frozen=True)
class PredictionInput:
    """分析引擎完整輸入參數。"""

    home_abbr: str
    away_abbr: str
    home_label: str = ""                  # 繁體中文主隊簡稱（如 金塊）
    away_label: str = ""                  # 繁體中文客隊簡稱（如 湖人）
    home_record: str = ""
    away_record: str = ""
    home_home_record: str = ""
    away_away_record: str = ""
    home_last10: str = ""
    away_last10: str = ""
    home_point_diff: float | None = None
    away_point_diff: float | None = None
    home_ppg: float | None = None
    away_ppg: float | None = None
    home_opp_ppg: float | None = None
    away_opp_ppg: float | None = None
    home_streak: str = ""
    away_streak: str = ""
    home_b2b: bool = False
    away_b2b: bool = False
    home_3in4: bool = False
    away_3in4: bool = False
    home_rest_days: int | None = None
    away_rest_days: int | None = None
    is_high_altitude: bool | None = None
    home_injury_penalty: float = 0.0
    away_injury_penalty: float = 0.0
    market_spread: float = 0.0            # 主隊視角讓分盤（主讓負 / 主受讓正）
    open_spread: float | None = None      # 開盤讓分（用於判讀盤口異動方向）
    market_total: float | None = None     # 盤口大小分（選填）
    home_injury_count: int = 0            # 主隊公開傷兵人數（風險評估用）
    away_injury_count: int = 0            # 客隊公開傷兵人數（風險評估用）
    # --- 18 因素擴充欄位（全為選填預設，保持 100% 向後相容） ---
    officials: tuple[str, ...] = ()       # 本場執法裁判姓名清單
    referee_home_bias: float | None = None   # 手動覆蓋裁判主隊傾向分（選填）
    referee_total_bias: float | None = None  # 手動覆蓋裁判總分傾向分（選填）
    home_rotation_out: int = 0            # 主隊輪替主力缺陣人數
    away_rotation_out: int = 0            # 客隊輪替主力缺陣人數
    home_pace: float | None = None        # 主隊攻防節奏指標（未填時由 PPG+OPP PPG 推算）
    away_pace: float | None = None        # 客隊攻防節奏指標
    home_fg_pct: float | None = None      # 主隊投籃命中率（%）
    away_fg_pct: float | None = None      # 客隊投籃命中率（%）
    home_3p_pct: float | None = None      # 主隊三分命中率（%）
    away_3p_pct: float | None = None      # 客隊三分命中率（%）
    home_ft_pct: float | None = None      # 主隊罰球命中率（%）
    away_ft_pct: float | None = None      # 客隊罰球命中率（%）
    home_reb: float | None = None         # 主隊場均籃板
    away_reb: float | None = None         # 客隊場均籃板
    home_tov: float | None = None         # 主隊場均失誤
    away_tov: float | None = None         # 客隊場均失誤
    season_series: str = ""               # 本季對戰紀錄字串（如 "DEN leads series 2-1"）
    away_prev_venue_abbr: str = ""        # 客隊上一場比賽場館縮寫（用於精算旅行距離）
    decimal_odds: float = config.DEFAULT_DECIMAL_ODDS
    home_spread_odds: float | None = None
    away_spread_odds: float | None = None
    over_odds: float | None = None
    under_odds: float | None = None
    bet_side: str = "auto"                # "auto" | "home" | "away"
    odds_source: str = ""                 # 莊家名稱標註


@dataclass(frozen=True)
class PredictionResult:
    """分析引擎輸出結果與完整因子拆解。"""

    # 基礎實力與修正項
    home_strength: float
    away_strength: float
    strength_method: str
    split_adj: float                # 主客場分化修正（對主隊分差）
    momentum_adj: float             # 連勝連敗動能修正（對主隊分差）
    home_court_adj: float
    altitude_adj: float
    home_b2b_adj: float
    away_b2b_adj: float
    fatigue_3in4_adj: float         # 4 天 3 戰淨修正（對主隊分差）
    rest_adj: float                 # 休兵天數差淨修正（對主隊分差）
    home_injury_adj: float
    away_injury_adj: float

    # 讓分盤核心輸出
    predicted_margin: float         # 預測分差（主隊 - 客隊）
    predicted_spread: float         # 模型公平讓分盤（主隊視角 = -predicted_margin）
    home_edge: float                # 主隊盤口價值差（predicted_margin + market_spread）
    evaluated_side: str             # 本次評估方向："home" 或 "away"
    evaluated_side_label: str       # 繁中易讀標籤（如 "主隊過盤 (金塊 -5.5)"）
    edge: float                     # 所評估方向的盤口價值差
    is_notable_edge: bool           # edge > 2.0 分
    win_probability: float          # 所評估方向過盤勝率（0.0 ~ 1.0）
    home_ml_win_probability: float  # 主隊不讓分勝率估算（0.0 ~ 1.0）
    ev_decimal: float
    ev_percent: float
    kelly_fraction_pct: float
    recommendation: str
    signal_level: str               # "positive" | "warning" | "negative"
    market_spread: float
    market_total: float | None
    decimal_odds: float
    odds_source: str

    # 大小分輔助預測輸出
    predicted_total: float | None = None
    total_edge: float | None = None
    total_side_label: str = ""
    total_win_probability: float | None = None
    total_ev_percent: float | None = None
    total_kelly_pct: float | None = None

    # 運動類型與足球泊松模型專屬輸出（預設相容 NBA）
    sport: str = "nba"
    league_name: str = "NBA"
    expected_home_goals: float | None = None
    expected_away_goals: float | None = None
    draw_probability: float | None = None
    away_ml_win_probability: float | None = None
    btts_probability: float | None = None
    push_probability: float = 0.0
    soccer_1x2_note: str = ""

    # 多因子綜合可信度評分（正期望值不只看賠率，同步檢核體能／近況／傷兵／盤口走勢）
    confidence_score: int = 70
    confidence_summary: str = ""

    # 18 因素擴充細項輸出（全具預設值，確保足球與通用模型 100% 相容）
    referee_adj: float = 0.0
    referee_total_adj: float = 0.0
    line_move_adj: float = 0.0
    rotation_adj: float = 0.0
    pace_adj: float = 0.0
    shooting_fg_adj: float = 0.0
    shooting_3p_adj: float = 0.0
    turnover_adj: float = 0.0
    rebound_adj: float = 0.0
    ft_adj: float = 0.0
    h2h_adj: float = 0.0
    travel_adj: float = 0.0
    travel_km: float = 0.0
    travel_tz_diff: int = 0
    factor_breakdown: tuple[tuple[str, float, str], ...] = ()


@dataclass(frozen=True)
class BookmakerEvaluation:
    """單一博彩公司盤口的期望值評比結果。"""

    bookmaker: str
    home_spread: float | None
    home_spread_odds: float | None
    away_spread_odds: float | None
    over_under: float | None
    over_odds: float | None
    under_odds: float | None
    best_side_label: str
    best_odds: float | None
    edge: float | None
    win_probability: float | None
    ev_percent: float | None
    kelly_fraction_pct: float | None
    raw_book: dict[str, Any]


# ---------------------------------------------------------------------------
# 基礎輔助函式
# ---------------------------------------------------------------------------
def parse_win_loss_record(record_str: str) -> tuple[int, int] | None:
    if not record_str:
        return None
    cleaned = record_str.strip()
    if "-" not in cleaned:
        return None
    parts = cleaned.split("-")
    if len(parts) < 2:
        return None
    try:
        wins = int(parts[0].strip())
        losses = int(parts[1].strip())
        if wins < 0 or losses < 0 or (wins + losses) == 0:
            return None
        return wins, losses
    except ValueError:
        return None


def record_to_win_pct(record_str: str) -> float | None:
    parsed = parse_win_loss_record(record_str)
    if parsed is None:
        return None
    wins, losses = parsed
    return wins / (wins + losses)


def parse_streak_value(streak_str: str) -> int:
    """解析連勝／連敗字串（如 'W4' -> +4, 'L3' -> -3），無效回傳 0。"""
    if not streak_str:
        return 0
    m = re.match(r"^\s*([WLwl])\s*(\d+)\s*$", streak_str.strip())
    if not m:
        return 0
    direction = 1 if m.group(1).upper() == "W" else -1
    return direction * int(m.group(2))


def estimate_team_strength(
    *,
    overall_record: str = "",
    split_record: str = "",
    last10_record: str = "",
    point_diff: float | None = None,
) -> TeamStrengthBreakdown:
    """估算單隊淨效率／場均分差實力值。"""
    overall_pct = record_to_win_pct(overall_record)
    split_pct = record_to_win_pct(split_record)
    last10_pct = record_to_win_pct(last10_record)

    if point_diff is not None and math.isfinite(point_diff):
        rating = float(point_diff)
        if overall_pct is not None and last10_pct is not None:
            recent_form_delta = (last10_pct - overall_pct) * 5.0
            rating += max(-1.5, min(1.5, recent_form_delta))
        return TeamStrengthBreakdown(
            rating=round(rating, 3),
            method="point_diff",
            overall_win_pct=overall_pct,
            split_win_pct=split_pct,
            last10_win_pct=last10_pct,
        )

    weighted_terms: list[tuple[float, float]] = []
    if overall_pct is not None:
        weighted_terms.append((overall_pct, 0.55))
    if split_pct is not None:
        weighted_terms.append((split_pct, 0.25))
    if last10_pct is not None:
        weighted_terms.append((last10_pct, 0.20))

    if not weighted_terms:
        return TeamStrengthBreakdown(
            rating=0.0,
            method="default",
            overall_win_pct=None,
            split_win_pct=None,
            last10_win_pct=None,
        )

    total_weight = sum(w for _, w in weighted_terms)
    blended_pct = sum(p * w for p, w in weighted_terms) / total_weight
    estimated_rating = (blended_pct - 0.5) * 28.0
    return TeamStrengthBreakdown(
        rating=round(estimated_rating, 3),
        method="record_estimate",
        overall_win_pct=overall_pct,
        split_win_pct=split_pct,
        last10_win_pct=last10_pct,
    )


def estimate_injury_suggestion(injuries: list[dict[str, Any]]) -> tuple[float, float]:
    """依傷病狀態給予保守參考扣分建議 (主隊建議扣分, 客隊建議扣分)，僅供使用者參考。"""
    weights = {
        "out": 1.2,
        "缺陣": 1.2,
        "doubtful": 0.8,
        "不太可能出賽": 0.8,
        "questionable": 0.4,
        "出戰成疑": 0.4,
        "day-to-day": 0.3,
        "每日觀察": 0.3,
    }
    home_sum = 0.0
    away_sum = 0.0
    for item in injuries or []:
        side = str(item.get("side", "")).lower()
        status = str(item.get("status", "")).strip().lower()
        status_en = str(item.get("status_en", "")).strip().lower()
        w = weights.get(status, weights.get(status_en, 0.0))
        if side == "home":
            home_sum += w
        elif side == "away":
            away_sum += w
    return round(min(home_sum, 8.0), 1), round(min(away_sum, 8.0), 1)


def margin_to_win_probability(
    margin: float,
    scale: float = config.LOGISTIC_SCALE,
) -> float:
    if scale <= 0:
        raise ValueError("Logistic scale 必須大於 0")
    exponent = max(-50.0, min(50.0, -margin / scale))
    return 1.0 / (1.0 + math.exp(exponent))


def calculate_ev(win_probability: float, decimal_odds: float) -> float:
    if decimal_odds <= 1.0:
        raise ValueError("小數賠率必須大於 1.00（例如 1.90）")
    return (win_probability * decimal_odds) - 1.0


def calculate_fractional_kelly_pct(
    win_probability: float,
    decimal_odds: float,
    fraction: float = config.KELLY_FRACTION,
) -> float:
    if decimal_odds <= 1.0 or fraction <= 0:
        return 0.0
    ev = calculate_ev(win_probability, decimal_odds)
    if ev <= 0.0:
        return 0.0
    net_odds = decimal_odds - 1.0
    full_kelly = ev / net_odds
    fractional = max(0.0, full_kelly * fraction)
    return min(fractional * 100.0, 25.0)


def is_denver_home(home_abbr: str) -> bool:
    return home_abbr.strip().upper() in config.HIGH_ALTITUDE_TEAM_ABBRS


def _normalize_pct(val: float | None) -> float | None:
    """將 0~1 小數或 0~100 百分比統一轉為 0~100 百分比尺度。"""
    if val is None or not math.isfinite(val):
        return None
    if 0.0 < val <= 1.0:
        return val * 100.0
    return val


def parse_h2h_home_diff(season_series: str, home_abbr: str, away_abbr: str) -> int:
    """解析本季對戰紀錄字串，回傳主隊對客隊的淨勝場差（正=主隊佔優、負=客隊佔優）。"""
    text = (season_series or "").strip()
    if not text:
        return 0
    low = text.lower()
    if "tied" in low or "平手" in low:
        return 0

    m = re.search(r"(\d+)\s*-\s*(\d+)", text)
    if not m:
        return 0
    n1, n2 = int(m.group(1)), int(m.group(2))
    diff = abs(n1 - n2)
    if diff == 0:
        return 0

    # 支援 "home:2-1" / "away:2-1" 格式
    if low.startswith("home:"):
        return n1 - n2
    if low.startswith("away:"):
        return n2 - n1

    _, h_std = config.translate_team_name(abbr=home_abbr)
    _, a_std = config.translate_team_name(abbr=away_abbr)

    # 檢查領先方縮寫（例如 "DEN leads series 2-1" 或 "WSH leads 1-0"）
    lead_m = re.match(r"^\s*([A-Za-z]{2,4})\b", text)
    if lead_m:
        _, lead_std = config.translate_team_name(abbr=lead_m.group(1).upper())
        if lead_std == h_std:
            return diff
        if lead_std == a_std:
            return -diff

    # 檢查繁體中文隊名簡稱
    h_zh = config.translate_team_name(abbr=h_std, short=True)[0]
    a_zh = config.translate_team_name(abbr=a_std, short=True)[0]
    if h_zh and h_zh in text and ("領先" in text or "勝" in text):
        return diff
    if a_zh and a_zh in text and ("領先" in text or "勝" in text):
        return -diff
    return 0


def _clamp(val: float, limit: float) -> float:
    return max(-limit, min(limit, val))


# ---------------------------------------------------------------------------
# 主分析入口
# ---------------------------------------------------------------------------
def evaluate_matchup(inp: PredictionInput) -> PredictionResult:
    """整合 18 項賽前影響因素，計算預測分差、總分、Edge、勝率、EV% 與 1/4 凱利建議注碼。"""
    if not math.isfinite(inp.market_spread):
        raise ValueError("盤口讓分必須為有效數值")

    _, home_abbr = config.translate_team_name(abbr=inp.home_abbr.strip().upper() or "HOME")
    _, away_abbr = config.translate_team_name(abbr=inp.away_abbr.strip().upper() or "AWAY")
    home_disp = inp.home_label.strip() or config.translate_team_name(abbr=home_abbr, short=True)[0]
    away_disp = inp.away_label.strip() or config.translate_team_name(abbr=away_abbr, short=True)[0]

    # 1. 攻防效率（淨勝分 DIFF 或 PPG - OPP PPG）＋ 近 10 場狀態
    eff_home_pd = inp.home_point_diff
    if eff_home_pd is None and inp.home_ppg is not None and inp.home_opp_ppg is not None:
        eff_home_pd = inp.home_ppg - inp.home_opp_ppg
    eff_away_pd = inp.away_point_diff
    if eff_away_pd is None and inp.away_ppg is not None and inp.away_opp_ppg is not None:
        eff_away_pd = inp.away_ppg - inp.away_opp_ppg

    home_bd = estimate_team_strength(
        overall_record=inp.home_record,
        split_record=inp.home_home_record,
        last10_record=inp.home_last10,
        point_diff=eff_home_pd,
    )
    away_bd = estimate_team_strength(
        overall_record=inp.away_record,
        split_record=inp.away_away_record,
        last10_record=inp.away_last10,
        point_diff=eff_away_pd,
    )
    strength_method = (
        "場均淨勝分 + 18因素全因子模型"
        if (home_bd.method == "point_diff" and away_bd.method == "point_diff")
        else "戰績勝率估算 + 18因素全因子模型"
    )

    # 2. 主客場強弱分化修正
    split_adj = 0.0
    if (
        home_bd.method == "point_diff"
        and home_bd.overall_win_pct is not None
        and home_bd.split_win_pct is not None
    ):
        split_adj += (home_bd.split_win_pct - home_bd.overall_win_pct) * config.SPLIT_ADVANTAGE_WEIGHT
    if (
        away_bd.method == "point_diff"
        and away_bd.overall_win_pct is not None
        and away_bd.split_win_pct is not None
    ):
        split_adj -= (away_bd.split_win_pct - away_bd.overall_win_pct) * config.SPLIT_ADVANTAGE_WEIGHT
    split_adj = _clamp(split_adj, config.SPLIT_ADVANTAGE_CAP)

    # 3. 近 10 場狀態與連勝／連敗動能修正
    home_streak_val = parse_streak_value(inp.home_streak)
    away_streak_val = parse_streak_value(inp.away_streak)
    momentum_adj = _clamp((home_streak_val - away_streak_val) * config.STREAK_WEIGHT_PER_GAME, config.STREAK_CAP)

    # 4. 主場與高海拔優勢（丹佛 +0.8、猶他 +0.4）
    home_court_adj = config.HOME_COURT_ADVANTAGE
    if inp.is_high_altitude is True:
        altitude_adj = config.get_altitude_bonus(home_abbr, away_abbr) or config.DENVER_ALTITUDE_BONUS
    elif inp.is_high_altitude is False:
        altitude_adj = 0.0
    else:
        altitude_adj = config.get_altitude_bonus(home_abbr, away_abbr)

    # 5. 背靠背（B2B）、4 天 3 戰與休息天數差
    home_b2b_adj = config.B2B_PENALTY_HOME if inp.home_b2b else 0.0
    away_b2b_adj = config.B2B_PENALTY_AWAY if inp.away_b2b else 0.0

    home_3in4_adj = config.THREE_IN_FOUR_PENALTY if inp.home_3in4 else 0.0
    away_3in4_adj = config.THREE_IN_FOUR_PENALTY if inp.away_3in4 else 0.0
    fatigue_3in4_adj = home_3in4_adj - away_3in4_adj

    rest_adj = 0.0
    if inp.home_rest_days is not None and inp.away_rest_days is not None:
        h_rest_eff = max(1, min(3, int(inp.home_rest_days)))
        a_rest_eff = max(1, min(3, int(inp.away_rest_days)))
        rest_adj = _clamp((h_rest_eff - a_rest_eff) * config.REST_ADVANTAGE_PER_DAY, config.REST_ADVANTAGE_CAP)

    # 6. 傷兵扣分（防呆：正負皆視為扣分幅度）
    home_injury_adj = -abs(float(inp.home_injury_penalty))
    away_injury_adj = -abs(float(inp.away_injury_penalty))

    # 7. 陣容輪替深度修正（有明確輪替缺陣人數時直接計入；無手動傷兵扣分時則以傷兵數溫和代理）
    rotation_adj = 0.0
    if inp.home_rotation_out > 0 or inp.away_rotation_out > 0:
        rotation_adj = _clamp(
            (inp.home_rotation_out - inp.away_rotation_out) * config.ROTATION_PENALTY_PER_OUT,
            config.ROTATION_CAP,
        )
    elif (
        (inp.home_injury_count > 0 or inp.away_injury_count > 0)
        and inp.home_injury_penalty == 0.0
        and inp.away_injury_penalty == 0.0
    ):
        rotation_adj = _clamp(
            (inp.home_injury_count - inp.away_injury_count) * (config.ROTATION_PENALTY_PER_OUT * 0.5),
            config.ROTATION_CAP,
        )

    # 8. 裁判執法傾向（主隊哨分差傾向 + 大小分吹判尺度）
    ref_home_auto, ref_total_auto = config.evaluate_referee_crew(inp.officials)
    referee_adj = (
        _clamp(float(inp.referee_home_bias), config.REFEREE_HOME_CAP)
        if inp.referee_home_bias is not None and math.isfinite(inp.referee_home_bias)
        else ref_home_auto
    )
    referee_total_adj = (
        _clamp(float(inp.referee_total_bias), config.REFEREE_TOTAL_CAP)
        if inp.referee_total_bias is not None and math.isfinite(inp.referee_total_bias)
        else ref_total_auto
    )

    # 9. 盤口移動（開盤 → 即時/收盤：market_spread 變小代表市場資金推升主隊）
    line_move_adj = 0.0
    line_move_delta = 0.0
    if inp.open_spread is not None and math.isfinite(inp.open_spread):
        line_move_delta = inp.open_spread - inp.market_spread
        line_move_adj = _clamp(line_move_delta * config.LINE_MOVE_WEIGHT, config.LINE_MOVE_CAP)

    # 10. 節奏（Pace）錯位修正（主隊節奏主導權微調，同步影響總分）
    pace_adj = 0.0
    eff_home_pace = inp.home_pace
    eff_away_pace = inp.away_pace
    if eff_home_pace is None and inp.home_ppg is not None and inp.home_opp_ppg is not None:
        eff_home_pace = (inp.home_ppg + inp.home_opp_ppg) * 0.44
    if eff_away_pace is None and inp.away_ppg is not None and inp.away_opp_ppg is not None:
        eff_away_pace = (inp.away_ppg + inp.away_opp_ppg) * 0.44
    if eff_home_pace is not None and eff_away_pace is not None:
        pace_adj = _clamp((eff_home_pace - eff_away_pace) * 0.05, config.PACE_MARGIN_CAP)

    # 11. 投籃命中率（FG%）
    h_fg = _normalize_pct(inp.home_fg_pct)
    a_fg = _normalize_pct(inp.away_fg_pct)
    shooting_fg_adj = (
        _clamp((h_fg - a_fg) * config.FG_PCT_WEIGHT, config.FG_PCT_CAP)
        if (h_fg is not None and a_fg is not None)
        else 0.0
    )

    # 12. 三分命中率（3P%）
    h_3p = _normalize_pct(inp.home_3p_pct)
    a_3p = _normalize_pct(inp.away_3p_pct)
    shooting_3p_adj = (
        _clamp((h_3p - a_3p) * config.THREE_PT_WEIGHT, config.THREE_PT_CAP)
        if (h_3p is not None and a_3p is not None)
        else 0.0
    )

    # 13. 失誤控制（TOV：客隊失誤越多對主隊越有利）
    turnover_adj = (
        _clamp((inp.away_tov - inp.home_tov) * config.TOV_WEIGHT, config.TOV_CAP)
        if (inp.home_tov is not None and inp.away_tov is not None)
        else 0.0
    )

    # 14. 籃板掌握（REB）
    rebound_adj = (
        _clamp((inp.home_reb - inp.away_reb) * config.REB_WEIGHT, config.REB_CAP)
        if (inp.home_reb is not None and inp.away_reb is not None)
        else 0.0
    )

    # 15. 罰球命中率（FT%）
    h_ft = _normalize_pct(inp.home_ft_pct)
    a_ft = _normalize_pct(inp.away_ft_pct)
    ft_adj = (
        _clamp((h_ft - a_ft) * config.FT_PCT_WEIGHT, config.FT_PCT_CAP)
        if (h_ft is not None and a_ft is not None)
        else 0.0
    )

    # 16. 本季對戰紀錄（H2H）
    h2h_diff = parse_h2h_home_diff(inp.season_series, home_abbr, away_abbr)
    h2h_adj = _clamp(h2h_diff * config.H2H_WEIGHT_PER_WIN, config.H2H_CAP)

    # 17. 客隊旅行距離與跨時區疲勞（Haversine 球面距離；長途或跨 >=2 時區啟動，B2B 加重）
    origin_abbr = (inp.away_prev_venue_abbr or away_abbr).strip().upper()
    travel_km, travel_tz_diff = config.calculate_travel_info(origin_abbr, home_abbr)
    travel_adj = 0.0
    if travel_km >= config.TRAVEL_LONG_KM or travel_tz_diff >= 2:
        dist_pen = max(0.0, (travel_km - 1000.0) / 2500.0) * 0.65
        tz_pen = travel_tz_diff * 0.22
        raw_travel = dist_pen + tz_pen
        if inp.away_b2b:
            raw_travel *= 1.35
        travel_adj = min(config.TRAVEL_CAP, round(raw_travel, 3))

    # 18. 預測分差（主隊 - 客隊，完整匯總 18 項影響因素）
    home_effective = (
        home_bd.rating
        + home_court_adj
        + altitude_adj
        + home_b2b_adj
        + home_3in4_adj
        + home_injury_adj
    )
    away_effective = (
        away_bd.rating
        + away_b2b_adj
        + away_3in4_adj
        + away_injury_adj
    )
    predicted_margin = (
        (home_effective - away_effective)
        + split_adj
        + momentum_adj
        + rest_adj
        + referee_adj
        + line_move_adj
        + rotation_adj
        + pace_adj
        + shooting_fg_adj
        + shooting_3p_adj
        + turnover_adj
        + rebound_adj
        + ft_adj
        + h2h_adj
        + travel_adj
    )
    predicted_spread = -predicted_margin

    # 整理 18 因素完整清單（名稱、對主隊分差影響值、白話說明）
    l10_note = f"主{inp.home_last10 or '-'} vs 客{inp.away_last10 or '-'}"
    if inp.home_streak or inp.away_streak:
        l10_note += f" (氣勢 主{inp.home_streak or '-'}/客{inp.away_streak or '-'})"
    factor_breakdown: tuple[tuple[str, float, str], ...] = (
        ("傷兵", round(home_injury_adj - away_injury_adj, 2), f"主{home_injury_adj:+.1f} / 客{away_injury_adj:+.1f}"),
        ("休息天數", round(rest_adj, 2), f"主{inp.home_rest_days if inp.home_rest_days is not None else '-'}天 / 客{inp.away_rest_days if inp.away_rest_days is not None else '-'}天"),
        ("主客場", round(home_court_adj + split_adj, 2), f"基準+{home_court_adj:.1f} 分化{split_adj:+.2f}"),
        ("裁判", round(referee_adj, 2), (", ".join(inp.officials[:3]) if inp.officials else "未公布") + (f" (總分{referee_total_adj:+.1f})" if referee_total_adj else "")),
        ("盤口移動", round(line_move_adj, 2), f"開盤{inp.open_spread:+.1f}→{inp.market_spread:+.1f}" if inp.open_spread is not None else "無開盤資料"),
        ("陣容輪替", round(rotation_adj, 2), f"輪替缺陣 主{inp.home_rotation_out or inp.home_injury_count} / 客{inp.away_rotation_out or inp.away_injury_count}"),
        ("節奏", round(pace_adj, 2), f"主{eff_home_pace:.1f} / 客{eff_away_pace:.1f}" if (eff_home_pace and eff_away_pace) else "無節奏數據"),
        ("命中率(FG%)", round(shooting_fg_adj, 2), f"主{h_fg:.1f}% / 客{a_fg:.1f}%" if (h_fg is not None and a_fg is not None) else "未載入"),
        ("三分(3P%)", round(shooting_3p_adj, 2), f"主{h_3p:.1f}% / 客{a_3p:.1f}%" if (h_3p is not None and a_3p is not None) else "未載入"),
        ("失誤(TOV)", round(turnover_adj, 2), f"主{inp.home_tov:.1f} / 客{inp.away_tov:.1f}" if (inp.home_tov is not None and inp.away_tov is not None) else "未載入"),
        ("籃板(REB)", round(rebound_adj, 2), f"主{inp.home_reb:.1f} / 客{inp.away_reb:.1f}" if (inp.home_reb is not None and inp.away_reb is not None) else "未載入"),
        ("罰球(FT%)", round(ft_adj, 2), f"主{h_ft:.1f}% / 客{a_ft:.1f}%" if (h_ft is not None and a_ft is not None) else "未載入"),
        ("對戰(H2H)", round(h2h_adj, 2), inp.season_series or "本季無交手紀錄"),
        ("攻防效率", round(home_bd.rating - away_bd.rating, 2), f"主{home_bd.rating:+.1f} vs 客{away_bd.rating:+.1f}"),
        ("近10場狀態", round(momentum_adj, 2), l10_note),
        ("背靠背", round((home_b2b_adj - away_b2b_adj) + fatigue_3in4_adj, 2), f"主{'B2B' if inp.home_b2b else '無'} / 客{'B2B' if inp.away_b2b else '無'}"),
        ("旅行距離", round(travel_adj, 2), f"客隊飛行 {travel_km:,.0f}km / 跨{travel_tz_diff}時區" if travel_km > 0 else "同城／無長途"),
        ("海拔", round(altitude_adj, 2), f"{home_abbr}高海拔主場 +{altitude_adj:.1f}" if altitude_adj > 0 else "一般海拔"),
    )

    # 8. 盤口價值差（Edge）與自動套用對應方向莊家賠率
    home_edge = predicted_margin + inp.market_spread
    away_edge = -home_edge

    side_choice = inp.bet_side.strip().lower()
    if side_choice == "home":
        evaluated_side = "home"
        edge = home_edge
    elif side_choice == "away":
        evaluated_side = "away"
        edge = away_edge
    else:
        if home_edge >= 0.0:
            evaluated_side = "home"
            edge = home_edge
        else:
            evaluated_side = "away"
            edge = away_edge

    # 若未手動覆蓋，優先取評估方向專屬莊家小數賠率
    used_odds = inp.decimal_odds
    if evaluated_side == "home" and inp.home_spread_odds and inp.home_spread_odds > 1.0:
        used_odds = inp.home_spread_odds
    elif evaluated_side == "away" and inp.away_spread_odds and inp.away_spread_odds > 1.0:
        used_odds = inp.away_spread_odds

    if not math.isfinite(used_odds) or used_odds <= 1.0:
        raise ValueError("小數賠率必須為大於 1.00 的有效數值（例如 1.90）")

    if evaluated_side == "home":
        spread_text = _format_spread(inp.market_spread)
        evaluated_side_label = f"主隊過盤 ({home_disp} {spread_text})"
    else:
        spread_text = _format_spread(-inp.market_spread)
        evaluated_side_label = f"客隊過盤 ({away_disp} {spread_text})"

    # 9. 多因子綜合可信度檢核（正期望值不只看賠率：綜合體能／傷兵／近況／主客分化／盤口走勢／資料完整度）
    conf_score, conf_reasons = _evaluate_nba_multifactor_confidence(
        inp=inp,
        evaluated_side=evaluated_side,
        home_bd=home_bd,
        away_bd=away_bd,
        split_adj=split_adj,
        momentum_adj=momentum_adj,
        rest_adj=rest_adj,
    )

    # 市場效率收斂 + 多因子可信度折減後之校準勝率、EV% 與 1/4 凱利比例
    # 避免單靠高賠率或未校準分差產生失真正 EV
    calibrated_edge = edge * config.MARKET_EDGE_SHRINKAGE
    raw_win_prob = margin_to_win_probability(calibrated_edge)
    # 依多因子可信度調整勝率向 50% 收斂（可信度 100 -> 100% 保留優勢；可信度 40 -> 僅保留 55% 優勢）
    conf_multiplier = max(0.45, min(1.0, 0.35 + (conf_score / 100.0) * 0.65))
    win_prob = 0.5 + (raw_win_prob - 0.5) * conf_multiplier
    home_ml_prob = margin_to_win_probability(predicted_margin * 0.85)
    ev_decimal = calculate_ev(win_prob, used_odds)
    ev_percent = ev_decimal * 100.0
    kelly_pct = calculate_fractional_kelly_pct(win_prob, used_odds)
    if conf_score < config.MIN_CONFIDENCE_FOR_POSITIVE:
        kelly_pct = round(kelly_pct * 0.5, 2)

    is_notable = edge > config.EDGE_ALERT_THRESHOLD
    recommendation, signal_level = _build_recommendation(
        is_notable_edge=is_notable,
        ev_percent=ev_percent,
        confidence_score=conf_score,
    )
    confidence_summary = f"多因子可信度 {conf_score}/100（{'｜'.join(conf_reasons)}）"

    # 10. 預測總分與大小分 EV%（若有場均得失分，納入裁判吹判尺度與節奏修正）
    (
        predicted_total,
        total_edge,
        total_side_label,
        total_win_prob,
        total_ev_pct,
        total_kelly_pct,
    ) = _evaluate_total(
        inp=inp,
        home_injury_adj=home_injury_adj,
        away_injury_adj=away_injury_adj,
        referee_total_adj=referee_total_adj,
    )

    return PredictionResult(
        home_strength=round(home_bd.rating, 2),
        away_strength=round(away_bd.rating, 2),
        strength_method=strength_method,
        split_adj=round(split_adj, 2),
        momentum_adj=round(momentum_adj, 2),
        home_court_adj=round(home_court_adj, 2),
        altitude_adj=round(altitude_adj, 2),
        home_b2b_adj=round(home_b2b_adj, 2),
        away_b2b_adj=round(away_b2b_adj, 2),
        fatigue_3in4_adj=round(fatigue_3in4_adj, 2),
        rest_adj=round(rest_adj, 2),
        home_injury_adj=round(home_injury_adj, 2),
        away_injury_adj=round(away_injury_adj, 2),
        predicted_margin=round(predicted_margin, 2),
        predicted_spread=round(predicted_spread, 2),
        home_edge=round(home_edge, 2),
        evaluated_side=evaluated_side,
        evaluated_side_label=evaluated_side_label,
        edge=round(edge, 2),
        is_notable_edge=is_notable,
        win_probability=round(win_prob, 4),
        home_ml_win_probability=round(home_ml_prob, 4),
        ev_decimal=round(ev_decimal, 4),
        ev_percent=round(ev_percent, 2),
        kelly_fraction_pct=round(kelly_pct, 2),
        recommendation=recommendation,
        signal_level=signal_level,
        market_spread=round(inp.market_spread, 2),
        market_total=round(inp.market_total, 2) if inp.market_total is not None else None,
        decimal_odds=round(used_odds, 3),
        odds_source=inp.odds_source or "手動輸入",
        predicted_total=predicted_total,
        total_edge=total_edge,
        total_side_label=total_side_label,
        total_win_probability=total_win_prob,
        total_ev_percent=total_ev_pct,
        total_kelly_pct=total_kelly_pct,
        confidence_score=conf_score,
        confidence_summary=confidence_summary,
        referee_adj=round(referee_adj, 2),
        referee_total_adj=round(referee_total_adj, 2),
        line_move_adj=round(line_move_adj, 2),
        rotation_adj=round(rotation_adj, 2),
        pace_adj=round(pace_adj, 2),
        shooting_fg_adj=round(shooting_fg_adj, 2),
        shooting_3p_adj=round(shooting_3p_adj, 2),
        turnover_adj=round(turnover_adj, 2),
        rebound_adj=round(rebound_adj, 2),
        ft_adj=round(ft_adj, 2),
        h2h_adj=round(h2h_adj, 2),
        travel_adj=round(travel_adj, 2),
        travel_km=round(travel_km, 0),
        travel_tz_diff=int(travel_tz_diff),
        factor_breakdown=factor_breakdown,
    )


def evaluate_from_game_dict(
    game: dict[str, Any],
    *,
    home_b2b: bool | None = None,
    away_b2b: bool | None = None,
    home_injury_penalty: float = 0.0,
    away_injury_penalty: float = 0.0,
    market_spread: float,
    market_total: float | None = None,
    decimal_odds: float | None = None,
    home_spread_odds: float | None = None,
    away_spread_odds: float | None = None,
    over_odds: float | None = None,
    under_odds: float | None = None,
    bet_side: str = "auto",
    odds_source: str = "",
) -> PredictionResult:
    """直接從 nba_fetcher / soccer_fetcher / tw_json_loader / database 產生的 game dict 執行全因子分析。"""
    raw = game.get("raw") if isinstance(game.get("raw"), dict) else {}
    sport = str(game.get("sport") or raw.get("sport") or "nba").lower()
    canon = str(raw.get("canonical_sport") or sport).lower()
    if canon == "soccer" or sport == "soccer":
        return evaluate_soccer_from_game_dict(
            game,
            home_congestion=bool(game.get("home_b2b")) if home_b2b is None else home_b2b,
            away_congestion=bool(game.get("away_b2b")) if away_b2b is None else away_b2b,
            home_injury_penalty=home_injury_penalty,
            away_injury_penalty=away_injury_penalty,
            market_spread=market_spread,
            market_total=market_total,
            decimal_odds=decimal_odds,
            home_spread_odds=home_spread_odds,
            away_spread_odds=away_spread_odds,
            over_odds=over_odds,
            under_odds=under_odds,
            bet_side=bet_side,
            odds_source=odds_source,
        )
    if canon not in ("nba", "basketball") and sport not in ("nba", "basketball"):
        return evaluate_generic_sport_from_game_dict(
            game,
            home_b2b=bool(game.get("home_b2b")) if home_b2b is None else home_b2b,
            away_b2b=bool(game.get("away_b2b")) if away_b2b is None else away_b2b,
            home_injury_penalty=home_injury_penalty,
            away_injury_penalty=away_injury_penalty,
            market_spread=market_spread,
            market_total=market_total,
            decimal_odds=decimal_odds,
            home_spread_odds=home_spread_odds,
            away_spread_odds=away_spread_odds,
            over_odds=over_odds,
            under_odds=under_odds,
            bet_side=bet_side,
            odds_source=odds_source,
        )

    eff_home_odds = home_spread_odds if decimal_odds is None else None
    eff_away_odds = away_spread_odds if decimal_odds is None else None
    if decimal_odds is None:
        if eff_home_odds is None:
            eff_home_odds = _optional_float(raw.get("home_spread_odds"))
        if eff_away_odds is None:
            eff_away_odds = _optional_float(raw.get("away_spread_odds"))

    fallback_odds = decimal_odds if decimal_odds is not None else config.DEFAULT_DECIMAL_ODDS

    intel = raw.get("intel") if isinstance(raw.get("intel"), dict) else {}
    h_intel = intel.get("home") if isinstance(intel.get("home"), dict) else {}
    a_intel = intel.get("away") if isinstance(intel.get("away"), dict) else {}
    raw_officials = raw.get("officials") or ()
    officials_tuple = tuple(str(x) for x in raw_officials if str(x).strip()) if isinstance(raw_officials, (list, tuple)) else ()

    # 統計輪替缺陣人數（Out / 缺陣 / Doubtful / 不太可能出賽）
    def _count_rot_out(side_name: str) -> int:
        cnt = 0
        for x in (game.get("injuries") or []):
            if str(x.get("side", "")).lower() != side_name:
                continue
            st = str(x.get("status_en") or x.get("status") or "").lower()
            if any(k in st for k in ("out", "doubtful", "缺陣", "不太可能")):
                cnt += 1
        return cnt

    return evaluate_matchup(
        PredictionInput(
            home_abbr=str(game.get("home_abbr", "")),
            away_abbr=str(game.get("away_abbr", "")),
            home_label=str(raw.get("home_short") or ""),
            away_label=str(raw.get("away_short") or ""),
            home_record=str(game.get("home_record", "")),
            away_record=str(game.get("away_record", "")),
            home_home_record=str(game.get("home_home_record", "")),
            away_away_record=str(game.get("away_away_record", "")),
            home_last10=str(game.get("home_last10", "")),
            away_last10=str(game.get("away_last10", "")),
            home_point_diff=_optional_float(raw.get("home_point_diff")),
            away_point_diff=_optional_float(raw.get("away_point_diff")),
            home_ppg=_optional_float(raw.get("home_ppg")),
            away_ppg=_optional_float(raw.get("away_ppg")),
            home_opp_ppg=_optional_float(raw.get("home_opp_ppg")),
            away_opp_ppg=_optional_float(raw.get("away_opp_ppg")),
            home_streak=str(raw.get("home_streak") or ""),
            away_streak=str(raw.get("away_streak") or ""),
            home_b2b=bool(game.get("home_b2b")) if home_b2b is None else home_b2b,
            away_b2b=bool(game.get("away_b2b")) if away_b2b is None else away_b2b,
            home_3in4=bool(raw.get("home_3in4", False)),
            away_3in4=bool(raw.get("away_3in4", False)),
            home_rest_days=_optional_int(raw.get("home_rest_days")),
            away_rest_days=_optional_int(raw.get("away_rest_days")),
            home_injury_penalty=home_injury_penalty,
            away_injury_penalty=away_injury_penalty,
            market_spread=market_spread,
            open_spread=_optional_float(raw.get("open_spread")),
            market_total=market_total,
            home_injury_count=sum(1 for x in (game.get("injuries") or []) if str(x.get("side", "")).lower() == "home"),
            away_injury_count=sum(1 for x in (game.get("injuries") or []) if str(x.get("side", "")).lower() == "away"),
            officials=officials_tuple,
            referee_home_bias=_optional_float(raw.get("referee_home_bias")),
            referee_total_bias=_optional_float(raw.get("referee_total_bias")),
            home_rotation_out=_optional_int(raw.get("home_rotation_out")) or _count_rot_out("home"),
            away_rotation_out=_optional_int(raw.get("away_rotation_out")) or _count_rot_out("away"),
            home_pace=_optional_float(raw.get("home_pace")) or _optional_float(h_intel.get("pace_est")),
            away_pace=_optional_float(raw.get("away_pace")) or _optional_float(a_intel.get("pace_est")),
            home_fg_pct=_optional_float(raw.get("home_fg_pct")) or _optional_float(h_intel.get("fg_pct")),
            away_fg_pct=_optional_float(raw.get("away_fg_pct")) or _optional_float(a_intel.get("fg_pct")),
            home_3p_pct=_optional_float(raw.get("home_3p_pct")) or _optional_float(h_intel.get("three_pct")),
            away_3p_pct=_optional_float(raw.get("away_3p_pct")) or _optional_float(a_intel.get("three_pct")),
            home_ft_pct=_optional_float(raw.get("home_ft_pct")) or _optional_float(h_intel.get("ft_pct")),
            away_ft_pct=_optional_float(raw.get("away_ft_pct")) or _optional_float(a_intel.get("ft_pct")),
            home_reb=_optional_float(raw.get("home_reb")) or _optional_float(h_intel.get("avg_reb")),
            away_reb=_optional_float(raw.get("away_reb")) or _optional_float(a_intel.get("avg_reb")),
            home_tov=_optional_float(raw.get("home_tov")) or _optional_float(h_intel.get("avg_tov")),
            away_tov=_optional_float(raw.get("away_tov")) or _optional_float(a_intel.get("avg_tov")),
            season_series=str(raw.get("season_series") or ""),
            away_prev_venue_abbr=str(raw.get("away_prev_venue_abbr") or ""),
            decimal_odds=fallback_odds,
            home_spread_odds=eff_home_odds,
            away_spread_odds=eff_away_odds,
            over_odds=over_odds if over_odds is not None else _optional_float(raw.get("over_odds")),
            under_odds=under_odds if under_odds is not None else _optional_float(raw.get("under_odds")),
            bet_side=bet_side,
            odds_source=odds_source or str(raw.get("odds_provider") or ""),
        )
    )


def evaluate_bookmakers(
    game: dict[str, Any],
    *,
    home_b2b: bool | None = None,
    away_b2b: bool | None = None,
    home_injury_penalty: float = 0.0,
    away_injury_penalty: float = 0.0,
    bet_side: str = "auto",
) -> list[BookmakerEvaluation]:
    """對該場比賽所有抓到的博彩公司盤口逐一自動計算期望值，依 EV% 由高至低排序。"""
    raw = game.get("raw") if isinstance(game.get("raw"), dict) else {}
    books = raw.get("bookmakers") or []
    evaluations: list[BookmakerEvaluation] = []

    for bm in books:
        if not isinstance(bm, dict):
            continue
        spread = _optional_float(bm.get("home_spread"))
        h_odds = _optional_float(bm.get("home_spread_odds"))
        a_odds = _optional_float(bm.get("away_spread_odds"))
        ou = _optional_float(bm.get("over_under"))
        o_odds = _optional_float(bm.get("over_odds"))
        u_odds = _optional_float(bm.get("under_odds"))
        name = str(bm.get("bookmaker") or "國際莊家")

        if spread is None:
            evaluations.append(
                BookmakerEvaluation(
                    bookmaker=name,
                    home_spread=None,
                    home_spread_odds=h_odds,
                    away_spread_odds=a_odds,
                    over_under=ou,
                    over_odds=o_odds,
                    under_odds=u_odds,
                    best_side_label="無讓分盤",
                    best_odds=None,
                    edge=None,
                    win_probability=None,
                    ev_percent=None,
                    kelly_fraction_pct=None,
                    raw_book=bm,
                )
            )
            continue

        try:
            res = evaluate_from_game_dict(
                game,
                home_b2b=home_b2b,
                away_b2b=away_b2b,
                home_injury_penalty=home_injury_penalty,
                away_injury_penalty=away_injury_penalty,
                market_spread=spread,
                market_total=ou,
                decimal_odds=None,
                home_spread_odds=h_odds,
                away_spread_odds=a_odds,
                over_odds=o_odds,
                under_odds=u_odds,
                bet_side=bet_side,
                odds_source=name,
            )
            evaluations.append(
                BookmakerEvaluation(
                    bookmaker=name,
                    home_spread=spread,
                    home_spread_odds=h_odds,
                    away_spread_odds=a_odds,
                    over_under=ou,
                    over_odds=o_odds,
                    under_odds=u_odds,
                    best_side_label=res.evaluated_side_label,
                    best_odds=res.decimal_odds,
                    edge=res.edge,
                    win_probability=res.win_probability,
                    ev_percent=res.ev_percent,
                    kelly_fraction_pct=res.kelly_fraction_pct,
                    raw_book=bm,
                )
            )
        except ValueError:
            continue

    evaluations.sort(key=lambda e: e.ev_percent if e.ev_percent is not None else -9999.0, reverse=True)
    return evaluations


# ---------------------------------------------------------------------------
# 內部輔助計算
# ---------------------------------------------------------------------------
def _evaluate_total(
    *,
    inp: PredictionInput,
    home_injury_adj: float,
    away_injury_adj: float,
    referee_total_adj: float = 0.0,
) -> tuple[float | None, float | None, str, float | None, float | None, float | None]:
    if (
        inp.home_ppg is None
        or inp.away_ppg is None
        or inp.home_opp_ppg is None
        or inp.away_opp_ppg is None
    ):
        return None, None, "", None, None, None

    home_exp = (inp.home_ppg + inp.away_opp_ppg) / 2.0
    away_exp = (inp.away_ppg + inp.home_opp_ppg) / 2.0

    fatigue_pace_adj = 0.0
    if inp.home_b2b:
        fatigue_pace_adj -= 1.2
    if inp.away_b2b:
        fatigue_pace_adj -= 1.5
    if inp.home_3in4:
        fatigue_pace_adj -= 0.8
    if inp.away_3in4:
        fatigue_pace_adj -= 0.8

    # 傷兵扣分部分影響進攻火力 + 裁判尺度總分修正
    injury_total_adj = (home_injury_adj + away_injury_adj) * 0.45
    pred_total = round(home_exp + away_exp + fatigue_pace_adj + injury_total_adj + referee_total_adj, 1)

    if inp.market_total is None or not math.isfinite(inp.market_total):
        return pred_total, None, "", None, None, None

    diff = pred_total - inp.market_total
    if diff >= 0:
        edge_abs = diff
        side_label = f"大分 (Over {inp.market_total:.1f})"
        odds = inp.over_odds if (inp.over_odds and inp.over_odds > 1.0) else config.DEFAULT_DECIMAL_ODDS
    else:
        edge_abs = -diff
        side_label = f"小分 (Under {inp.market_total:.1f})"
        odds = inp.under_odds if (inp.under_odds and inp.under_odds > 1.0) else config.DEFAULT_DECIMAL_ODDS

    win_p = margin_to_win_probability(edge_abs, scale=config.TOTAL_LOGISTIC_SCALE)
    ev_pct = calculate_ev(win_p, odds) * 100.0
    kelly_pct = calculate_fractional_kelly_pct(win_p, odds)
    return (
        pred_total,
        round(edge_abs, 2),
        side_label,
        round(win_p, 4),
        round(ev_pct, 2),
        round(kelly_pct, 2),
    )


def _format_spread(spread: float) -> str:
    if spread > 0:
        return f"+{spread:.1f}"
    if spread < 0:
        return f"{spread:.1f}"
    return "PK"


def _evaluate_nba_multifactor_confidence(
    *,
    inp: PredictionInput,
    evaluated_side: str,
    home_bd: TeamStrengthBreakdown,
    away_bd: TeamStrengthBreakdown,
    split_adj: float,
    momentum_adj: float,
    rest_adj: float,
) -> tuple[int, list[str]]:
    """綜合非賠率因子計算多因子可信度分數（0~100）與檢核摘要。"""
    score = 68
    reasons: list[str] = []
    is_home = evaluated_side == "home"

    # 1. 資料完整度（有實際淨勝分比純戰績推估更可靠）
    if home_bd.method == "point_diff" and away_bd.method == "point_diff":
        score += 6
        reasons.append("淨勝分完整")
    else:
        score -= 10
        reasons.append("缺少場均淨勝分")

    # 2. 體能與賽程疲勞（我方背靠背 / 4天3戰扣分；對手疲勞加分）
    my_b2b = inp.home_b2b if is_home else inp.away_b2b
    opp_b2b = inp.away_b2b if is_home else inp.home_b2b
    my_3in4 = inp.home_3in4 if is_home else inp.away_3in4
    opp_3in4 = inp.away_3in4 if is_home else inp.home_3in4

    if my_b2b:
        score -= 14
        reasons.append("我方B2B疲勞風險")
    elif opp_b2b:
        score += 8
        reasons.append("對手B2B體能劣勢")

    if my_3in4:
        score -= 8
        reasons.append("我方4天3戰")
    elif opp_3in4:
        score += 5
        reasons.append("對手4天3戰")

    # 3. 休兵天數差
    signed_rest = rest_adj if is_home else -rest_adj
    if signed_rest >= 0.4:
        score += 5
        reasons.append("休兵天數佔優")
    elif signed_rest <= -0.4:
        score -= 6
        reasons.append("休兵天數劣勢")

    # 4. 近 10 場狀態與主客場分化一致度
    my_l10 = home_bd.last10_win_pct if is_home else away_bd.last10_win_pct
    opp_l10 = away_bd.last10_win_pct if is_home else home_bd.last10_win_pct
    if my_l10 is not None and opp_l10 is not None:
        if my_l10 - opp_l10 >= 0.2:
            score += 7
            reasons.append("近10場狀態領先")
        elif my_l10 - opp_l10 <= -0.2:
            score -= 8
            reasons.append("近10場處於下風")

    signed_split = split_adj if is_home else -split_adj
    if signed_split >= 0.4:
        score += 4
        reasons.append("主客場分化有利")
    elif signed_split <= -0.4:
        score -= 5
        reasons.append("主客場分化不利")

    # 5. 傷兵不確定性風險（我方有傷兵名單且未充分扣分時提醒）
    my_inj_cnt = inp.home_injury_count if is_home else inp.away_injury_count
    my_inj_pen = abs(inp.home_injury_penalty if is_home else inp.away_injury_penalty)
    if my_inj_cnt >= 3 and my_inj_pen < 0.5:
        score -= 10
        reasons.append(f"我方傷兵{my_inj_cnt}名風險")
    elif my_inj_cnt >= 1 and my_inj_pen == 0.0:
        score -= 4
        reasons.append(f"我方傷兵{my_inj_cnt}名待留意")

    # 6. 盤口異動方向（開盤 -> 即時）
    if inp.open_spread is not None and math.isfinite(inp.open_spread):
        # market_spread 變小代表資金支持主隊；變大代表支持客隊
        move_for_home = inp.open_spread - inp.market_spread
        aligned_move = move_for_home if is_home else -move_for_home
        if aligned_move >= 0.5:
            score += 6
            reasons.append("盤口走勢同向")
        elif aligned_move <= -0.5:
            score -= 9
            reasons.append("盤口資金反向警示")

    score = max(15, min(98, int(round(score))))
    if not reasons:
        reasons.append("基本面中性平衡")
    return score, reasons[:4]


def _build_recommendation(
    *,
    is_notable_edge: bool,
    ev_percent: float,
    confidence_score: int = 70,
) -> tuple[str, str]:
    min_conf = config.MIN_CONFIDENCE_FOR_POSITIVE
    if is_notable_edge and ev_percent > 0 and confidence_score >= min_conf:
        return f"正向統計偏差（多因子確認 {confidence_score} 分）", "positive"
    if ev_percent > 0 and confidence_score < min_conf:
        return f"正 EV 但多因子風險偏高（可信度 {confidence_score} 分，建議審慎）", "warning"
    if is_notable_edge and ev_percent <= 0:
        return "盤口偏差達門檻（但賠率換算 EV ≤ 0）", "warning"
    if ev_percent > 0:
        return f"微幅正向偏差（Edge 未達門檻｜可信度 {confidence_score} 分）", "warning"
    return "無正向統計偏差（僅供歷史統計參考）", "negative"


def _optional_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _optional_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(float(val))
    except (ValueError, TypeError):
        return None


# ---------------------------------------------------------------------------
# 足球四大聯賽：泊松 + Dixon-Coles 進球期望與亞洲讓球／大小球／1X2 計算引擎
# ---------------------------------------------------------------------------
def _poisson_pmf(lam: float, k: int) -> float:
    if lam <= 0:
        return 1.0 if k == 0 else 0.0
    return math.exp(-lam) * (lam ** k) / math.factorial(k)


def _build_bivariate_goal_matrix(
    lam_home: float,
    lam_away: float,
    max_goals: int = 8,
    rho: float = config.SOCCER_DIXON_COLES_RHO,
) -> list[list[float]]:
    """建構足球進球聯合機率矩陣 P(主=i, 客=j)（含 Dixon-Coles 低比分修正）。"""
    p_h = [_poisson_pmf(lam_home, i) for i in range(max_goals + 1)]
    p_a = [_poisson_pmf(lam_away, j) for j in range(max_goals + 1)]
    matrix: list[list[float]] = []
    total_p = 0.0
    for i in range(max_goals + 1):
        row: list[float] = []
        for j in range(max_goals + 1):
            tau = 1.0
            if i == 0 and j == 0:
                tau = max(0.05, 1.0 - lam_home * lam_away * rho)
            elif i == 0 and j == 1:
                tau = max(0.05, 1.0 + lam_home * rho)
            elif i == 1 and j == 0:
                tau = max(0.05, 1.0 + lam_away * rho)
            elif i == 1 and j == 1:
                tau = max(0.05, 1.0 - rho)
            val = p_h[i] * p_a[j] * tau
            row.append(val)
            total_p += val
        matrix.append(row)
    if total_p > 0:
        inv = 1.0 / total_p
        for i in range(max_goals + 1):
            for j in range(max_goals + 1):
                matrix[i][j] *= inv
    return matrix


def _soccer_form_adj(form_str: str) -> float:
    """將近 5 場狀態（如 'WWDLW'）轉為小幅進球期望加成（約 -0.15 ~ +0.15 球）。"""
    s = (form_str or "").strip().upper()
    valid = [ch for ch in s if ch in ("W", "D", "L")]
    if not valid:
        return 0.0
    pts = sum(3 if ch == "W" else (1 if ch == "D" else 0) for ch in valid)
    avg_pts = pts / (len(valid) * 3.0)  # 0.0 ~ 1.0, neutral ~0.46
    return max(-0.18, min(0.18, (avg_pts - 0.46) * 0.36))


def _asian_handicap_probs(
    matrix: list[list[float]],
    handicap: float,
    side: str,
) -> tuple[float, float, float]:
    """依進球矩陣計算亞洲讓球盤（含平手/半球/一球/平半/半一）的等效 (勝率, 走水率, 敗率)。"""
    # 拆解四分之一盤（如 -0.25 -> 50% 在 0.0 + 50% 在 -0.5）
    frac = round((handicap * 4) % 4)
    if frac in (1, 3):
        lines = (handicap - 0.25, handicap + 0.25)
    else:
        lines = (handicap,)

    win_sum = push_sum = loss_sum = 0.0
    weight = 1.0 / len(lines)
    n = len(matrix)
    for line in lines:
        for i in range(n):
            for j in range(n):
                p = matrix[i][j]
                diff = (i - j) + line if side == "home" else (j - i) - line
                if diff > 1e-9:
                    win_sum += p * weight
                elif abs(diff) <= 1e-9:
                    push_sum += p * weight
                else:
                    loss_sum += p * weight
    return win_sum, push_sum, loss_sum


def _total_goals_probs(
    matrix: list[list[float]],
    line: float,
    is_over: bool,
) -> tuple[float, float, float]:
    """依進球矩陣計算大小球（含四分之一盤與整數盤走水）之 (勝率, 走水率, 敗率)。"""
    frac = round((line * 4) % 4)
    lines = (line - 0.25, line + 0.25) if frac in (1, 3) else (line,)
    win_sum = push_sum = loss_sum = 0.0
    weight = 1.0 / len(lines)
    n = len(matrix)
    for ln in lines:
        for i in range(n):
            for j in range(n):
                p = matrix[i][j]
                diff = (i + j) - ln
                if abs(diff) <= 1e-9:
                    push_sum += p * weight
                elif (diff > 0 and is_over) or (diff < 0 and not is_over):
                    win_sum += p * weight
                else:
                    loss_sum += p * weight
    return win_sum, push_sum, loss_sum


def _ev_with_push(win_p: float, loss_p: float, decimal_odds: float) -> float:
    """含走水退款（Push）之精確期望值：EV = P(win)*(odds - 1) - P(loss)。"""
    return win_p * (decimal_odds - 1.0) - loss_p


def _kelly_with_push(win_p: float, loss_p: float, decimal_odds: float) -> float:
    if decimal_odds <= 1.0:
        return 0.0
    ev = _ev_with_push(win_p, loss_p, decimal_odds)
    if ev <= 0.0:
        return 0.0
    full_kelly = ev / (decimal_odds - 1.0)
    return min(max(0.0, full_kelly * config.KELLY_FRACTION) * 100.0, 25.0)


def evaluate_soccer_from_game_dict(
    game: dict[str, Any],
    *,
    home_congestion: bool = False,
    away_congestion: bool = False,
    home_injury_penalty: float = 0.0,
    away_injury_penalty: float = 0.0,
    market_spread: float = 0.0,
    market_total: float | None = None,
    decimal_odds: float | None = None,
    home_spread_odds: float | None = None,
    away_spread_odds: float | None = None,
    over_odds: float | None = None,
    under_odds: float | None = None,
    bet_side: str = "auto",
    odds_source: str = "",
) -> PredictionResult:
    """歐洲足球四大聯賽：泊松 + Dixon-Coles 進球期望、亞洲讓球盤、大小球與 1X2 精算引擎。"""
    if not math.isfinite(market_spread):
        raise ValueError("讓球盤口必須為有效數值（例如 -0.5 或 +0.5）")

    raw = game.get("raw") if isinstance(game.get("raw"), dict) else {}
    slug = str(game.get("league_slug") or raw.get("league_slug") or "eng.1")
    default_soccer_cfg = {
        "name_zh": str(game.get("league_name") or raw.get("league_name") or "足球"),
        "avg_goals_per_team": 1.42,
        "home_mult": 1.11,
        "away_mult": 0.91,
    }
    league_cfg = config.SOCCER_LEAGUES.get(slug, default_soccer_cfg)
    league_name = str(game.get("league_name") or raw.get("league_name") or league_cfg["name_zh"])

    home_disp = str(raw.get("home_short") or game.get("home_team") or "主隊")
    away_disp = str(raw.get("away_short") or game.get("away_team") or "客隊")

    base_avg = float(league_cfg["avg_goals_per_team"])
    home_mult = float(league_cfg["home_mult"])
    away_mult = float(league_cfg["away_mult"])

    h_gf = _optional_float(raw.get("home_ppg"))
    h_ga = _optional_float(raw.get("home_opp_ppg"))
    a_gf = _optional_float(raw.get("away_ppg"))
    a_ga = _optional_float(raw.get("away_opp_ppg"))

    if h_gf is not None and h_ga is not None and a_gf is not None and a_ga is not None:
        h_att = max(0.45, min(2.2, h_gf / base_avg))
        h_def = max(0.45, min(2.2, h_ga / base_avg))
        a_att = max(0.45, min(2.2, a_gf / base_avg))
        a_def = max(0.45, min(2.2, a_ga / base_avg))
        lam_h = base_avg * h_att * a_def * home_mult
        lam_a = base_avg * a_att * h_def * away_mult
        method_label = f"{league_name} 泊松進球期望模型 (Dixon-Coles)"
    else:
        lam_h = base_avg * home_mult
        lam_a = base_avg * away_mult
        method_label = f"{league_name} 基準泊松模型"

    # 近 5 場狀態微調
    h_form_adj = _soccer_form_adj(str(raw.get("home_form") or game.get("home_last10") or ""))
    a_form_adj = _soccer_form_adj(str(raw.get("away_form") or game.get("away_last10") or ""))
    momentum_adj = h_form_adj - a_form_adj

    # 歐戰／一週雙賽疲勞與傷停扣球
    h_cong_adj = config.SOCCER_CONGESTION_PENALTY_HOME if home_congestion else 0.0
    a_cong_adj = config.SOCCER_CONGESTION_PENALTY_AWAY if away_congestion else 0.0
    h_inj_adj = -abs(float(home_injury_penalty))
    a_inj_adj = -abs(float(away_injury_penalty))

    lam_h = max(0.25, min(4.2, lam_h + h_form_adj + h_cong_adj + h_inj_adj * 0.7))
    lam_a = max(0.20, min(3.8, lam_a + a_form_adj + a_cong_adj + a_inj_adj * 0.7))
    # 傷停同時略為削弱對手防守或自身防守，避免只降總分不降勝率
    if h_inj_adj < 0:
        lam_a = min(4.0, lam_a + abs(h_inj_adj) * 0.3)
    if a_inj_adj < 0:
        lam_h = min(4.2, lam_h + abs(a_inj_adj) * 0.3)

    matrix = _build_bivariate_goal_matrix(lam_h, lam_a)

    # 1X2 勝平負與雙方進球（BTTS）機率
    p_home_win = sum(matrix[i][j] for i in range(9) for j in range(9) if i > j)
    p_draw = sum(matrix[i][i] for i in range(9))
    p_away_win = sum(matrix[i][j] for i in range(9) for j in range(9) if i < j)
    p_btts = sum(matrix[i][j] for i in range(1, 9) for j in range(1, 9))

    predicted_margin = lam_h - lam_a
    predicted_spread = -predicted_margin
    home_edge = predicted_margin + market_spread
    away_edge = -home_edge

    # 評估主/客亞洲讓球盤
    h_win_p, h_push_p, h_loss_p = _asian_handicap_probs(matrix, market_spread, "home")
    a_win_p, a_push_p, a_loss_p = _asian_handicap_probs(matrix, market_spread, "away")

    eff_h_odds = home_spread_odds if decimal_odds is None else None
    eff_a_odds = away_spread_odds if decimal_odds is None else None
    if decimal_odds is None:
        if eff_h_odds is None:
            eff_h_odds = _optional_float(raw.get("home_spread_odds"))
        if eff_a_odds is None:
            eff_a_odds = _optional_float(raw.get("away_spread_odds"))
    fallback_odds = decimal_odds if decimal_odds is not None else config.DEFAULT_DECIMAL_ODDS

    h_odds_use = eff_h_odds if (eff_h_odds and eff_h_odds > 1.0) else fallback_odds
    a_odds_use = eff_a_odds if (eff_a_odds and eff_a_odds > 1.0) else fallback_odds

    side_choice = (bet_side or "auto").strip().lower()
    if side_choice == "home":
        evaluated_side = "home"
    elif side_choice == "away":
        evaluated_side = "away"
    else:
        ev_h = _ev_with_push(h_win_p, h_loss_p, h_odds_use)
        ev_a = _ev_with_push(a_win_p, a_loss_p, a_odds_use)
        evaluated_side = "home" if ev_h >= ev_a else "away"

    if evaluated_side == "home":
        win_p, push_p, loss_p = h_win_p, h_push_p, h_loss_p
        edge = home_edge
        used_odds = h_odds_use
        sp_txt = _format_soccer_spread(market_spread)
        evaluated_side_label = f"主隊受/讓球 ({home_disp} {sp_txt})"
    else:
        win_p, push_p, loss_p = a_win_p, a_push_p, a_loss_p
        edge = away_edge
        used_odds = a_odds_use
        sp_txt = _format_soccer_spread(-market_spread)
        evaluated_side_label = f"客隊受/讓球 ({away_disp} {sp_txt})"

    if not math.isfinite(used_odds) or used_odds <= 1.0:
        raise ValueError("小數賠率必須為大於 1.00 的有效數值（例如 1.90）")

    ev_decimal = _ev_with_push(win_p, loss_p, used_odds)
    ev_percent = ev_decimal * 100.0
    kelly_pct = _kelly_with_push(win_p, loss_p, used_odds)
    is_notable = edge > config.SOCCER_EDGE_ALERT_THRESHOLD

    if is_notable and ev_percent > 0:
        recommendation, signal_level = "顯著正向統計偏差（客觀數據指標）", "positive"
    elif is_notable and ev_percent <= 0:
        recommendation, signal_level = "盤口偏差達門檻（但賠率換算 EV ≤ 0）", "warning"
    elif ev_percent > 0:
        recommendation, signal_level = "微幅正向偏差（進球盤差未達 0.25 球）", "warning"
    else:
        recommendation, signal_level = "無正向統計偏差（僅供歷史統計參考）", "negative"

    # 大小球預測
    pred_total = round(lam_h + lam_a, 2)
    total_edge: float | None = None
    total_side_label = ""
    total_win_prob: float | None = None
    total_ev_pct: float | None = None
    total_kelly_pct: float | None = None

    if market_total is not None and math.isfinite(market_total):
        diff = pred_total - market_total
        is_over = diff >= 0
        total_edge = round(abs(diff), 2)
        total_side_label = f"大球 (Over {market_total:g})" if is_over else f"小球 (Under {market_total:g})"
        o_odds = over_odds if over_odds is not None else _optional_float(raw.get("over_odds"))
        u_odds = under_odds if under_odds is not None else _optional_float(raw.get("under_odds"))
        t_odds = (o_odds if (o_odds and o_odds > 1.0) else config.DEFAULT_DECIMAL_ODDS) if is_over else (
            u_odds if (u_odds and u_odds > 1.0) else config.DEFAULT_DECIMAL_ODDS
        )
        tw, _tp, tl = _total_goals_probs(matrix, market_total, is_over)
        total_win_prob = round(tw, 4)
        total_ev_pct = round(_ev_with_push(tw, tl, t_odds) * 100.0, 2)
        total_kelly_pct = round(_kelly_with_push(tw, tl, t_odds), 2)

    # 1X2 勝平負與雙方進球摘要（若有 1X2 賠率一併提示最佳 1X2 選項）
    h_ml = _optional_float(raw.get("home_ml_odds"))
    d_ml = _optional_float(raw.get("draw_ml_odds"))
    a_ml = _optional_float(raw.get("away_ml_odds"))
    ml_best = ""
    ml_candidates: list[tuple[str, float, float]] = []
    if h_ml and h_ml > 1.0:
        ml_candidates.append((f"{home_disp}獨贏", h_ml, (p_home_win * h_ml - 1.0) * 100.0))
    if d_ml and d_ml > 1.0:
        ml_candidates.append(("和局", d_ml, (p_draw * d_ml - 1.0) * 100.0))
    if a_ml and a_ml > 1.0:
        ml_candidates.append((f"{away_disp}獨贏", a_ml, (p_away_win * a_ml - 1.0) * 100.0))
    if ml_candidates:
        ml_candidates.sort(key=lambda x: x[2], reverse=True)
        b_lbl, b_od, b_ev = ml_candidates[0]
        ml_best = f" ｜ 1X2最優：{b_lbl} ({b_od:.2f}, EV {b_ev:+.1f}%)"

    soccer_1x2_note = (
        f"1X2機率：主勝 {p_home_win*100:.1f}% / 和局 {p_draw*100:.1f}% / 客勝 {p_away_win*100:.1f}%"
        f" ｜ 雙方進球(BTTS) {p_btts*100:.1f}%{ml_best}"
    )

    return PredictionResult(
        home_strength=round(h_gf - h_ga, 2) if (h_gf is not None and h_ga is not None) else 0.0,
        away_strength=round(a_gf - a_ga, 2) if (a_gf is not None and a_ga is not None) else 0.0,
        strength_method=method_label,
        split_adj=0.0,
        momentum_adj=round(momentum_adj, 2),
        home_court_adj=round((home_mult - away_mult) * base_avg, 2),
        altitude_adj=0.0,
        home_b2b_adj=round(h_cong_adj, 2),
        away_b2b_adj=round(a_cong_adj, 2),
        fatigue_3in4_adj=0.0,
        rest_adj=0.0,
        home_injury_adj=round(h_inj_adj, 2),
        away_injury_adj=round(a_inj_adj, 2),
        predicted_margin=round(predicted_margin, 2),
        predicted_spread=round(predicted_spread, 2),
        home_edge=round(home_edge, 2),
        evaluated_side=evaluated_side,
        evaluated_side_label=evaluated_side_label,
        edge=round(edge, 2),
        is_notable_edge=is_notable,
        win_probability=round(win_p, 4),
        home_ml_win_probability=round(p_home_win, 4),
        ev_decimal=round(ev_decimal, 4),
        ev_percent=round(ev_percent, 2),
        kelly_fraction_pct=round(kelly_pct, 2),
        recommendation=recommendation,
        signal_level=signal_level,
        market_spread=round(market_spread, 2),
        market_total=round(market_total, 2) if market_total is not None else None,
        decimal_odds=round(used_odds, 3),
        odds_source=odds_source or str(raw.get("odds_provider") or "手動輸入"),
        predicted_total=pred_total,
        total_edge=total_edge,
        total_side_label=total_side_label,
        total_win_probability=total_win_prob,
        total_ev_percent=total_ev_pct,
        total_kelly_pct=total_kelly_pct,
        sport="soccer",
        league_name=league_name,
        expected_home_goals=round(lam_h, 2),
        expected_away_goals=round(lam_a, 2),
        draw_probability=round(p_draw, 4),
        away_ml_win_probability=round(p_away_win, 4),
        btts_probability=round(p_btts, 4),
        push_probability=round(push_p, 4),
        soccer_1x2_note=soccer_1x2_note,
    )


def evaluate_generic_sport_from_game_dict(
    game: dict[str, Any],
    *,
    home_b2b: bool = False,
    away_b2b: bool = False,
    home_injury_penalty: float = 0.0,
    away_injury_penalty: float = 0.0,
    market_spread: float = 0.0,
    market_total: float | None = None,
    decimal_odds: float | None = None,
    home_spread_odds: float | None = None,
    away_spread_odds: float | None = None,
    over_odds: float | None = None,
    under_odds: float | None = None,
    bet_side: str = "auto",
    odds_source: str = "",
) -> PredictionResult:
    """通用多球種分析回退引擎（generic_sport_model：支援棒球、冰球、網球、羽球、排球、美足、電競等）。

    核心算法：
    1. 優先由盤口雙邊賠率（讓分賠率或獨贏賠率）扣除莊家抽水後推算「市場隱含勝率」作為基準。
    2. 結合總戰績勝率、主客戰績、近 10 場（last10）、連勝／連敗動能（streak）、疲勞度與傷兵扣分，
       以收斂加權方式修正模型勝率，並計算多因子綜合可信度（0~100）。
    3. 確保任何球種皆能穩定輸出勝率、盤口偏差、EV%、1/4 凱利比例與大小分評估，絕不拋出異常。
    """
    raw = game.get("raw") if isinstance(game.get("raw"), dict) else {}
    sport = str(game.get("sport") or raw.get("sport") or "other").strip().lower()
    sport_zh = str(raw.get("sport_zh") or config.translate_sport_name(sport))
    league_name = str(game.get("league_name") or raw.get("league_name") or sport_zh)
    home_disp = str(raw.get("home_short") or game.get("home_team") or "主隊")
    away_disp = str(raw.get("away_short") or game.get("away_team") or "客隊")

    eff_h_odds = home_spread_odds if decimal_odds is None else None
    eff_a_odds = away_spread_odds if decimal_odds is None else None
    if decimal_odds is None:
        if eff_h_odds is None:
            eff_h_odds = _optional_float(raw.get("home_spread_odds")) or _optional_float(raw.get("home_ml_odds"))
        if eff_a_odds is None:
            eff_a_odds = _optional_float(raw.get("away_spread_odds")) or _optional_float(raw.get("away_ml_odds"))

    fallback_odds = decimal_odds if (decimal_odds is not None and decimal_odds > 1.0) else config.DEFAULT_DECIMAL_ODDS
    h_odds_use = eff_h_odds if (eff_h_odds and eff_h_odds > 1.0) else fallback_odds
    a_odds_use = eff_a_odds if (eff_a_odds and eff_a_odds > 1.0) else fallback_odds

    # 1. 去水後市場隱含勝率（作為市場基準）
    if eff_h_odds and eff_a_odds and eff_h_odds > 1.0 and eff_a_odds > 1.0:
        inv_h = 1.0 / eff_h_odds
        inv_a = 1.0 / eff_a_odds
        market_home_p = inv_h / (inv_h + inv_a)
    else:
        market_home_p = 0.5

    # 2. 基本面與近況因子微調（勝率差、近 10 場、連勝、疲勞、傷兵）
    h_rec_p = record_to_win_pct(str(game.get("home_record") or ""))
    a_rec_p = record_to_win_pct(str(game.get("away_record") or ""))
    h_l10_p = record_to_win_pct(str(game.get("home_last10") or ""))
    a_l10_p = record_to_win_pct(str(game.get("away_last10") or ""))
    h_strk = parse_streak_value(str(raw.get("home_streak") or ""))
    a_strk = parse_streak_value(str(raw.get("away_streak") or ""))

    delta_p = 0.0
    conf_score = 62
    conf_reasons: list[str] = []

    if h_rec_p is not None and a_rec_p is not None:
        delta_p += max(-0.08, min(0.08, (h_rec_p - a_rec_p) * 0.25))
        conf_score += 6
        conf_reasons.append("戰績資料完整")
    if h_l10_p is not None and a_l10_p is not None:
        delta_p += max(-0.08, min(0.08, (h_l10_p - a_l10_p) * 0.22))
        conf_score += 6
        conf_reasons.append("近10場趨勢納入")
    if h_strk != 0 or a_strk != 0:
        delta_p += max(-0.04, min(0.04, (h_strk - a_strk) * 0.008))

    b2b_delta = (-0.03 if home_b2b else 0.0) + (0.03 if away_b2b else 0.0)
    inj_delta = (-abs(home_injury_penalty) + abs(away_injury_penalty)) * 0.015
    delta_p += b2b_delta + inj_delta

    # 若為讓分盤（market_spread != 0），市場隱含機率已反映盤口，額外微調保持保守
    model_home_p = max(0.12, min(0.88, market_home_p + delta_p))
    model_away_p = 1.0 - model_home_p

    # 3. 決定評估方向
    ev_h_raw = calculate_ev(model_home_p, h_odds_use)
    ev_a_raw = calculate_ev(model_away_p, a_odds_use)
    side_choice = (bet_side or "auto").strip().lower()
    if side_choice == "home":
        evaluated_side = "home"
    elif side_choice == "away":
        evaluated_side = "away"
    else:
        evaluated_side = "home" if ev_h_raw >= ev_a_raw else "away"

    if evaluated_side == "home":
        win_p = model_home_p
        used_odds = h_odds_use
        if abs(market_spread) < 1e-9:
            evaluated_side_label = f"主方勝出 ({home_disp})"
        else:
            evaluated_side_label = f"主方讓分 ({home_disp} {_format_spread(market_spread)})"
        prob_edge = model_home_p - market_home_p
    else:
        win_p = model_away_p
        used_odds = a_odds_use
        if abs(market_spread) < 1e-9:
            evaluated_side_label = f"客方勝出 ({away_disp})"
        else:
            evaluated_side_label = f"客方讓分 ({away_disp} {_format_spread(-market_spread)})"
        prob_edge = model_away_p - (1.0 - market_home_p)

    # 多因子可信度加分（key_metrics / 疲勞 / 近況一致）
    km = raw.get("key_metrics") if isinstance(raw.get("key_metrics"), dict) else {}
    if km:
        conf_score += 6
        conf_reasons.append("含進階補充情報")
    if (evaluated_side == "home" and home_b2b) or (evaluated_side == "away" and away_b2b):
        conf_score -= 12
        conf_reasons.append("評估方賽程疲勞")
    conf_score = max(25, min(92, conf_score))
    if not conf_reasons:
        conf_reasons.append("市場隱含機率基準")

    ev_decimal = calculate_ev(win_p, used_odds)
    ev_percent = ev_decimal * 100.0
    kelly_pct = calculate_fractional_kelly_pct(win_p, used_odds)
    if conf_score < config.MIN_CONFIDENCE_FOR_POSITIVE:
        kelly_pct = round(kelly_pct * 0.5, 2)

    # 等效盤口偏差（以百分點 * 0.5 近似等效分差概念，便於 UI 呈現）
    edge_val = round(prob_edge * 100.0, 2)
    is_notable = prob_edge >= 0.03
    recommendation, signal_level = _build_recommendation(
        is_notable_edge=is_notable,
        ev_percent=ev_percent,
        confidence_score=conf_score,
    )

    # 4. 大小分評估（若有場均得失分與 market_total）
    h_ppg = _optional_float(raw.get("home_ppg"))
    a_ppg = _optional_float(raw.get("away_ppg"))
    h_opp = _optional_float(raw.get("home_opp_ppg"))
    a_opp = _optional_float(raw.get("away_opp_ppg"))
    pred_total: float | None = None
    total_edge: float | None = None
    total_side_label = ""
    total_win_prob: float | None = None
    total_ev_pct: float | None = None
    total_kelly_pct: float | None = None

    if h_ppg is not None and a_ppg is not None and h_opp is not None and a_opp is not None:
        pred_total = round((h_ppg + a_opp) / 2.0 + (a_ppg + h_opp) / 2.0, 2)
        if market_total is not None and math.isfinite(market_total):
            tdiff = pred_total - market_total
            is_over = tdiff >= 0
            total_edge = round(abs(tdiff), 2)
            total_side_label = f"大分 (Over {market_total:g})" if is_over else f"小分 (Under {market_total:g})"
            o_od = over_odds if over_odds is not None else _optional_float(raw.get("over_odds"))
            u_od = under_odds if under_odds is not None else _optional_float(raw.get("under_odds"))
            t_od = (o_od if (o_od and o_od > 1.0) else config.DEFAULT_DECIMAL_ODDS) if is_over else (
                u_od if (u_od and u_od > 1.0) else config.DEFAULT_DECIMAL_ODDS
            )
            scale_t = max(1.5, abs(market_total) * 0.18)
            tw = margin_to_win_probability(total_edge * 0.6, scale=scale_t)
            total_win_prob = round(tw, 4)
            total_ev_pct = round(calculate_ev(tw, t_od) * 100.0, 2)
            total_kelly_pct = round(calculate_fractional_kelly_pct(tw, t_od), 2)

    predicted_margin = round((model_home_p - 0.5) * 10.0, 2)
    return PredictionResult(
        home_strength=round((h_rec_p - 0.5) * 10.0, 2) if h_rec_p is not None else 0.0,
        away_strength=round((a_rec_p - 0.5) * 10.0, 2) if a_rec_p is not None else 0.0,
        strength_method=f"{league_name} 通用多因子機率模型 (generic_sport_model)",
        split_adj=0.0,
        momentum_adj=round((h_strk - a_strk) * 0.1, 2),
        home_court_adj=0.0,
        altitude_adj=0.0,
        home_b2b_adj=-0.5 if home_b2b else 0.0,
        away_b2b_adj=-0.5 if away_b2b else 0.0,
        fatigue_3in4_adj=0.0,
        rest_adj=0.0,
        home_injury_adj=-abs(float(home_injury_penalty)),
        away_injury_adj=-abs(float(away_injury_penalty)),
        predicted_margin=predicted_margin,
        predicted_spread=round(-predicted_margin, 2),
        home_edge=round((model_home_p - market_home_p) * 100.0, 2),
        evaluated_side=evaluated_side,
        evaluated_side_label=evaluated_side_label,
        edge=edge_val,
        is_notable_edge=is_notable,
        win_probability=round(win_p, 4),
        home_ml_win_probability=round(model_home_p, 4),
        ev_decimal=round(ev_decimal, 4),
        ev_percent=round(ev_percent, 2),
        kelly_fraction_pct=round(kelly_pct, 2),
        recommendation=recommendation,
        signal_level=signal_level,
        market_spread=round(market_spread, 2),
        market_total=round(market_total, 2) if market_total is not None else None,
        decimal_odds=round(used_odds, 3),
        odds_source=odds_source or str(raw.get("odds_provider") or "台灣運彩"),
        predicted_total=pred_total,
        total_edge=total_edge,
        total_side_label=total_side_label,
        total_win_probability=total_win_prob,
        total_ev_percent=total_ev_pct,
        total_kelly_pct=total_kelly_pct,
        sport=sport,
        league_name=league_name,
        confidence_score=conf_score,
        confidence_summary=f"多因子可信度 {conf_score}/100（{'｜'.join(conf_reasons)}）",
    )


def _format_soccer_spread(spread: float) -> str:
    if abs(spread) < 1e-9:
        return "0 (平手)"
    if spread > 0:
        return f"+{spread:g}"
    return f"{spread:g}"


def format_betting_copy_text(game: dict[str, Any], res: PredictionResult) -> str:
    """產出乾淨、可直接貼到 LINE / Discord / 筆記的客觀數據情報摘要文字（不含報牌語氣）。"""
    raw = game.get("raw") or {}
    home_full = str(game.get("home_team") or "主隊")
    away_full = str(game.get("away_team") or "客隊")
    home_short = str(raw.get("home_short") or home_full)
    start_tw = str(game.get("start_time_tw") or "")

    if res.sport == "soccer":
        lines = [
            f"【{res.league_name} 賽前客觀數據情報摘要】{start_tw}",
            f"對戰：{home_full} (主) vs {away_full} (客)",
            f"▶ 讓球統計指標：{res.recommendation} → {res.evaluated_side_label}",
            f"  模型預期進球：主 {res.expected_home_goals:.2f} : 客 {res.expected_away_goals:.2f}（估算淨勝 {home_short} {res.predicted_margin:+.2f} 球｜盤口偏差 {res.edge:+.2f} 球）",
            f"  模型統計機率：{res.win_probability*100:.1f}%"
            + (f"（走水 {res.push_probability*100:.1f}%）" if res.push_probability > 0.005 else "")
            + f" ｜ 參考賠率：{res.decimal_odds:.2f}（{res.odds_source}） ｜ 統計 EV：{res.ev_percent:+.2f}% ｜ 1/4 凱利比例：{res.kelly_fraction_pct:.2f}%",
        ]
        if res.predicted_total is not None and res.total_edge is not None and res.total_ev_percent is not None:
            lines.append(
                f"▶ 大小球統計參考：{res.total_side_label}（估算總球 {res.predicted_total:.2f} vs 基準線 {res.market_total:g}｜統計 EV {res.total_ev_percent:+.2f}%）"
            )
        if res.soccer_1x2_note:
            lines.append(f"▶ {res.soccer_1x2_note}")
        lines.append("※ 以上為客觀數據指標與歷史統計參考，僅供賽事研究。")
        return "\n".join(lines)

    sport_title = res.league_name if res.sport not in ("nba", "basketball") else "NBA"
    lines = [
        f"【{sport_title} 賽前客觀數據情報摘要】{start_tw}",
        f"對戰：{away_full} (客) @ {home_full} (主)",
        f"▶ 讓分/勝負統計指標：{res.recommendation} → {res.evaluated_side_label}",
        f"  校準勝率：{res.win_probability*100:.1f}% ｜ 參考賠率：{res.decimal_odds:.2f}（{res.odds_source}） ｜ 統計 EV：{res.ev_percent:+.2f}% ｜ 1/4 凱利比例：{res.kelly_fraction_pct:.2f}%",
    ]
    if res.confidence_summary:
        lines.append(f"▶ {res.confidence_summary}")
    if res.predicted_total is not None and res.total_edge is not None and res.total_ev_percent is not None:
        lines.append(
            f"▶ 大小分統計參考：{res.total_side_label}（估算總分 {res.predicted_total:.1f} vs 基準線 {res.market_total:.1f}｜統計 EV {res.total_ev_percent:+.2f}%）"
        )
    alt_note = f"+海拔{res.altitude_adj:+.1f}" if res.altitude_adj else ""
    extra_bits: list[str] = []
    if res.referee_adj or res.referee_total_adj:
        extra_bits.append(f"裁判{res.referee_adj:+.2f}")
    if res.line_move_adj:
        extra_bits.append(f"盤口移動{res.line_move_adj:+.2f}")
    if res.rotation_adj:
        extra_bits.append(f"輪替{res.rotation_adj:+.2f}")
    if res.travel_adj:
        extra_bits.append(f"旅行{res.travel_adj:+.2f}({res.travel_km:,.0f}km)")
    if res.shooting_fg_adj or res.shooting_3p_adj or res.ft_adj:
        extra_bits.append(f"投籃(FG{res.shooting_fg_adj:+.2f}/3P{res.shooting_3p_adj:+.2f}/FT{res.ft_adj:+.2f})")
    if res.turnover_adj or res.rebound_adj:
        extra_bits.append(f"失誤籃板(TOV{res.turnover_adj:+.2f}/REB{res.rebound_adj:+.2f})")
    if res.h2h_adj:
        extra_bits.append(f"對戰{res.h2h_adj:+.2f}")
    extra_str = ("｜" + "｜".join(extra_bits)) if extra_bits else ""
    lines.append(
        f"▶ 18 因素拆解：攻防效率(主{res.home_strength:+.1f}/客{res.away_strength:+.1f})｜主客{res.home_court_adj+res.split_adj:+.2f}{alt_note}｜休息{res.rest_adj:+.2f}｜B2B(主{res.home_b2b_adj:+.1f}/客{res.away_b2b_adj:+.1f})｜傷兵(主{res.home_injury_adj:+.1f}/客{res.away_injury_adj:+.1f}){extra_str}"
    )
    lines.append("※ 以上為客觀數據指標與歷史統計參考，僅供賽事研究。")
    return "\n".join(lines)
