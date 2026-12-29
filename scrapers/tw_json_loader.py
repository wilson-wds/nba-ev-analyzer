"""台灣運彩全運動種類（2 關以內含單場）＋ 外部情報本機 JSON 載入與正規化模組。

設計原則（Stability First）：
1. 預設讀取 config.APP_DIR / "data" / "tw_sports_parlay.json"（由 Muse 每 4 小時自動產出）。
2. 不限制運動種類：動態支援 basketball/nba、soccer、baseball、hockey、tennis、
   badminton、volleyball、football、esports、other 等台灣運彩全部運動與任意聯賽名稱。
3. 嚴格過濾僅載入 parlay_min_legs <= 2（1=單場、2=須過2關）之賽事，保留 is_single、
   tw_lottery_code、tw_odds、factors、injuries、news_summary 與 key_metrics。
4. 若檔案不存在、JSON 格式錯誤或超過 12 小時未更新，安全回傳空清單與原因以供降級 ESPN／SQLite。
"""

from __future__ import annotations

import json
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import config

logger = logging.getLogger(__name__)
TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


def _canonical_sport(raw_sport: str) -> str:
    s = (raw_sport or "other").strip().lower()
    if s in ("nba", "basketball", "bball"):
        return "basketball"
    if s in ("soccer", "football_soccer"):
        return "soccer"
    if s in ("baseball", "mlb", "cpbl", "npb", "kbo"):
        return "baseball"
    if s in ("hockey", "nhl", "ice_hockey"):
        return "hockey"
    if s in ("tennis", "atp", "wta"):
        return "tennis"
    if s in ("badminton", "bwf"):
        return "badminton"
    if s in ("volleyball",):
        return "volleyball"
    if s in ("football", "nfl", "american_football"):
        return "football"
    if s in ("esports", "lol", "cs2", "valorant", "dota2"):
        return "esports"
    return s or "other"


def load_tw_parlay_games(
    *,
    sport: str | None = "all",
    league_slug: str | None = None,
    parlay_filter: str = "all",  # "all" | "single" | "parlay2"
    json_path: Path | None = None,
    max_age_hours: float = config.TW_PARLAY_MAX_AGE_HOURS,
) -> tuple[list[dict[str, Any]], str, str | None]:
    """讀取並正規化台灣運彩 2 關以內（含單場）全運動 JSON。

    回傳 (games, updated_at_str, fallback_reason)。
    若 fallback_reason 不為 None，代表檔案不存在、過期或異常，呼叫端應降級回 ESPN／SQLite。
    """
    path = Path(json_path) if json_path is not None else config.TW_PARLAY_JSON_PATH
    if not path.exists():
        return [], "", f"找不到本機情報檔 ({path.name})"

    try:
        raw_text = path.read_text(encoding="utf-8")
        payload = json.loads(raw_text)
    except (OSError, json.JSONDecodeError) as exc:
        logger.warning("讀取台灣運彩 JSON 失敗 (%s): %s", path, exc)
        return [], "", f"JSON 格式異常 ({type(exc).__name__})"

    if not isinstance(payload, dict):
        return [], "", "JSON 根節點非物件格式"

    updated_str, updated_dt = _extract_updated_time(payload, path)
    if updated_dt is not None:
        age_hours = (datetime.now(TW_TZ) - updated_dt).total_seconds() / 3600.0
        if age_hours > max_age_hours:
            logger.info("台灣運彩 JSON 已過期 %.1f 小時（上限 %.1f 小時），將降級 ESPN。", age_hours, max_age_hours)
            return [], updated_str, f"本機情報已過期 {age_hours:.1f} 小時（超過 {max_age_hours:g} 小時）"

    raw_items = payload.get("games") or payload.get("events") or payload.get("matches") or []
    if not isinstance(raw_items, list):
        return [], updated_str, "JSON 缺少 games 清單"

    target_sport_raw = (sport or "all").strip().lower()
    target_sport = "all" if target_sport_raw in ("all", "tw_all", "") else _canonical_sport(target_sport_raw)
    target_slug = (league_slug or "").strip().lower()
    p_filter = (parlay_filter or "all").strip().lower()

    normalized: list[dict[str, Any]] = []
    for idx, item in enumerate(raw_items):
        if not isinstance(item, dict):
            continue

        # 過濾僅載入 2 關以內（含單場）
        is_single_raw = item.get("is_single")
        min_legs = _to_int(item.get("parlay_min_legs"), default=(1 if is_single_raw is True else 2))
        if is_single_raw is True:
            min_legs = 1
        if min_legs < 1:
            min_legs = 1
        if min_legs > 2:
            continue

        is_single = (min_legs == 1) or (is_single_raw is True)
        if p_filter == "single" and not is_single:
            continue
        if p_filter == "parlay2" and is_single:
            continue

        item_sport_raw = str(item.get("sport") or "other").strip().lower()
        item_sport_canon = _canonical_sport(item_sport_raw)
        if target_sport != "all" and item_sport_canon != target_sport:
            continue

        item_slug = str(item.get("league_slug") or item_sport_raw or "other").strip().lower()
        if target_slug and target_slug not in ("all", "tw_all", "soccer_all", "nba", "basketball"):
            if item_slug != target_slug:
                continue

        parsed = _normalize_tw_game(
            item,
            canonical_sport=item_sport_canon,
            raw_sport=item_sport_raw,
            is_single=is_single,
            parlay_min=min_legs,
            updated_at=updated_str,
            fallback_idx=idx,
        )
        if parsed is not None:
            normalized.append(parsed)

    if not normalized:
        return [], updated_str, "本機情報檔內目前無符合篩選條件之 2 關以內賽事"

    # 排序：單場優先，再依開賽時間與運彩編號排序
    normalized.sort(
        key=lambda g: (
            0 if (g.get("raw") or {}).get("is_single") else 1,
            str(g.get("start_time_tw", "")),
            str((g.get("raw") or {}).get("tw_lottery_code", "")),
        )
    )
    return normalized, updated_str, None


def _normalize_tw_game(
    item: dict[str, Any],
    *,
    canonical_sport: str,
    raw_sport: str,
    is_single: bool,
    parlay_min: int,
    updated_at: str,
    fallback_idx: int,
) -> dict[str, Any] | None:
    try:
        is_basketball = canonical_sport == "basketball"
        is_soccer = canonical_sport == "soccer"
        sport_key = "nba" if (is_basketball and raw_sport == "nba") else canonical_sport
        sport_zh = config.translate_sport_name(canonical_sport)

        league_slug = str(item.get("league_slug") or sport_key).strip().lower()
        if item.get("league_name"):
            league_name = str(item.get("league_name")).strip()
        elif is_soccer and league_slug in config.SOCCER_LEAGUES:
            league_name = str(config.SOCCER_LEAGUES[league_slug]["name_zh"])
        elif is_basketball and league_slug == "nba":
            league_name = "NBA"
        else:
            league_name = sport_zh

        tw_code = str(item.get("tw_lottery_code") or item.get("lottery_code") or "").strip()

        home_raw = str(item.get("home_team") or item.get("home_name") or "主隊").strip()
        home_abbr_raw = str(item.get("home_abbr") or "").strip()
        away_raw = str(item.get("away_team") or item.get("away_name") or "客隊").strip()
        away_abbr_raw = str(item.get("away_abbr") or "").strip()

        if is_soccer:
            home_zh, home_abbr = config.translate_soccer_team_name(abbr=home_abbr_raw, en_name=home_raw, short=False)
            home_short, _ = config.translate_soccer_team_name(abbr=home_abbr_raw, en_name=home_raw, short=True)
            away_zh, away_abbr = config.translate_soccer_team_name(abbr=away_abbr_raw, en_name=away_raw, short=False)
            away_short, _ = config.translate_soccer_team_name(abbr=away_abbr_raw, en_name=away_raw, short=True)
            if _has_cjk(home_raw):
                home_zh = home_raw
                home_short = str(item.get("home_short") or home_raw)
            if _has_cjk(away_raw):
                away_zh = away_raw
                away_short = str(item.get("away_short") or away_raw)
        elif is_basketball:
            home_zh, home_abbr = config.translate_team_name(abbr=home_abbr_raw, en_name=home_raw, short=False)
            home_short, _ = config.translate_team_name(abbr=home_abbr, en_name=home_raw, short=True)
            away_zh, away_abbr = config.translate_team_name(abbr=away_abbr_raw, en_name=away_raw, short=False)
            away_short, _ = config.translate_team_name(abbr=away_abbr, en_name=away_raw, short=True)
            if _has_cjk(home_raw) and home_zh == home_raw:
                home_short = str(item.get("home_short") or home_raw)
            if _has_cjk(away_raw) and away_zh == away_raw:
                away_short = str(item.get("away_short") or away_raw)
        else:
            # 通用球種（棒球、冰球、網球、羽球、排球、電競等）：保留原名
            home_zh = home_raw
            home_short = str(item.get("home_short") or home_raw)
            home_abbr = (home_abbr_raw or home_raw[:4]).upper()
            away_zh = away_raw
            away_short = str(item.get("away_short") or away_raw)
            away_abbr = (away_abbr_raw or away_raw[:4]).upper()

        start_tw = str(item.get("start_time_tw") or "").strip()
        if start_tw and "(台灣時間)" not in start_tw:
            start_tw = f"{start_tw} (台灣時間)"
        game_date = str(item.get("game_date") or (start_tw[:10] if len(start_tw) >= 10 else datetime.now(TW_TZ).strftime("%Y-%m-%d")))
        game_id = str(item.get("game_id") or f"TW_{game_date.replace('-', '')}_{tw_code or fallback_idx}").strip()

        game_state = str(item.get("game_state") or "pre").strip().lower()
        status_zh = str(item.get("status") or ("尚未開賽" if game_state == "pre" else ("已結束" if game_state == "post" else "比賽進行中")))

        # 1. 解析台灣運彩真實盤口與賠率
        tw_odds = item.get("tw_odds") if isinstance(item.get("tw_odds"), dict) else {}
        home_spread = _to_float(tw_odds.get("home_spread"))
        home_sp_odds = _to_float(tw_odds.get("home_spread_odds"))
        away_sp_odds = _to_float(tw_odds.get("away_spread_odds"))
        over_under = _to_float(tw_odds.get("over_under"))
        over_odds = _to_float(tw_odds.get("over_odds"))
        under_odds = _to_float(tw_odds.get("under_odds"))
        home_ml_odds = _to_float(tw_odds.get("home_ml_odds"))
        draw_ml_odds = _to_float(tw_odds.get("draw_ml_odds"))
        away_ml_odds = _to_float(tw_odds.get("away_ml_odds"))

        parlay_label = "單場" if is_single else f"過{parlay_min}關"
        odds_source = f"台灣運彩 ({parlay_label})"
        odds_details = _format_spread_details(home_short=home_short, away_short=away_short, home_spread=home_spread)
        if not odds_details and home_ml_odds and away_ml_odds:
            odds_details = f"不讓分 {home_short} {home_ml_odds:.2f} / {away_short} {away_ml_odds:.2f}"
        if tw_code:
            odds_details = f"[{tw_code}] {odds_details}" if odds_details else f"編號 {tw_code}"

        # 若無讓分盤但有獨贏（如網球／羽球／電競），以 0.0 平手盤掛載讓分欄位，讓比價表與精算機順暢運作
        effective_spread = home_spread if home_spread is not None else (0.0 if (home_ml_odds and away_ml_odds) else None)
        eff_h_sp_odds = home_sp_odds if home_sp_odds is not None else (home_ml_odds if home_spread is None else None)
        eff_a_sp_odds = away_sp_odds if away_sp_odds is not None else (away_ml_odds if home_spread is None else None)

        bookmakers: list[dict[str, Any]] = []
        if effective_spread is not None or over_under is not None or home_ml_odds is not None:
            bookmakers.append(
                {
                    "bookmaker_key": "tw_sports_lottery",
                    "bookmaker": odds_source,
                    "home_spread": effective_spread,
                    "open_spread": _to_float(tw_odds.get("open_spread")),
                    "home_spread_odds": eff_h_sp_odds,
                    "away_spread_odds": eff_a_sp_odds,
                    "home_ml_odds": home_ml_odds,
                    "draw_ml_odds": draw_ml_odds,
                    "away_ml_odds": away_ml_odds,
                    "over_under": over_under,
                    "over_odds": over_odds,
                    "under_odds": under_odds,
                    "details_zh": odds_details,
                    "source": "TW_Lottery_JSON",
                }
            )

        # 2. 解析影響因子（factors）與補充指標（key_metrics）
        factors = item.get("factors") if isinstance(item.get("factors"), dict) else {}
        key_metrics = item.get("key_metrics") if isinstance(item.get("key_metrics"), dict) else (
            factors.get("key_metrics") if isinstance(factors.get("key_metrics"), dict) else {}
        )

        h_ppg = _to_float(factors.get("home_ppg"))
        a_ppg = _to_float(factors.get("away_ppg"))
        h_opp = _to_float(factors.get("home_opp_ppg"))
        a_opp = _to_float(factors.get("away_opp_ppg"))
        h_diff = _to_float(factors.get("home_point_diff"))
        if h_diff is None and h_ppg is not None and h_opp is not None:
            h_diff = round(h_ppg - h_opp, 2)
        a_diff = _to_float(factors.get("away_point_diff"))
        if a_diff is None and a_ppg is not None and a_opp is not None:
            a_diff = round(a_ppg - a_opp, 2)

        home_b2b = bool(factors.get("home_b2b", False))
        away_b2b = bool(factors.get("away_b2b", False))
        home_3in4 = bool(factors.get("home_3in4", False))
        away_3in4 = bool(factors.get("away_3in4", False))
        home_rest = _to_optional_int(factors.get("home_rest_days"))
        away_rest = _to_optional_int(factors.get("away_rest_days"))
        home_7d = _to_optional_int(factors.get("home_games_7d"))
        away_7d = _to_optional_int(factors.get("away_games_7d"))

        # 3. 傷兵名單與外部情報摘要
        raw_injuries = item.get("injuries")
        if raw_injuries is None:
            raw_injuries = factors.get("injuries") or []
        injuries: list[dict[str, str]] = []
        if isinstance(raw_injuries, list):
            for inj in raw_injuries:
                if not isinstance(inj, dict):
                    continue
                side = str(inj.get("side") or "").strip().lower()
                if side not in ("home", "away"):
                    team_hint = str(inj.get("team") or inj.get("abbr") or "").upper()
                    side = "home" if (team_hint == home_abbr or home_short in team_hint) else "away"
                st_raw = str(inj.get("status") or inj.get("status_en") or "每日觀察").strip()
                injuries.append(
                    {
                        "side": side,
                        "team": str(inj.get("team") or (home_short if side == "home" else away_short)),
                        "abbr": str(inj.get("abbr") or (home_abbr if side == "home" else away_abbr)),
                        "player": str(inj.get("player") or "").strip(),
                        "position": str(inj.get("position") or "").strip(),
                        "status": config.translate_injury_status(st_raw) if not _has_cjk(st_raw) else st_raw,
                        "status_en": str(inj.get("status_en") or st_raw),
                        "comment": str(inj.get("comment") or "").strip(),
                    }
                )
        injuries = [x for x in injuries if x["player"]]

        news_summary = str(item.get("news_summary") or factors.get("news_summary") or "").strip()

        return {
            "game_id": game_id,
            "sport": sport_key,
            "league_slug": league_slug,
            "league_name": league_name,
            "game_date": game_date,
            "start_time_tw": start_tw or f"{game_date} 時間未定",
            "status": status_zh,
            "home_team": home_zh,
            "home_abbr": home_abbr,
            "home_record": str(factors.get("home_record") or item.get("home_record") or "-"),
            "home_home_record": str(factors.get("home_home_record") or item.get("home_home_record") or "-"),
            "home_last10": str(factors.get("home_last10") or factors.get("home_form") or item.get("home_last10") or "-"),
            "away_team": away_zh,
            "away_abbr": away_abbr,
            "away_record": str(factors.get("away_record") or item.get("away_record") or "-"),
            "away_away_record": str(factors.get("away_away_record") or item.get("away_away_record") or "-"),
            "away_last10": str(factors.get("away_last10") or factors.get("away_form") or item.get("away_last10") or "-"),
            "home_b2b": home_b2b,
            "away_b2b": away_b2b,
            "ref_spread": effective_spread,
            "ref_over_under": over_under,
            "odds_details": odds_details,
            "injuries": injuries,
            "raw": {
                "sport": sport_key,
                "canonical_sport": canonical_sport,
                "sport_zh": sport_zh,
                "league_slug": league_slug,
                "league_name": league_name,
                "home_short": home_short,
                "away_short": away_short,
                "game_state": game_state,
                "home_score": _to_optional_int(item.get("home_score")),
                "away_score": _to_optional_int(item.get("away_score")),
                "home_linescores": item.get("home_linescores") or [],
                "away_linescores": item.get("away_linescores") or [],
                "home_point_diff": h_diff,
                "away_point_diff": a_diff,
                "home_ppg": h_ppg,
                "away_ppg": a_ppg,
                "home_opp_ppg": h_opp,
                "away_opp_ppg": a_opp,
                "home_streak": str(factors.get("home_streak") or ""),
                "away_streak": str(factors.get("away_streak") or ""),
                "home_form": str(factors.get("home_form") or factors.get("home_last10") or ""),
                "away_form": str(factors.get("away_form") or factors.get("away_last10") or ""),
                "home_seed": str(factors.get("home_seed") or ""),
                "away_seed": str(factors.get("away_seed") or ""),
                "home_rest_days": home_rest,
                "away_rest_days": away_rest,
                "home_3in4": home_3in4,
                "away_3in4": away_3in4,
                "home_games_7d": home_7d,
                "away_games_7d": away_7d,
                "bookmakers": bookmakers,
                "odds_provider": odds_source,
                "open_spread": _to_float(tw_odds.get("open_spread")),
                "home_spread_odds": eff_h_sp_odds,
                "away_spread_odds": eff_a_sp_odds,
                "home_ml_odds": home_ml_odds,
                "draw_ml_odds": draw_ml_odds,
                "away_ml_odds": away_ml_odds,
                "over_odds": over_odds,
                "under_odds": under_odds,
                # 台灣運彩全運動與過關專屬欄位
                "is_tw_lottery": True,
                "tw_lottery_code": tw_code,
                "is_single": is_single,
                "parlay_min_legs": parlay_min,
                "parlay_label": parlay_label,
                "news_summary": news_summary,
                "key_metrics": key_metrics,
                "tw_updated_at": updated_at,
            },
            "is_demo": False,
            "updated_at": updated_at,
        }
    except Exception as exc:
        logger.warning("正規化台灣運彩單場資料失敗，已略過：%s", exc)
        return None


def _extract_updated_time(payload: dict[str, Any], path: Path) -> tuple[str, datetime | None]:
    raw_ts = str(payload.get("updated_at") or payload.get("generated_at") or "").strip()
    if raw_ts:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M", "%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M"):
            try:
                dt = datetime.strptime(raw_ts, fmt).replace(tzinfo=TW_TZ)
                return dt.strftime("%Y-%m-%d %H:%M:%S"), dt
            except ValueError:
                continue
        try:
            dt_iso = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if dt_iso.tzinfo is None:
                dt_iso = dt_iso.replace(tzinfo=TW_TZ)
            dt_tw = dt_iso.astimezone(TW_TZ)
            return dt_tw.strftime("%Y-%m-%d %H:%M:%S"), dt_tw
        except ValueError:
            pass

    try:
        mtime = datetime.fromtimestamp(path.stat().st_mtime, tz=TW_TZ)
        return mtime.strftime("%Y-%m-%d %H:%M:%S"), mtime
    except OSError:
        return "", None


def _format_spread_details(*, home_short: str, away_short: str, home_spread: float | None) -> str:
    if home_spread is None:
        return ""
    if abs(home_spread) < 1e-9:
        return "平手盤 (PK)"
    if home_spread < 0:
        return f"{home_short} {home_spread:g}"
    return f"{away_short} {-home_spread:g}"


def _has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def _to_float(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (ValueError, TypeError):
        return None


def _to_int(val: Any, *, default: int = 0) -> int:
    try:
        return int(round(float(val)))
    except (ValueError, TypeError):
        return default


def _to_optional_int(val: Any) -> int | None:
    if val is None or val == "":
        return None
    try:
        return int(round(float(val)))
    except (ValueError, TypeError):
        return None
