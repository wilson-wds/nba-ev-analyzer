"""NBA 策略回測與資金曲線引擎（第 26 號工作單）。

功能涵蓋：
1. 歷史賽果與真實收盤賠率同步：從 ESPN 公開 API 抓取近 7/14/30 天已完賽 NBA 賽事，
   透過 summary.pickcenter 擷取真實收盤讓分盤與雙邊小數賠率，並還原「賽前戰績」避免未來資訊洩漏，
   快取於 SQLite `backtest_history` 表供離線重複回測。
2. 完整回測運算：支援固定均注（Flat）與 1/4 凱利（Quarter Kelly）注碼模式，
   精確計算勝率、損益兩平勝率、平均理論 EV%、總報酬率 ROI%、淨損益、
   最大回撤（MDD % / 金額 / 區間）、最長連敗與逐筆資金曲線（實際 vs 理論期望）。
3. 智慧風險警示系統：自動偵測樣本數不足、回撤過大、連敗波動、負 ROI 與模型高估偏差，
   以紅／黃／綠三級白話警示呈現。
4. 單頁 HTML（內嵌向量 SVG 資金曲線）與 CSV 匯出。
"""

from __future__ import annotations

import html
import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Callable

import requests

import config
from database import DatabaseManager, evaluate_actual_outcomes
from engine.predictor import PredictionInput, evaluate_matchup
from scrapers.odds_fetcher import parse_espn_bookmaker_odds

logger = logging.getLogger(__name__)
TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


@dataclass(frozen=True)
class BacktestConfig:
    """回測策略參數。"""

    source: str = "espn_history"        # "espn_history" | "analysis_logs"
    days: int = 14                      # 歷史天數（7 / 14 / 30）
    min_ev_pct: float = 0.0             # 最小理論 EV% 進場門檻
    min_edge: float = 0.0               # 最小盤口 Edge 進場門檻（分）
    staking_mode: str = "flat"          # "flat" | "kelly_quarter"
    initial_bankroll: float = 10000.0   # 起始資金（元）
    flat_stake: float = 200.0           # 均注單筆金額（預設為本金 2%）
    max_kelly_bet_pct: float = 5.0      # 凱利單筆上限 %（風控保護）


@dataclass(frozen=True)
class BacktestTrade:
    """單場回測逐筆明細。"""

    step: int
    game_id: str
    game_date: str
    matchup: str
    odds_provider: str
    market_spread: float
    decimal_odds: float
    predicted_margin: float
    edge: float
    win_probability: float
    ev_percent: float
    kelly_pct: float
    side_label: str
    actual_home_score: int
    actual_away_score: int
    outcome: str                # "win" | "loss" | "push"
    stake: float
    profit: float
    expected_profit: float
    equity_after: float
    peak_equity: float
    drawdown_pct: float


@dataclass(frozen=True)
class BacktestAlert:
    """回測風險警示項目。"""

    level: str      # "danger" | "warning" | "ok"
    title: str
    message: str


@dataclass
class BacktestSummary:
    """完整回測統計結果與資金曲線。"""

    config: BacktestConfig
    total_scanned: int
    total_bets: int
    wins: int
    losses: int
    pushes: int
    win_rate_pct: float | None
    breakeven_win_rate_pct: float | None
    avg_odds: float | None
    avg_ev_pct: float | None
    positive_ev_ratio_pct: float | None
    total_staked: float
    net_profit: float
    expected_total_profit: float
    roi_pct: float | None
    initial_bankroll: float
    final_bankroll: float
    bankroll_return_pct: float
    max_drawdown_pct: float
    max_drawdown_amount: float
    mdd_peak_date: str
    mdd_trough_date: str
    max_losing_streak: int
    current_losing_streak: int
    max_winning_streak: int
    trades: list[BacktestTrade] = field(default_factory=list)
    equity_curve: list[dict[str, Any]] = field(default_factory=list)
    alerts: list[BacktestAlert] = field(default_factory=list)
    data_note: str = ""


# ---------------------------------------------------------------------------
# 1. ESPN 歷史賽果與真實收盤賠率同步器
# ---------------------------------------------------------------------------
def _rollback_record(record_str: str, won: bool) -> str:
    """將已完賽之賽後戰績回扣 1 場，還原為賽前戰績以避免未來資訊洩漏（Lookahead Bias）。"""
    if not record_str or "-" not in record_str:
        return record_str
    parts = record_str.strip().split("-")
    if len(parts) < 2:
        return record_str
    try:
        w = int(parts[0])
        l = int(parts[1])
        if won and w > 0:
            w -= 1
        elif (not won) and l > 0:
            l -= 1
        return f"{w}-{l}"
    except ValueError:
        return record_str


def _rollback_series(series_text: str, winner_abbr: str, loser_abbr: str) -> str:
    """將賽後本季對戰紀錄回扣 1 勝，還原為賽前對戰狀態（避免未來洩漏）。"""
    import re
    txt = (series_text or "").strip()
    if not txt:
        return ""
    m = re.search(r"(\d+)\s*-\s*(\d+)", txt)
    if not m:
        return ""
    n1, n2 = int(m.group(1)), int(m.group(2))
    low = txt.lower()
    if "tied" in low:
        # 賽後平手 n1-n1，表示賽前敗方領先 n1-(n1-1)
        if n1 <= 1:
            return ""
        return f"{loser_abbr} leads series {n1}-{n1 - 1}"
    lead_m = re.match(r"^\s*([A-Za-z]{2,4})\b", txt)
    if not lead_m:
        return ""
    _, lead_std = config.translate_team_name(abbr=lead_m.group(1).upper())
    if lead_std == winner_abbr:
        new_w = max(0, n1 - 1)
        if new_w == 0 and n2 == 0:
            return ""
        if new_w == n2:
            return f"Series tied {new_w}-{n2}"
        if new_w > n2:
            return f"{winner_abbr} leads series {new_w}-{n2}"
        return f"{loser_abbr} leads series {n2}-{new_w}"
    # 敗方原本仍領先
    new_l = max(0, n2 - 1)
    if n1 == 0 and new_l == 0:
        return ""
    return f"{loser_abbr} leads series {n1}-{new_l}"


def _fetch_all_team_season_profiles(sess: requests.Session) -> dict[str, dict[str, Any]]:
    """一次抓取 NBA 30 隊賽季攻防效率、近10場、命中率、三分、罰球、籃板、失誤與節奏指標。"""
    profiles: dict[str, dict[str, Any]] = {}
    team_ids: dict[str, str] = {}
    try:
        r = sess.get(
            config.ESPN_STANDINGS_URL,
            headers=config.REQUEST_HEADERS,
            timeout=config.REQUEST_TIMEOUT,
        )
        r.raise_for_status()
        data = r.json()
        for conf in data.get("children", []) or []:
            for entry in (conf.get("standings") or {}).get("entries") or []:
                team = entry.get("team") or {}
                tid = str(team.get("id", "")).strip()
                _, std_abbr = config.translate_team_name(
                    abbr=str(team.get("abbreviation", "")),
                    en_name=str(team.get("displayName", "")),
                )
                if not std_abbr:
                    continue
                if tid:
                    team_ids[std_abbr] = tid
                info: dict[str, Any] = {}
                for st in entry.get("stats") or []:
                    st_name = str(st.get("name", "")).lower()
                    st_abbr = str(st.get("abbreviation", "")).upper()
                    disp = str(st.get("displayValue", "")).strip()
                    val = st.get("value")
                    if st_abbr == "L10" or "last ten" in st_name:
                        info["last10"] = disp
                    elif st_name == "differential" and val is not None:
                        info["point_diff"] = float(val)
                    elif st_name == "avgpointsfor" and val is not None:
                        info["ppg"] = float(val)
                    elif st_name == "avgpointsagainst" and val is not None:
                        info["opp_ppg"] = float(val)
                    elif st_name == "streak":
                        info["streak"] = disp
                profiles[std_abbr] = info
    except Exception as exc:
        logger.warning("同步 Standings 30 隊資料失敗：%s", exc)

    def _fetch_one_stats(item: tuple[str, str]) -> tuple[str, dict[str, float]]:
        abbr, tid = item
        out: dict[str, float] = {}
        try:
            url = config.ESPN_TEAM_STATS_URL_TMPL.format(team_id=tid)
            r = sess.get(url, headers=config.REQUEST_HEADERS, timeout=config.REQUEST_TIMEOUT)
            r.raise_for_status()
            d = r.json()
            raw_s: dict[str, float] = {}
            cats = ((d.get("results") or {}).get("stats") or {}).get("categories") or []
            if not cats:
                cats = (d.get("splits") or {}).get("categories") or []
            for cat in cats:
                for st in cat.get("stats") or []:
                    nm = str(st.get("name", "")).strip()
                    v = st.get("value")
                    if nm and v is not None:
                        try:
                            raw_s[nm] = float(v)
                        except (TypeError, ValueError):
                            pass
            if "fieldGoalPct" in raw_s:
                out["fg_pct"] = round(raw_s["fieldGoalPct"], 1)
            if "threePointFieldGoalPct" in raw_s:
                out["three_pct"] = round(raw_s["threePointFieldGoalPct"], 1)
            if "freeThrowPct" in raw_s:
                out["ft_pct"] = round(raw_s["freeThrowPct"], 1)
            if "avgRebounds" in raw_s:
                out["avg_reb"] = round(raw_s["avgRebounds"], 1)
            tov = raw_s.get("avgTurnovers") or raw_s.get("avgTotalTurnovers")
            if tov is not None:
                out["avg_tov"] = round(tov, 1)
            fga = raw_s.get("avgFieldGoalsAttempted")
            fta = raw_s.get("avgFreeThrowsAttempted")
            orb = raw_s.get("avgOffensiveRebounds") or 0.0
            if fga is not None and fta is not None and tov is not None:
                out["pace_est"] = round(fga - orb + tov + 0.44 * fta, 1)
        except Exception:
            pass
        return abbr, out

    if team_ids:
        with ThreadPoolExecutor(max_workers=8) as pool:
            for abbr, stats_d in pool.map(_fetch_one_stats, team_ids.items()):
                profiles.setdefault(abbr, {}).update(stats_d)
    return profiles


def sync_nba_historical_games(
    db: DatabaseManager,
    *,
    days: int = 14,
    session: requests.Session | None = None,
    progress_cb: Callable[[str], None] | None = None,
) -> dict[str, int]:
    """同步近 N 天已完賽 NBA 賽事、真實收盤賠率與 18 因素歷史特徵並快取至 SQLite。

    已存在且已含 18 因素特徵與收盤讓分的場次自動略過，加速重複回測。
    """
    sess = session or requests.Session()
    days = max(1, min(45, int(days)))
    existing_rows = db.load_backtest_games(sport="nba", days=days + 3, require_spread=True, limit=1000)
    cached_ids = {
        str(r["game_id"])
        for r in existing_rows
        if isinstance(r.get("extra"), dict) and r["extra"].get("schema_v") == 18
    }

    now_tw = datetime.now(TW_TZ)
    # 往前多抓 3 天用於精確計算 B2B、4天3戰、休兵天數與客隊前一場場館（旅行距離）
    lead_days = 3
    date_list = [
        (now_tw - timedelta(days=offset)).strftime("%Y%m%d")
        for offset in range(days + lead_days, 0, -1)
    ]

    if progress_cb:
        progress_cb(f"正在抓取 ESPN 近 {days} 天歷史賽程與 30 隊 18 因素數據...")

    def _fetch_day_scoreboard(ymd: str) -> tuple[str, list[dict[str, Any]]]:
        try:
            r = sess.get(
                config.ESPN_SCOREBOARD_URL,
                params={"dates": ymd},
                headers=config.REQUEST_HEADERS,
                timeout=config.REQUEST_TIMEOUT,
            )
            r.raise_for_status()
            data = r.json()
            return ymd, list(data.get("events") or [])
        except Exception as exc:
            logger.warning("抓取歷史賽程 %s 失敗：%s", ymd, exc)
            return ymd, []

    day_events: dict[str, list[dict[str, Any]]] = {}
    with ThreadPoolExecutor(max_workers=6) as pool:
        fut_profiles = pool.submit(_fetch_all_team_season_profiles, sess)
        for ymd, evs in pool.map(_fetch_day_scoreboard, date_list):
            day_events[ymd] = evs
        team_profiles = fut_profiles.result()

    # 逐日追蹤每隊出賽紀錄與比賽場館（推算 B2B、4天3戰、休兵天數、跨城旅行距離）
    played_by_date: dict[int, set[str]] = {}
    last_venue_by_team: dict[str, str] = {}
    pending_games: list[dict[str, Any]] = []
    skipped_cached = 0

    for idx, ymd in enumerate(date_list):
        teams_today: set[str] = set()
        venues_today: dict[str, str] = {}

        def _team_fatigue(ab: str) -> tuple[int, bool, bool]:
            p1 = ab in played_by_date.get(idx - 1, set())
            p2 = ab in played_by_date.get(idx - 2, set())
            p3 = ab in played_by_date.get(idx - 3, set())
            rest = 0 if p1 else (1 if p2 else (2 if p3 else 3))
            is_3in4 = (int(p1) + int(p2) + int(p3)) >= 2
            return rest, p1, is_3in4

        for ev in day_events.get(ymd, []):
            comp = (ev.get("competitions") or [{}])[0]
            competitors = comp.get("competitors") or []
            h_c = next((c for c in competitors if c.get("homeAway") == "home"), None)
            a_c = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not h_c or not a_c:
                continue

            h_team_obj = h_c.get("team") or {}
            a_team_obj = a_c.get("team") or {}
            h_zh, h_abbr = config.translate_team_name(
                abbr=str(h_team_obj.get("abbreviation", "")),
                en_name=str(h_team_obj.get("displayName", "")),
                short=False,
            )
            a_zh, a_abbr = config.translate_team_name(
                abbr=str(a_team_obj.get("abbreviation", "")),
                en_name=str(a_team_obj.get("displayName", "")),
                short=False,
            )
            teams_today.add(h_abbr)
            teams_today.add(a_abbr)
            venues_today[h_abbr] = h_abbr
            venues_today[a_abbr] = h_abbr

            # 前 lead_days 天僅作疲勞與旅行場館暖身，不寫入回測區間
            if idx < lead_days:
                continue

            st_state = str(((ev.get("status") or {}).get("type") or {}).get("state", "")).lower()
            if st_state != "post":
                continue

            gid = str(ev.get("id", "")).strip()
            if not gid:
                continue
            if gid in cached_ids:
                skipped_cached += 1
                continue

            try:
                h_sc = int(float(h_c.get("score")))
                a_sc = int(float(a_c.get("score")))
            except (TypeError, ValueError):
                continue

            home_won = h_sc > a_sc
            h_rec = _extract_rec(h_c, "total")
            a_rec = _extract_rec(a_c, "total")
            h_home_rec = _extract_rec(h_c, "home")
            a_away_rec = _extract_rec(a_c, "road")

            # 賽前戰績還原（防未來資訊洩漏）
            h_rec_pre = _rollback_record(h_rec, won=home_won)
            a_rec_pre = _rollback_record(a_rec, won=not home_won)
            h_home_pre = _rollback_record(h_home_rec, won=home_won)
            a_away_pre = _rollback_record(a_away_rec, won=not home_won)

            h_rest, h_b2b, h_3in4 = _team_fatigue(h_abbr)
            a_rest, a_b2b, a_3in4 = _team_fatigue(a_abbr)
            away_prev_venue = last_venue_by_team.get(a_abbr, a_abbr)

            hp = team_profiles.get(h_abbr, {})
            ap = team_profiles.get(a_abbr, {})

            g_date = f"{ymd[:4]}-{ymd[4:6]}-{ymd[6:8]}"
            pending_games.append(
                {
                    "game_id": gid,
                    "game_date": g_date,
                    "sport": "nba",
                    "home_team": h_zh,
                    "home_abbr": h_abbr,
                    "away_team": a_zh,
                    "away_abbr": a_abbr,
                    "home_record": h_rec_pre,
                    "away_record": a_rec_pre,
                    "home_home_record": h_home_pre,
                    "away_away_record": a_away_pre,
                    "home_b2b": h_b2b,
                    "away_b2b": a_b2b,
                    "home_score": h_sc,
                    "away_score": a_sc,
                    "closing_spread": None,
                    "closing_total": None,
                    "home_spread_odds": None,
                    "away_spread_odds": None,
                    "over_odds": None,
                    "under_odds": None,
                    "odds_provider": "",
                    "extra": {
                        "schema_v": 18,
                        "home_rest_days": h_rest,
                        "away_rest_days": a_rest,
                        "home_3in4": h_3in4,
                        "away_3in4": a_3in4,
                        "away_prev_venue_abbr": away_prev_venue,
                        "home_last10": hp.get("last10", ""),
                        "away_last10": ap.get("last10", ""),
                        "home_point_diff": hp.get("point_diff"),
                        "away_point_diff": ap.get("point_diff"),
                        "home_ppg": hp.get("ppg"),
                        "away_ppg": ap.get("ppg"),
                        "home_opp_ppg": hp.get("opp_ppg"),
                        "away_opp_ppg": ap.get("opp_ppg"),
                        "home_fg_pct": hp.get("fg_pct"),
                        "away_fg_pct": ap.get("fg_pct"),
                        "home_3p_pct": hp.get("three_pct"),
                        "away_3p_pct": ap.get("three_pct"),
                        "home_ft_pct": hp.get("ft_pct"),
                        "away_ft_pct": ap.get("ft_pct"),
                        "home_reb": hp.get("avg_reb"),
                        "away_reb": ap.get("avg_reb"),
                        "home_tov": hp.get("avg_tov"),
                        "away_tov": ap.get("avg_tov"),
                        "home_pace": hp.get("pace_est"),
                        "away_pace": ap.get("pace_est"),
                        "open_spread": None,
                        "officials": [],
                        "season_series": "",
                        "home_rotation_out": 0,
                        "away_rotation_out": 0,
                    },
                }
            )
        played_by_date[idx] = teams_today
        last_venue_by_team.update(venues_today)

    if progress_cb:
        progress_cb(f"找到 {len(pending_games)} 場新完賽場次，正在擷取收盤盤口移動、裁判組、對戰與輪替缺陣（已快取 {skipped_cached} 場）...")

    def _enrich_closing_odds(rec: dict[str, Any]) -> dict[str, Any]:
        try:
            r = sess.get(
                config.ESPN_SUMMARY_URL,
                params={"event": rec["game_id"]},
                headers=config.REQUEST_HEADERS,
                timeout=config.REQUEST_TIMEOUT,
            )
            r.raise_for_status()
            sd = r.json()
            ex = rec.setdefault("extra", {})

            # 1. 收盤盤口＋開盤盤口（盤口移動）
            books = parse_espn_bookmaker_odds(sd.get("pickcenter") or [])
            if books:
                b0 = books[0]
                rec["closing_spread"] = b0.get("home_spread")
                rec["closing_total"] = b0.get("over_under")
                rec["home_spread_odds"] = b0.get("home_spread_odds")
                rec["away_spread_odds"] = b0.get("away_spread_odds")
                rec["over_odds"] = b0.get("over_odds")
                rec["under_odds"] = b0.get("under_odds")
                rec["odds_provider"] = str(b0.get("bookmaker") or "ESPN/DraftKings")
                if b0.get("open_spread") is not None:
                    ex["open_spread"] = b0.get("open_spread")

            # 2. 執法裁判組
            officials_raw = (sd.get("gameInfo") or {}).get("officials") or []
            ex["officials"] = [
                str(o.get("fullName") or o.get("displayName") or "").strip()
                for o in officials_raw
                if isinstance(o, dict) and str(o.get("fullName") or o.get("displayName") or "").strip()
            ]

            # 3. 本季歷史對戰紀錄（還原為賽前狀態防洩漏）
            series_list = sd.get("seasonseries") or []
            if isinstance(series_list, list) and series_list:
                s0 = series_list[0] or {}
                raw_series = str(s0.get("summary") or s0.get("seriesScore") or "").strip()
                h_won = int(rec["home_score"]) > int(rec["away_score"])
                winner = rec["home_abbr"] if h_won else rec["away_abbr"]
                loser = rec["away_abbr"] if h_won else rec["home_abbr"]
                ex["season_series"] = _rollback_series(raw_series, winner, loser)

            # 4. 歷史傷病與輪替缺陣人數（排除純教練決定 Coach's Decision）
            for tb in (sd.get("boxscore") or {}).get("players") or []:
                t_obj = tb.get("team") or {}
                _, std_ab = config.translate_team_name(
                    abbr=str(t_obj.get("abbreviation", "")),
                    en_name=str(t_obj.get("displayName", "")),
                )
                dnp_cnt = 0
                for grp in tb.get("statistics") or []:
                    for ath in grp.get("athletes") or []:
                        if ath.get("didNotPlay"):
                            reason = str(ath.get("reason") or "").lower()
                            if "coach" not in reason:
                                dnp_cnt += 1
                if std_ab == rec["home_abbr"]:
                    ex["home_rotation_out"] = min(6, dnp_cnt)
                elif std_ab == rec["away_abbr"]:
                    ex["away_rotation_out"] = min(6, dnp_cnt)
        except Exception as exc:
            logger.debug("擷取歷史 18 因素與收盤賠率失敗 (%s): %s", rec["game_id"], exc)
        return rec

    enriched: list[dict[str, Any]] = []
    if pending_games:
        with ThreadPoolExecutor(max_workers=6) as pool:
            enriched = list(pool.map(_enrich_closing_odds, pending_games))

    saved = db.save_backtest_games(enriched)
    with_odds = sum(1 for r in enriched if r.get("closing_spread") is not None)
    return {
        "fetched_new": len(pending_games),
        "saved": saved,
        "with_closing_odds": with_odds,
        "skipped_cached": skipped_cached,
    }


def _extract_rec(comp_team: dict[str, Any], rec_type: str) -> str:
    for r in comp_team.get("records") or []:
        t = str(r.get("type", "")).lower()
        n = str(r.get("name", "")).lower()
        if t == rec_type or n == rec_type:
            return str(r.get("summary", "")).strip()
    return ""


# ---------------------------------------------------------------------------
# 2. 核心回測運算（勝率、EV、ROI、最大回撤、資金曲線、風險警示）
# ---------------------------------------------------------------------------
def run_backtest_from_db(
    db: DatabaseManager,
    cfg: BacktestConfig,
) -> BacktestSummary:
    """依據設定從 SQLite 讀取歷史完賽資料或已結算分析紀錄執行回測。"""
    if cfg.source == "analysis_logs":
        logs = db.get_analysis_logs(sport="nba", outcome_filter="settled", limit=1000)
        # 依時間由舊到新排列
        logs_asc = list(reversed(logs))
        return run_backtest_on_analysis_logs(logs_asc, cfg)

    rows = db.load_backtest_games(sport="nba", days=cfg.days, require_spread=True, limit=1000)
    return run_backtest_on_historical_games(rows, cfg)


def run_backtest_on_historical_games(
    games: list[dict[str, Any]],
    cfg: BacktestConfig,
) -> BacktestSummary:
    """針對歷史完賽＋收盤賠率清單執行全因子模型回測。"""
    candidates: list[dict[str, Any]] = []

    for g in games:
        sp = g.get("closing_spread")
        h_sc = g.get("home_score")
        a_sc = g.get("away_score")
        if sp is None or h_sc is None or a_sc is None:
            continue

        home_short = config.translate_team_name(abbr=str(g.get("home_abbr", "")), short=True)[0]
        away_short = config.translate_team_name(abbr=str(g.get("away_abbr", "")), short=True)[0]
        h_odds = g.get("home_spread_odds")
        a_odds = g.get("away_spread_odds")
        ex = g.get("extra") if isinstance(g.get("extra"), dict) else {}
        h_rot = int(ex.get("home_rotation_out") or 0)
        a_rot = int(ex.get("away_rotation_out") or 0)
        raw_offs = ex.get("officials") or ()
        offs_tuple = tuple(str(x) for x in raw_offs if str(x).strip()) if isinstance(raw_offs, (list, tuple)) else ()

        try:
            pred = evaluate_matchup(
                PredictionInput(
                    home_abbr=str(g.get("home_abbr", "")),
                    away_abbr=str(g.get("away_abbr", "")),
                    home_label=home_short,
                    away_label=away_short,
                    home_record=str(g.get("home_record", "")),
                    away_record=str(g.get("away_record", "")),
                    home_home_record=str(g.get("home_home_record", "")),
                    away_away_record=str(g.get("away_away_record", "")),
                    home_last10=str(ex.get("home_last10") or ""),
                    away_last10=str(ex.get("away_last10") or ""),
                    home_point_diff=ex.get("home_point_diff"),
                    away_point_diff=ex.get("away_point_diff"),
                    home_ppg=ex.get("home_ppg"),
                    away_ppg=ex.get("away_ppg"),
                    home_opp_ppg=ex.get("home_opp_ppg"),
                    away_opp_ppg=ex.get("away_opp_ppg"),
                    home_b2b=bool(g.get("home_b2b")),
                    away_b2b=bool(g.get("away_b2b")),
                    home_3in4=bool(ex.get("home_3in4", False)),
                    away_3in4=bool(ex.get("away_3in4", False)),
                    home_rest_days=ex.get("home_rest_days"),
                    away_rest_days=ex.get("away_rest_days"),
                    home_injury_penalty=round(min(3.0, h_rot * 0.45), 2) if h_rot > 0 else 0.0,
                    away_injury_penalty=round(min(3.0, a_rot * 0.45), 2) if a_rot > 0 else 0.0,
                    home_rotation_out=h_rot,
                    away_rotation_out=a_rot,
                    open_spread=ex.get("open_spread"),
                    officials=offs_tuple,
                    home_pace=ex.get("home_pace"),
                    away_pace=ex.get("away_pace"),
                    home_fg_pct=ex.get("home_fg_pct"),
                    away_fg_pct=ex.get("away_fg_pct"),
                    home_3p_pct=ex.get("home_3p_pct"),
                    away_3p_pct=ex.get("away_3p_pct"),
                    home_ft_pct=ex.get("home_ft_pct"),
                    away_ft_pct=ex.get("away_ft_pct"),
                    home_reb=ex.get("home_reb"),
                    away_reb=ex.get("away_reb"),
                    home_tov=ex.get("home_tov"),
                    away_tov=ex.get("away_tov"),
                    season_series=str(ex.get("season_series") or ""),
                    away_prev_venue_abbr=str(ex.get("away_prev_venue_abbr") or ""),
                    market_spread=float(sp),
                    market_total=float(g["closing_total"]) if g.get("closing_total") is not None else None,
                    decimal_odds=config.DEFAULT_DECIMAL_ODDS,
                    home_spread_odds=float(h_odds) if h_odds and float(h_odds) > 1.0 else None,
                    away_spread_odds=float(a_odds) if a_odds and float(a_odds) > 1.0 else None,
                    bet_side="auto",
                    odds_source=str(g.get("odds_provider") or "歷史收盤盤"),
                )
            )
        except ValueError:
            continue

        if pred.ev_percent < cfg.min_ev_pct or pred.edge < cfg.min_edge:
            continue

        sp_outcome, _ = evaluate_actual_outcomes(
            actual_home_score=int(h_sc),
            actual_away_score=int(a_sc),
            market_spread=float(sp),
            evaluated_side=pred.evaluated_side,
        )

        candidates.append(
            {
                "game_id": str(g.get("game_id", "")),
                "game_date": str(g.get("game_date", "")),
                "matchup": f"{away_short} @ {home_short}",
                "odds_provider": pred.odds_source,
                "market_spread": pred.market_spread,
                "decimal_odds": pred.decimal_odds,
                "predicted_margin": pred.predicted_margin,
                "edge": pred.edge,
                "win_probability": pred.win_probability,
                "ev_percent": pred.ev_percent,
                "kelly_pct": pred.kelly_fraction_pct,
                "side_label": pred.evaluated_side_label,
                "actual_home_score": int(h_sc),
                "actual_away_score": int(a_sc),
                "outcome": sp_outcome,
            }
        )

    note = (
        f"資料來源：ESPN 近 {cfg.days} 天真實完賽比分與收盤賠率"
        f"｜18 因素全模型（傷兵/休息/主客/裁判/盤口移動/輪替/節奏/命中率/三分/失誤/籃板/罰球/對戰/攻防效率/近10場/B2B/旅行距離/海拔）"
    )
    return _simulate_equity_and_stats(
        candidates=candidates,
        total_scanned=len(games),
        cfg=cfg,
        data_note=note,
    )


def run_backtest_on_analysis_logs(
    logs: list[dict[str, Any]],
    cfg: BacktestConfig,
) -> BacktestSummary:
    """針對本機已結算之 analysis_logs 執行回測與資金曲線分析。"""
    candidates: list[dict[str, Any]] = []
    for item in logs:
        out = str(item.get("spread_outcome") or "").lower()
        if out not in ("win", "loss", "push"):
            continue
        ev = float(item.get("ev_percent") or 0.0)
        edge = float(item.get("edge") or 0.0)
        if ev < cfg.min_ev_pct or edge < cfg.min_edge:
            continue
        odds = float(item.get("decimal_odds") or config.DEFAULT_DECIMAL_ODDS)
        if odds <= 1.0:
            odds = config.DEFAULT_DECIMAL_ODDS
        candidates.append(
            {
                "game_id": str(item.get("game_id") or ""),
                "game_date": str(item.get("game_date") or str(item.get("created_at") or "")[:10]),
                "matchup": str(item.get("matchup") or ""),
                "odds_provider": str(item.get("odds_source") or "紀錄盤口"),
                "market_spread": float(item.get("market_spread") or 0.0),
                "decimal_odds": odds,
                "predicted_margin": float(item.get("predicted_margin") or 0.0),
                "edge": edge,
                "win_probability": float(item.get("win_probability") or 0.5),
                "ev_percent": ev,
                "kelly_pct": float(item.get("kelly_fraction_pct") or 0.0),
                "side_label": str(item.get("evaluated_side_label") or ""),
                "actual_home_score": int(item.get("actual_home_score") or 0),
                "actual_away_score": int(item.get("actual_away_score") or 0),
                "outcome": out,
            }
        )

    note = "資料來源：本機已存檔並完成對獎之歷史分析紀錄（analysis_logs）"
    return _simulate_equity_and_stats(
        candidates=candidates,
        total_scanned=len(logs),
        cfg=cfg,
        data_note=note,
    )


def _simulate_equity_and_stats(
    *,
    candidates: list[dict[str, Any]],
    total_scanned: int,
    cfg: BacktestConfig,
    data_note: str,
) -> BacktestSummary:
    initial = max(100.0, float(cfg.initial_bankroll))
    flat_stake = max(10.0, float(cfg.flat_stake))

    equity = initial
    expected_equity = initial
    peak_equity = initial
    peak_date = "起始"

    max_dd_pct = 0.0
    max_dd_amt = 0.0
    mdd_peak_date = "起始"
    mdd_trough_date = "起始"

    wins = losses = pushes = 0
    total_staked = 0.0
    net_profit = 0.0
    expected_total_profit = 0.0
    odds_list: list[float] = []
    ev_list: list[float] = []
    pos_ev_count = 0

    cur_loss_streak = 0
    max_loss_streak = 0
    cur_win_streak = 0
    max_win_streak = 0

    trades: list[BacktestTrade] = []
    curve: list[dict[str, Any]] = [
        {
            "step": 0,
            "date": "起始",
            "label": "起始本金",
            "equity": round(initial, 2),
            "expected_equity": round(initial, 2),
            "peak_equity": round(initial, 2),
            "drawdown_pct": 0.0,
            "profit": 0.0,
            "outcome": "start",
        }
    ]

    for idx, c in enumerate(candidates, start=1):
        odds = float(c["decimal_odds"])
        ev_pct = float(c["ev_percent"])
        kelly_pct = float(c["kelly_pct"])
        outcome = str(c["outcome"])

        if cfg.staking_mode == "kelly_quarter":
            if kelly_pct > 0 and equity > 0:
                bet_pct = min(kelly_pct, cfg.max_kelly_bet_pct) / 100.0
                stake = max(10.0, round(equity * bet_pct, 2))
            else:
                # 凱利模式遇非正 EV（例如使用者把門檻調負）仍以極小 1% 觀察注模擬或跳過
                stake = max(10.0, round(equity * 0.01, 2)) if equity > 0 else 0.0
        else:
            stake = min(flat_stake, equity) if equity > 0 else 0.0

        if stake <= 0:
            break

        exp_profit = stake * (ev_pct / 100.0)
        if outcome == "win":
            profit = stake * (odds - 1.0)
            wins += 1
            total_staked += stake
            cur_win_streak += 1
            cur_loss_streak = 0
            max_win_streak = max(max_win_streak, cur_win_streak)
        elif outcome == "loss":
            profit = -stake
            losses += 1
            total_staked += stake
            cur_loss_streak += 1
            cur_win_streak = 0
            max_loss_streak = max(max_loss_streak, cur_loss_streak)
        else:
            profit = 0.0
            pushes += 1

        equity = max(0.0, equity + profit)
        expected_equity += exp_profit
        net_profit += profit
        expected_total_profit += exp_profit
        odds_list.append(odds)
        ev_list.append(ev_pct)
        if ev_pct > 0:
            pos_ev_count += 1

        if equity >= peak_equity:
            peak_equity = equity
            peak_date = str(c["game_date"] or f"#{idx}")

        dd_amt = max(0.0, peak_equity - equity)
        dd_pct = (dd_amt / peak_equity * 100.0) if peak_equity > 0 else 0.0
        if dd_pct > max_dd_pct:
            max_dd_pct = dd_pct
            max_dd_amt = dd_amt
            mdd_peak_date = peak_date
            mdd_trough_date = str(c["game_date"] or f"#{idx}")

        trade = BacktestTrade(
            step=idx,
            game_id=str(c["game_id"]),
            game_date=str(c["game_date"]),
            matchup=str(c["matchup"]),
            odds_provider=str(c["odds_provider"]),
            market_spread=round(float(c["market_spread"]), 2),
            decimal_odds=round(odds, 3),
            predicted_margin=round(float(c["predicted_margin"]), 2),
            edge=round(float(c["edge"]), 2),
            win_probability=round(float(c["win_probability"]), 4),
            ev_percent=round(ev_pct, 2),
            kelly_pct=round(kelly_pct, 2),
            side_label=str(c["side_label"]),
            actual_home_score=int(c["actual_home_score"]),
            actual_away_score=int(c["actual_away_score"]),
            outcome=outcome,
            stake=round(stake, 2),
            profit=round(profit, 2),
            expected_profit=round(exp_profit, 2),
            equity_after=round(equity, 2),
            peak_equity=round(peak_equity, 2),
            drawdown_pct=round(dd_pct, 2),
        )
        trades.append(trade)
        curve.append(
            {
                "step": idx,
                "date": trade.game_date,
                "label": f"{trade.game_date} {trade.matchup} ({trade.side_label})",
                "equity": trade.equity_after,
                "expected_equity": round(expected_equity, 2),
                "peak_equity": trade.peak_equity,
                "drawdown_pct": trade.drawdown_pct,
                "profit": trade.profit,
                "outcome": outcome,
            }
        )

    total_bets = len(trades)
    decided = wins + losses
    win_rate = (wins / decided * 100.0) if decided > 0 else None
    avg_odds = (sum(odds_list) / len(odds_list)) if odds_list else None
    breakeven_wr = (100.0 / avg_odds) if (avg_odds and avg_odds > 1.0) else None
    avg_ev = (sum(ev_list) / len(ev_list)) if ev_list else None
    pos_ev_ratio = (pos_ev_count / total_bets * 100.0) if total_bets > 0 else None
    roi_pct = (net_profit / total_staked * 100.0) if total_staked > 0 else None
    bankroll_ret = ((equity - initial) / initial * 100.0) if initial > 0 else 0.0

    summary = BacktestSummary(
        config=cfg,
        total_scanned=total_scanned,
        total_bets=total_bets,
        wins=wins,
        losses=losses,
        pushes=pushes,
        win_rate_pct=round(win_rate, 1) if win_rate is not None else None,
        breakeven_win_rate_pct=round(breakeven_wr, 1) if breakeven_wr is not None else None,
        avg_odds=round(avg_odds, 3) if avg_odds is not None else None,
        avg_ev_pct=round(avg_ev, 2) if avg_ev is not None else None,
        positive_ev_ratio_pct=round(pos_ev_ratio, 1) if pos_ev_ratio is not None else None,
        total_staked=round(total_staked, 2),
        net_profit=round(net_profit, 2),
        expected_total_profit=round(expected_total_profit, 2),
        roi_pct=round(roi_pct, 2) if roi_pct is not None else None,
        initial_bankroll=round(initial, 2),
        final_bankroll=round(equity, 2),
        bankroll_return_pct=round(bankroll_ret, 2),
        max_drawdown_pct=round(max_dd_pct, 2),
        max_drawdown_amount=round(max_dd_amt, 2),
        mdd_peak_date=mdd_peak_date,
        mdd_trough_date=mdd_trough_date,
        max_losing_streak=max_loss_streak,
        current_losing_streak=cur_loss_streak,
        max_winning_streak=max_win_streak,
        trades=trades,
        equity_curve=curve,
        data_note=data_note,
    )
    summary.alerts = build_risk_alerts(summary)
    return summary


# ---------------------------------------------------------------------------
# 3. 智慧風險警示系統（白話易懂、紅/黃/綠分級）
# ---------------------------------------------------------------------------
def build_risk_alerts(s: BacktestSummary) -> list[BacktestAlert]:
    """依回測結果自動產出資金風控與模型健康警示。"""
    alerts: list[BacktestAlert] = []

    if s.total_bets == 0:
        return [
            BacktestAlert(
                level="warning",
                title="尚無符合篩選條件的歷史回測場次",
                message="請先點擊「同步歷史賽果與賠率」，或放寬最小 EV%／Edge 進場門檻後重新回測。",
            )
        ]

    # 1. 最大回撤警示（MDD = 資金從最高點跌落的最大幅度）
    if s.max_drawdown_pct >= 20.0:
        alerts.append(
            BacktestAlert(
                level="danger",
                title=f"高風險警示：最大回撤達 -{s.max_drawdown_pct:.1f}%（-${s.max_drawdown_amount:,.0f}）",
                message=f"資金在 {s.mdd_peak_date} → {s.mdd_trough_date} 區間跌幅超過 20%，建議調降單注金額或拉高 EV%／Edge 進場門檻。",
            )
        )
    elif s.max_drawdown_pct >= 10.0:
        alerts.append(
            BacktestAlert(
                level="warning",
                title=f"回撤注意：最大回撤 -{s.max_drawdown_pct:.1f}%（-${s.max_drawdown_amount:,.0f}）",
                message=f"波動區間 {s.mdd_peak_date} → {s.mdd_trough_date} 達 10% 以上，實戰建議維持保守單注（本金 1%～2%）。",
            )
        )

    # 2. 連敗警示
    if s.max_losing_streak >= 5 or s.current_losing_streak >= 3:
        alerts.append(
            BacktestAlert(
                level="danger" if s.max_losing_streak >= 6 or s.current_losing_streak >= 4 else "warning",
                title=f"連敗波動警示：最長連敗 {s.max_losing_streak} 場（目前連敗 {s.current_losing_streak} 場）",
                message="短期連敗屬於機率常態，務必嚴守固定注碼或 1/4 凱利，切忌加倍凹單。",
            )
        )

    # 3. 負 ROI 與兩平勝率警示
    if s.roi_pct is not None and s.roi_pct < 0.0:
        be_txt = f"（此平均賠率兩平勝率需 {s.breakeven_win_rate_pct:.1f}%）" if s.breakeven_win_rate_pct else ""
        alerts.append(
            BacktestAlert(
                level="danger",
                title=f"負報酬警示：區間總 ROI 為 {s.roi_pct:+.2f}%",
                message=f"目前篩選條件下實際報酬為負{be_txt}，建議提高最小 Edge（例如 >= 2.0 分）或最小 EV% 再測試。",
            )
        )

    # 4. 模型理論 EV 與實際 ROI 校準落差警示
    if (
        s.total_bets >= 10
        and s.avg_ev_pct is not None
        and s.roi_pct is not None
        and (s.avg_ev_pct - s.roi_pct) >= 8.0
    ):
        alerts.append(
            BacktestAlert(
                level="warning",
                title=f"模型校準偏差提醒：理論 EV {s.avg_ev_pct:+.2f}% vs 實際 ROI {s.roi_pct:+.2f}%",
                message="實際報酬明顯低於模型估算期望值，可能因歷史賽程未包含臨場主力傷兵資訊，實戰請務必搭配傷兵扣分微調。",
            )
        )

    # 5. 樣本數不足提醒
    if s.total_bets < 20:
        alerts.append(
            BacktestAlert(
                level="warning",
                title=f"樣本數偏少提醒（目前僅 {s.total_bets} 場）",
                message="小於 20 場的勝率與 ROI 容易受單一賽事運氣影響，建議同步 30 天資料驗證長期穩定性。",
            )
        )

    # 6. 若全部健康，顯示綠燈摘要
    if not any(a.level == "danger" for a in alerts) and (s.roi_pct is not None and s.roi_pct > 0):
        alerts.insert(
            0,
            BacktestAlert(
                level="ok",
                title=f"策略表現穩健：ROI {s.roi_pct:+.2f}% ｜ 最大回撤 -{s.max_drawdown_pct:.1f}%",
                message="區間內呈現正報酬且最大回撤仍在可控範圍；歷史回測僅供模型驗證，不保證未來績效。",
            ),
        )

    return alerts


# ---------------------------------------------------------------------------
# 4. 獨立單頁 HTML 回測報表（內嵌向量 SVG 資金曲線，可直接列印或交付檢閱）
# ---------------------------------------------------------------------------
def build_backtest_svg_chart(summary: BacktestSummary, *, width: int = 860, height: int = 260) -> str:
    """產出不依賴任何外部套件的高對比向量 SVG 資金曲線（實際資金 vs 理論期望線）。"""
    pts = summary.equity_curve
    if len(pts) < 2:
        return (
            f'<svg width="{width}" height="{height}" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg">'
            f'<rect width="100%" height="100%" fill="#161616" rx="10"/>'
            f'<text x="50%" y="50%" fill="#9CA3AF" text-anchor="middle" font-size="14">尚無足夠回測場次繪製資金曲線</text>'
            f"</svg>"
        )

    pad_l, pad_r, pad_t, pad_b = 68, 22, 24, 34
    plot_w = width - pad_l - pad_r
    plot_h = height - pad_t - pad_b

    all_vals = [p["equity"] for p in pts] + [p["expected_equity"] for p in pts] + [summary.initial_bankroll]
    y_min = min(all_vals)
    y_max = max(all_vals)
    span = max(y_max - y_min, summary.initial_bankroll * 0.05, 100.0)
    y_min -= span * 0.08
    y_max += span * 0.08

    n = len(pts) - 1

    def sx(step: int) -> float:
        return pad_l + (step / max(1, n)) * plot_w

    def sy(val: float) -> float:
        return pad_t + (1.0 - (val - y_min) / max(1e-6, (y_max - y_min))) * plot_h

    # 水平格線
    grid_lines: list[str] = []
    for i in range(5):
        frac = i / 4.0
        gv = y_min + frac * (y_max - y_min)
        gy = sy(gv)
        grid_lines.append(
            f'<line x1="{pad_l}" y1="{gy:.1f}" x2="{width - pad_r}" y2="{gy:.1f}" stroke="#2B2B2B" stroke-width="1"/>'
            f'<text x="{pad_l - 8}" y="{gy + 4:.1f}" fill="#9CA3AF" font-size="11" text-anchor="end">${gv:,.0f}</text>'
        )

    # 起始本金基準線
    base_y = sy(summary.initial_bankroll)
    base_line = (
        f'<line x1="{pad_l}" y1="{base_y:.1f}" x2="{width - pad_r}" y2="{base_y:.1f}" '
        f'stroke="#6B7280" stroke-width="1.2" stroke-dasharray="5,4"/>'
    )

    # 理論期望曲線（淡藍虛線）
    exp_coords = " ".join(f"{sx(p['step']):.1f},{sy(p['expected_equity']):.1f}" for p in pts)
    exp_poly = f'<polyline fill="none" stroke="#60A5FA" stroke-width="1.8" stroke-dasharray="6,4" points="{exp_coords}"/>'

    # 實際資金曲線（正報酬亮綠／負報酬亮紅，並加底色漸層面積）
    line_col = "#22C55E" if summary.final_bankroll >= summary.initial_bankroll else "#EF4444"
    act_coords = " ".join(f"{sx(p['step']):.1f},{sy(p['equity']):.1f}" for p in pts)
    area_coords = f"{sx(0):.1f},{pad_t + plot_h:.1f} {act_coords} {sx(n):.1f},{pad_t + plot_h:.1f}"
    area_fill = "rgba(34,197,94,0.14)" if summary.final_bankroll >= summary.initial_bankroll else "rgba(239,68,68,0.14)"
    act_poly = (
        f'<polygon fill="{area_fill}" points="{area_coords}"/>'
        f'<polyline fill="none" stroke="{line_col}" stroke-width="2.6" points="{act_coords}"/>'
    )

    # 節點圓點
    dots: list[str] = []
    for p in pts[1:]:
        dc = "#22C55E" if p["outcome"] == "win" else ("#EF4444" if p["outcome"] == "loss" else "#F59E0B")
        dots.append(
            f'<circle cx="{sx(p["step"]):.1f}" cy="{sy(p["equity"]):.1f}" r="3.2" fill="{dc}" stroke="#121212" stroke-width="1">'
            f'<title>{html.escape(p["label"])} | 損益 {p["profit"]:+,.0f} | 資金 ${p["equity"]:,.0f} | 回撤 -{p["drawdown_pct"]:.1f}%</title></circle>'
        )

    # X 軸起迄標示
    first_lbl = html.escape(str(pts[1]["date"]))
    last_lbl = html.escape(str(pts[-1]["date"]))
    x_labels = (
        f'<text x="{pad_l}" y="{height - 10}" fill="#9CA3AF" font-size="11">起點 ({first_lbl})</text>'
        f'<text x="{width - pad_r}" y="{height - 10}" fill="#9CA3AF" font-size="11" text-anchor="end">共 {n} 場 ({last_lbl})</text>'
        f'<text x="{pad_l + 8}" y="{pad_t + 12}" fill="{line_col}" font-size="11" font-weight="bold">━ 實際資金曲線 (${summary.final_bankroll:,.0f})</text>'
        f'<text x="{pad_l + 220}" y="{pad_t + 12}" fill="#60A5FA" font-size="11">┄ 理論 EV 期望線 (${pts[-1]["expected_equity"]:,.0f})</text>'
    )

    return (
        f'<svg width="100%" viewBox="0 0 {width} {height}" xmlns="http://www.w3.org/2000/svg" '
        f'style="background:#161616;border-radius:10px;border:1px solid #333;">'
        + "".join(grid_lines)
        + base_line
        + exp_poly
        + act_poly
        + "".join(dots)
        + x_labels
        + "</svg>"
    )


def build_backtest_html_report(summary: BacktestSummary) -> str:
    """產出獨立單頁 HTML 回測報告（含 KPI、SVG 資金曲線、風險警示與逐場歷史賠率賽果表）。"""
    svg = build_backtest_svg_chart(summary)
    wr = f"{summary.win_rate_pct:.1f}%" if summary.win_rate_pct is not None else "--"
    ev = f"{summary.avg_ev_pct:+.2f}%" if summary.avg_ev_pct is not None else "--"
    roi = f"{summary.roi_pct:+.2f}%" if summary.roi_pct is not None else "--"
    stake_zh = "固定均注" if summary.config.staking_mode == "flat" else "1/4 凱利複利"

    alert_html = "".join(
        f'<div class="alert {a.level}"><b>{html.escape(a.title)}</b><br/>{html.escape(a.message)}</div>'
        for a in summary.alerts
    )

    rows_html = []
    for t in summary.trades:
        badge = {"win": '<span class="win">過盤</span>', "loss": '<span class="loss">未過</span>'}.get(
            t.outcome, '<span class="push">走水</span>'
        )
        rows_html.append(
            f"<tr>"
            f"<td>{t.step}</td><td>{html.escape(t.game_date)}</td><td>{html.escape(t.matchup)}</td>"
            f"<td>{html.escape(t.side_label)}</td><td>{t.decimal_odds:.2f}</td>"
            f"<td>{t.edge:+.2f}</td><td>{t.ev_percent:+.2f}%</td>"
            f"<td>主{t.actual_home_score}:客{t.actual_away_score}</td><td>{badge}</td>"
            f"<td class=\"{'pos' if t.profit > 0 else ('neg' if t.profit < 0 else '')}\">{t.profit:+,.0f}</td>"
            f"<td>${t.equity_after:,.0f}</td><td>-{t.drawdown_pct:.1f}%</td>"
            f"</tr>"
        )

    now_str = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M")
    return f"""<!DOCTYPE html>
<html lang="zh-Hant">
<head>
<meta charset="UTF-8" />
<title>NBA 策略回測與資金曲線報告</title>
<style>
  body {{ background:#121212; color:#fff; font-family:"Microsoft JhengHei",sans-serif; margin:0; padding:24px; }}
  .wrap {{ max-width:1040px; margin:0 auto; }}
  h1 {{ color:#FACC15; margin:0 0 6px; font-size:22px; }}
  .sub {{ color:#9CA3AF; font-size:12px; margin-bottom:16px; }}
  .kpis {{ display:grid; grid-template-columns:repeat(6,1fr); gap:10px; margin-bottom:16px; }}
  .kpi {{ background:#1e1e1e; border:1px solid #333; border-radius:10px; padding:12px; }}
  .kpi .l {{ color:#9CA3AF; font-size:11px; }}
  .kpi .v {{ font-size:20px; font-weight:800; color:#FACC15; margin:4px 0; }}
  .kpi .s {{ font-size:11px; color:#D4D4D8; }}
  .alert {{ padding:10px 14px; border-radius:8px; margin-bottom:8px; font-size:12px; line-height:1.5; }}
  .alert.danger {{ background:#3b1616; border:1px solid #ef4444; color:#fecaca; }}
  .alert.warning {{ background:#382b12; border:1px solid #f59e0b; color:#fde68a; }}
  .alert.ok {{ background:#142e1d; border:1px solid #22c55e; color:#bbf7d0; }}
  table {{ width:100%; border-collapse:collapse; margin-top:14px; font-size:12px; background:#1a1a1a; }}
  th, td {{ border-bottom:1px solid #2d2d2d; padding:7px 6px; text-align:center; }}
  th {{ color:#FACC15; background:#222; }}
  .win {{ color:#22C55E; font-weight:800; }}
  .loss {{ color:#EF4444; font-weight:800; }}
  .push {{ color:#F59E0B; font-weight:800; }}
  .pos {{ color:#22C55E; font-weight:700; }}
  .neg {{ color:#EF4444; font-weight:700; }}
</style>
</head>
<body>
<div class="wrap">
  <h1>NBA 策略回測與資金曲線報告</h1>
  <div class="sub">{html.escape(summary.data_note)} ｜ 注碼：{stake_zh} ｜ 門檻：EV ≥ {summary.config.min_ev_pct:+.1f}%、Edge ≥ {summary.config.min_edge:.1f} 分 ｜ 產出：{now_str}</div>
  <div class="kpis">
    <div class="kpi"><div class="l">進場 / 掃描場次</div><div class="v">{summary.total_bets} 場</div><div class="s">共掃描 {summary.total_scanned} 場</div></div>
    <div class="kpi"><div class="l">過盤勝率</div><div class="v">{wr}</div><div class="s">{summary.wins}勝 {summary.losses}負 {summary.pushes}走</div></div>
    <div class="kpi"><div class="l">平均理論 EV%</div><div class="v">{ev}</div><div class="s">平均賠率 {summary.avg_odds or '--'}</div></div>
    <div class="kpi"><div class="l">總報酬率 ROI</div><div class="v" style="color:{'#22C55E' if (summary.roi_pct or 0) >= 0 else '#EF4444'}">{roi}</div><div class="s">淨損益 {summary.net_profit:+,.0f}</div></div>
    <div class="kpi"><div class="l">最大回撤 MDD</div><div class="v" style="color:{'#EF4444' if summary.max_drawdown_pct >= 20 else '#FACC15'}">-{summary.max_drawdown_pct:.1f}%</div><div class="s">-${summary.max_drawdown_amount:,.0f}</div></div>
    <div class="kpi"><div class="l">期末資金</div><div class="v">${summary.final_bankroll:,.0f}</div><div class="s">最長連敗 {summary.max_losing_streak} 場</div></div>
  </div>
  {svg}
  <div style="margin-top:14px;">{alert_html}</div>
  <table>
    <thead><tr><th>#</th><th>日期</th><th>對戰</th><th>方向與盤口</th><th>收盤賠率</th><th>Edge</th><th>理論EV</th><th>實際比分</th><th>判定</th><th>損益</th><th>累計資金</th><th>回撤</th></tr></thead>
    <tbody>{''.join(rows_html)}</tbody>
  </table>
</div>
</body>
</html>"""
