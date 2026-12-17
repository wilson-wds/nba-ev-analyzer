"""NBA 運彩全因子預測與期望值（EV）核心計算引擎。

純 Python 實作（僅使用標準庫 math、re、dataclasses），零外部數值套件依賴，
確保 PyInstaller 打包體積精簡且 100% 穩定。

納入影響比賽的核心因子：
1. 基礎實力：場均淨勝分（DIFF）結合近 10 場狀態；無淨勝分時由戰績勝率加權推估。
2. 主客場分化：主隊主場戰績與客隊客場戰績相較於總戰績之強弱偏移。
3. 連勝／連敗動能（Streak）：近期連勝或連敗氣勢微調。
4. 主場與高海拔優勢：主場 +2.0 分，丹佛金塊高海拔額外 +0.8 分。
5. 賽程疲勞度：B2B 背靠背（主 -1.5 / 客 -2.5）、4 天內第 3 戰（-1.0）、休兵天數差加成。
6. 傷兵扣分：手動覆蓋為主（支援正負防呆），並提供傷病清單參考扣分估算。
7. 雙邊莊家真實賠率與大小分：自動依評估方向套用對應主/客讓分小數賠率與大小分賠率，
   同步產出讓分盤 EV%、大小分預測總分與 EV%，以及多莊家（Bet365 / Pinnacle / DraftKings）比價排序。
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
    market_total: float | None = None     # 盤口大小分（選填）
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


# ---------------------------------------------------------------------------
# 主分析入口
# ---------------------------------------------------------------------------
def evaluate_matchup(inp: PredictionInput) -> PredictionResult:
    """整合所有賽前影響因子，計算預測分差、總分、Edge、勝率、EV% 與 1/4 凱利建議注碼。"""
    if not math.isfinite(inp.market_spread):
        raise ValueError("盤口讓分必須為有效數值")

    home_abbr = inp.home_abbr.strip().upper() or "HOME"
    away_abbr = inp.away_abbr.strip().upper() or "AWAY"
    home_disp = inp.home_label.strip() or config.translate_team_name(abbr=home_abbr, short=True)[0]
    away_disp = inp.away_label.strip() or config.translate_team_name(abbr=away_abbr, short=True)[0]

    # 1. 基礎實力估算
    home_bd = estimate_team_strength(
        overall_record=inp.home_record,
        split_record=inp.home_home_record,
        last10_record=inp.home_last10,
        point_diff=inp.home_point_diff,
    )
    away_bd = estimate_team_strength(
        overall_record=inp.away_record,
        split_record=inp.away_away_record,
        last10_record=inp.away_last10,
        point_diff=inp.away_point_diff,
    )
    strength_method = (
        "場均淨勝分 + 全因子模型"
        if (home_bd.method == "point_diff" and away_bd.method == "point_diff")
        else "戰績勝率估算 + 全因子模型"
    )

    # 2. 主客場強弱分化修正（僅在採用 point_diff 時避免重複計算；若主隊主場特別強或客隊客場特別弱則微調）
    split_adj = 0.0
    if (
        home_bd.method == "point_diff"
        and home_bd.overall_win_pct is not None
        and home_bd.split_win_pct is not None
    ):
        home_split_delta = home_bd.split_win_pct - home_bd.overall_win_pct
        split_adj += home_split_delta * config.SPLIT_ADVANTAGE_WEIGHT
    if (
        away_bd.method == "point_diff"
        and away_bd.overall_win_pct is not None
        and away_bd.split_win_pct is not None
    ):
        away_split_delta = away_bd.split_win_pct - away_bd.overall_win_pct
        split_adj -= away_split_delta * config.SPLIT_ADVANTAGE_WEIGHT
    split_adj = max(-config.SPLIT_ADVANTAGE_CAP, min(config.SPLIT_ADVANTAGE_CAP, split_adj))

    # 3. 連勝／連敗動能修正
    home_streak_val = parse_streak_value(inp.home_streak)
    away_streak_val = parse_streak_value(inp.away_streak)
    momentum_raw = (home_streak_val - away_streak_val) * config.STREAK_WEIGHT_PER_GAME
    momentum_adj = max(-config.STREAK_CAP, min(config.STREAK_CAP, momentum_raw))

    # 4. 主場與丹佛高海拔加成
    home_court_adj = config.HOME_COURT_ADVANTAGE
    high_alt = (
        inp.is_high_altitude
        if inp.is_high_altitude is not None
        else is_denver_home(home_abbr)
    )
    altitude_adj = config.DENVER_ALTITUDE_BONUS if high_alt else 0.0

    # 5. B2B 疲勞、4 天 3 戰與額外休兵天數差
    home_b2b_adj = config.B2B_PENALTY_HOME if inp.home_b2b else 0.0
    away_b2b_adj = config.B2B_PENALTY_AWAY if inp.away_b2b else 0.0

    home_3in4_adj = config.THREE_IN_FOUR_PENALTY if inp.home_3in4 else 0.0
    away_3in4_adj = config.THREE_IN_FOUR_PENALTY if inp.away_3in4 else 0.0
    fatigue_3in4_adj = home_3in4_adj - away_3in4_adj

    # 額外休兵天數差（將 0 天視為至少 1 天以避免與 B2B 扣分重複疊加）
    rest_adj = 0.0
    if inp.home_rest_days is not None and inp.away_rest_days is not None:
        h_rest_eff = max(1, min(3, int(inp.home_rest_days)))
        a_rest_eff = max(1, min(3, int(inp.away_rest_days)))
        rest_adj = max(
            -config.REST_ADVANTAGE_CAP,
            min(config.REST_ADVANTAGE_CAP, (h_rest_eff - a_rest_eff) * config.REST_ADVANTAGE_PER_DAY),
        )

    # 6. 傷兵扣分（防呆：正負皆視為扣分幅度）
    home_injury_adj = -abs(float(inp.home_injury_penalty))
    away_injury_adj = -abs(float(inp.away_injury_penalty))

    # 7. 預測分差（主隊 - 客隊）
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
    predicted_margin = (home_effective - away_effective) + split_adj + momentum_adj + rest_adj
    predicted_spread = -predicted_margin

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

    # 9. Logistic 勝率、EV% 與 1/4 凱利公式
    win_prob = margin_to_win_probability(edge)
    home_ml_prob = margin_to_win_probability(predicted_margin)
    ev_decimal = calculate_ev(win_prob, used_odds)
    ev_percent = ev_decimal * 100.0
    kelly_pct = calculate_fractional_kelly_pct(win_prob, used_odds)

    is_notable = edge > config.EDGE_ALERT_THRESHOLD
    recommendation, signal_level = _build_recommendation(
        is_notable_edge=is_notable,
        ev_percent=ev_percent,
    )

    # 10. 預測總分與大小分 EV%（若有場均得失分）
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
    """直接從 nba_fetcher / database 產生的 game dict 執行全因子分析。"""
    raw = game.get("raw") if isinstance(game.get("raw"), dict) else {}

    eff_home_odds = home_spread_odds if decimal_odds is None else None
    eff_away_odds = away_spread_odds if decimal_odds is None else None
    if decimal_odds is None:
        if eff_home_odds is None:
            eff_home_odds = _optional_float(raw.get("home_spread_odds"))
        if eff_away_odds is None:
            eff_away_odds = _optional_float(raw.get("away_spread_odds"))

    fallback_odds = decimal_odds if decimal_odds is not None else config.DEFAULT_DECIMAL_ODDS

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
            market_total=market_total,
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

    # 傷兵扣分部分影響進攻火力
    injury_total_adj = (home_injury_adj + away_injury_adj) * 0.45
    pred_total = round(home_exp + away_exp + fatigue_pace_adj + injury_total_adj, 1)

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


def _build_recommendation(
    *,
    is_notable_edge: bool,
    ev_percent: float,
) -> tuple[str, str]:
    if is_notable_edge and ev_percent > 0:
        return "值得關注（正期望值）", "positive"
    if is_notable_edge and ev_percent <= 0:
        return "值得關注（盤口有優勢，但賠率偏低 EV ≤ 0）", "warning"
    if ev_percent > 0:
        return "微幅正 EV（Edge 未達 2.0 分）", "warning"
    return "觀望（無正期望值）", "negative"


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
