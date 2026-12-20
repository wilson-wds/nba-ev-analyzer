"""國際博彩公司（DraftKings / Bet365 / Pinnacle / FanDuel / BetMGM）賠率抓取與正規化模組。

設計原則（Stability First）：
1. 預設零設定即從 ESPN 公開資料解析 DraftKings 即時讓分盤、開盤走勢、主客讓分賠率、獨贏與大小分賠率，
   並自動將美式賠率（如 -111 / +105）換算為台灣習慣的小數賠率（如 1.90 / 2.05）。
2. 支援選配 The Odds API（免費額度 JSON API），填入 API Key 即可穩定取得 Bet365、Pinnacle、
   DraftKings、FanDuel、BetMGM 等各大莊家即時盤口，避免直接硬爬反爬蟲網站導致封鎖或閃退。
3. 所有網路請求皆強制 timeout=10 並包覆 try...except，失敗時安全回傳空結果。
"""

from __future__ import annotations

import logging
from typing import Any

import requests

import config

logger = logging.getLogger(__name__)


def american_to_decimal_odds(value: Any) -> float | None:
    """將美式賠率（如 -110, +120, 'EVEN'）或已是小數賠率轉換為小數賠率。"""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        cleaned = value.strip().upper()
        if not cleaned:
            return None
        if cleaned in ("EVEN", "EV", "PK"):
            return 2.0
        try:
            num = float(cleaned)
        except ValueError:
            return None
    else:
        try:
            num = float(value)
        except (ValueError, TypeError):
            return None

    if num == 0:
        return None

    # 若數值介於 (1.01, 30.0) 且原值非整百正負美式格式，視為已是小數賠率
    if 1.01 <= num <= 30.0 and not (isinstance(value, str) and value.strip().startswith(("+", "-"))):
        return round(num, 3)

    if num > 0:
        dec = 1.0 + (num / 100.0)
    else:
        dec = 1.0 + (100.0 / abs(num))

    if dec <= 1.0:
        return None
    return round(dec, 3)


def parse_spread_line(value: Any) -> float | None:
    """將讓分字串（如 '-5.5', '+1.5', 'EVEN', 'PK'）安全轉為浮點數。"""
    if value is None or value == "":
        return None
    if isinstance(value, str):
        cleaned = value.strip().upper().lstrip("OU")
        if cleaned in ("EVEN", "PK"):
            return 0.0
        try:
            return float(cleaned)
        except ValueError:
            return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def parse_espn_bookmaker_odds(odds_list: Any) -> list[dict[str, Any]]:
    """解析 ESPN Scoreboard / Pickcenter 中的莊家讓分、開盤線與雙邊賠率。"""
    if not isinstance(odds_list, list):
        return []

    books: list[dict[str, Any]] = []
    for entry in odds_list:
        if not isinstance(entry, dict):
            continue

        provider = entry.get("provider") or {}
        raw_name = str(provider.get("displayName") or provider.get("name") or "ESPN 參考盤").strip()
        book_key = raw_name.lower().replace(" ", "_")

        point_spread = entry.get("pointSpread") or {}
        ps_home = point_spread.get("home") or {}
        ps_away = point_spread.get("away") or {}
        home_team_odds = entry.get("homeTeamOdds") or {}
        away_team_odds = entry.get("awayTeamOdds") or {}

        home_spread = parse_spread_line(
            (ps_home.get("close") or {}).get("line")
            if isinstance(ps_home.get("close"), dict)
            else None
        )
        if home_spread is None:
            home_spread = parse_spread_line(entry.get("spread"))

        open_spread = parse_spread_line(
            (ps_home.get("open") or {}).get("line")
            if isinstance(ps_home.get("open"), dict)
            else None
        )

        home_spread_odds = american_to_decimal_odds(
            (ps_home.get("close") or {}).get("odds")
            if isinstance(ps_home.get("close"), dict)
            else None
        ) or american_to_decimal_odds(home_team_odds.get("spreadOdds"))

        away_spread_odds = american_to_decimal_odds(
            (ps_away.get("close") or {}).get("odds")
            if isinstance(ps_away.get("close"), dict)
            else None
        ) or american_to_decimal_odds(away_team_odds.get("spreadOdds"))

        moneyline = entry.get("moneyline") or {}
        home_ml_odds = american_to_decimal_odds(
            ((moneyline.get("home") or {}).get("close") or {}).get("odds")
        ) or american_to_decimal_odds(home_team_odds.get("moneyLine"))
        away_ml_odds = american_to_decimal_odds(
            ((moneyline.get("away") or {}).get("close") or {}).get("odds")
        ) or american_to_decimal_odds(away_team_odds.get("moneyLine"))
        draw_ml_odds = american_to_decimal_odds(
            ((moneyline.get("draw") or {}).get("close") or {}).get("odds")
        ) or american_to_decimal_odds((entry.get("drawOdds") or {}).get("moneyLine"))

        total_block = entry.get("total") or {}
        over_under = parse_spread_line(entry.get("overUnder"))
        if over_under is None:
            over_under = parse_spread_line(((total_block.get("over") or {}).get("close") or {}).get("line"))

        over_odds = american_to_decimal_odds(
            ((total_block.get("over") or {}).get("close") or {}).get("odds")
        ) or american_to_decimal_odds(entry.get("overOdds"))
        under_odds = american_to_decimal_odds(
            ((total_block.get("under") or {}).get("close") or {}).get("odds")
        ) or american_to_decimal_odds(entry.get("underOdds"))

        if home_spread is None and over_under is None and home_ml_odds is None:
            continue

        books.append(
            {
                "bookmaker_key": book_key,
                "bookmaker": config.translate_bookmaker_name(raw_name),
                "home_spread": home_spread,
                "open_spread": open_spread,
                "home_spread_odds": home_spread_odds,
                "away_spread_odds": away_spread_odds,
                "home_ml_odds": home_ml_odds,
                "draw_ml_odds": draw_ml_odds,
                "away_ml_odds": away_ml_odds,
                "over_under": over_under,
                "over_odds": over_odds,
                "under_odds": under_odds,
                "details_zh": config.translate_odds_details(str(entry.get("details", ""))),
                "source": "ESPN",
            }
        )

    return books


class MultiBookOddsFetcher:
    """透過 The Odds API 抓取 Bet365、Pinnacle、DraftKings 等各大莊家即時賠率。"""

    def __init__(self, session: requests.Session | None = None) -> None:
        self.session = session or requests.Session()

    def fetch_odds_map(
        self,
        api_key: str,
        *,
        sport_key: str = "basketball_nba",
        is_soccer: bool = False,
    ) -> tuple[dict[tuple[str, str], list[dict[str, Any]]], str | None]:
        """抓取多莊家即時盤口（支援 NBA 與足球四大聯賽），回傳 ({(away_key, home_key): [book, ...]}, 錯誤訊息)。"""
        clean_key = (api_key or "").strip()
        if not clean_key:
            return {}, None

        try:
            url = config.THE_ODDS_API_SPORT_TMPL.format(sport=sport_key)
            resp = self.session.get(
                url,
                params={
                    "apiKey": clean_key,
                    "regions": "eu,uk,us,au",
                    "markets": "spreads,totals,h2h",
                    "oddsFormat": "decimal",
                },
                headers=config.REQUEST_HEADERS,
                timeout=config.REQUEST_TIMEOUT,
            )
            if resp.status_code == 401:
                return {}, "The Odds API Key 無效或已過期，已降級使用 ESPN 內建莊家賠率"
            if resp.status_code == 429:
                return {}, "The Odds API 免費額度已達上限，已降級使用 ESPN 內建莊家賠率"
            resp.raise_for_status()
            payload = resp.json()
            if not isinstance(payload, list):
                return {}, "The Odds API 回傳格式異常"

            odds_map: dict[tuple[str, str], list[dict[str, Any]]] = {}
            priority_index = {k: i for i, k in enumerate(config.PREFERRED_BOOKMAKERS)}

            for event in payload:
                home_en = str(event.get("home_team", "")).strip()
                away_en = str(event.get("away_team", "")).strip()
                if is_soccer:
                    home_key, _ = config.translate_soccer_team_name(en_name=home_en, short=True)
                    away_key, _ = config.translate_soccer_team_name(en_name=away_en, short=True)
                else:
                    _, home_key = config.translate_team_name(en_name=home_en)
                    _, away_key = config.translate_team_name(en_name=away_en)
                if not home_key or not away_key:
                    continue

                event_books: list[dict[str, Any]] = []
                for bm in event.get("bookmakers") or []:
                    bm_key = str(bm.get("key", "")).strip().lower()
                    bm_title = str(bm.get("title", bm_key)).strip()
                    parsed_bm = self._parse_bookmaker_markets(
                        bm_key=bm_key,
                        bm_title=bm_title,
                        markets=bm.get("markets") or [],
                        home_en=home_en,
                        away_en=away_en,
                    )
                    if parsed_bm is not None:
                        event_books.append(parsed_bm)

                event_books.sort(key=lambda b: priority_index.get(b["bookmaker_key"], 999))
                if event_books:
                    odds_map[(away_key, home_key)] = event_books

            return odds_map, None
        except Exception as exc:
            logger.warning("抓取多莊家賠率 (The Odds API) 失敗，降級使用 ESPN 盤口：%s", exc)
            return {}, f"多莊家賠率連線失敗（{type(exc).__name__}），已使用 ESPN 內建賠率"

    @staticmethod
    def _parse_bookmaker_markets(
        *,
        bm_key: str,
        bm_title: str,
        markets: list[dict[str, Any]],
        home_en: str,
        away_en: str,
    ) -> dict[str, Any] | None:
        home_spread: float | None = None
        home_spread_odds: float | None = None
        away_spread_odds: float | None = None
        home_ml_odds: float | None = None
        draw_ml_odds: float | None = None
        away_ml_odds: float | None = None
        over_under: float | None = None
        over_odds: float | None = None
        under_odds: float | None = None

        home_low = home_en.lower()
        away_low = away_en.lower()

        for market in markets:
            mkey = str(market.get("key", "")).lower()
            outcomes = market.get("outcomes") or []
            if mkey == "spreads":
                for out in outcomes:
                    name = str(out.get("name", "")).strip().lower()
                    pt = parse_spread_line(out.get("point"))
                    price = american_to_decimal_odds(out.get("price"))
                    if name == home_low:
                        home_spread = pt
                        home_spread_odds = price
                    elif name == away_low:
                        away_spread_odds = price
            elif mkey == "h2h":
                for out in outcomes:
                    name = str(out.get("name", "")).strip().lower()
                    price = american_to_decimal_odds(out.get("price"))
                    if name == home_low:
                        home_ml_odds = price
                    elif name == away_low:
                        away_ml_odds = price
                    elif name == "draw":
                        draw_ml_odds = price
            elif mkey == "totals":
                for out in outcomes:
                    name = str(out.get("name", "")).strip().lower()
                    pt = parse_spread_line(out.get("point"))
                    price = american_to_decimal_odds(out.get("price"))
                    if name == "over":
                        over_under = pt
                        over_odds = price
                    elif name == "under":
                        if over_under is None:
                            over_under = pt
                        under_odds = price

        if home_spread is None and over_under is None and home_ml_odds is None:
            return None

        return {
            "bookmaker_key": bm_key,
            "bookmaker": config.translate_bookmaker_name(bm_key if bm_key in config.BOOKMAKER_ZH_NAMES else bm_title),
            "home_spread": home_spread,
            "open_spread": None,
            "home_spread_odds": home_spread_odds,
            "away_spread_odds": away_spread_odds,
            "home_ml_odds": home_ml_odds,
            "draw_ml_odds": draw_ml_odds,
            "away_ml_odds": away_ml_odds,
            "over_under": over_under,
            "over_odds": over_odds,
            "under_odds": under_odds,
            "details_zh": "",
            "source": "TheOddsAPI",
        }


def merge_bookmakers(
    primary_books: list[dict[str, Any]],
    fallback_books: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """合併多莊家與 ESPN 莊家清單（去重並維持優先順序，Bet365 / Pinnacle 優先）。"""
    merged: list[dict[str, Any]] = []
    seen: set[str] = set()
    for book in [*primary_books, *fallback_books]:
        key = str(book.get("bookmaker_key", "")).lower().replace("_", "")
        if key in seen:
            continue
        seen.add(key)
        merged.append(book)
    return merged
