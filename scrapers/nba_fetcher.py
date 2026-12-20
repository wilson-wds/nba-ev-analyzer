"""高穩定 ESPN NBA 即時比分、全繁體中文隊名、多莊家賠率與進階影響因子抓取模組。

設計原則（Stability First）：
1. 以 ESPN 公開免金鑰 JSON API 為主要來源，強制 timeout=10 與瀏覽器 User-Agent。
2. 所有隊名、狀態、傷病狀態與盤口描述全面轉換為繁體中文。
3. 自動抓取即時／最終分數、各節得分（Q1~Q4/OT）、場均得失分、連勝連敗、近 4 天休兵天數與 4 天 3 戰疲勞。
4. 自動整合 ESPN 內建 DraftKings 即時雙邊讓分／大小分賠率，並支援透過 The Odds API 同步抓取 Bet365 / Pinnacle 等多莊家賠率。
5. 輔助端點各自獨立包覆 try...except 並行加速；主端點異常自動降級載入 SQLite 快取，絕不閃退。
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

import config
from database import DatabaseManager
from scrapers.odds_fetcher import (
    MultiBookOddsFetcher,
    merge_bookmakers,
    parse_espn_bookmaker_odds,
)

logger = logging.getLogger(__name__)

TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


@dataclass
class FetchResult:
    """資料抓取的統一回傳結構，確保 UI 不必處理未捕捉例外。"""

    games: list[dict[str, Any]]
    source: str  # "espn_live" | "sqlite_cache" | "demo" | "empty"
    message: str
    updated_at: str
    error: str | None = None


class NBAFetcher:
    """封裝 ESPN 即時比分、影響因子數據、多莊家賠率整合、SQLite 降級與 Demo 模式。"""

    def __init__(
        self,
        db: DatabaseManager | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.db = db or DatabaseManager()
        self.session = session or requests.Session()
        self.multi_odds = MultiBookOddsFetcher(session=self.session)

    # ------------------------------------------------------------------
    # 對外主流程
    # ------------------------------------------------------------------
    def fetch_games(
        self,
        *,
        date_yyyymmdd: str | None = None,
        use_demo: bool = False,
    ) -> FetchResult:
        """取得 NBA 即時比分、完整賽前數據與莊家賠率，保證永不拋出未處理例外。"""
        now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")

        if use_demo:
            demo_games = self.get_demo_games()
            self.db.save_games(demo_games, is_demo=True, clear_same_batch=True)
            self.db.settle_logs_from_games(demo_games)
            return FetchResult(
                games=demo_games,
                source="demo",
                message=f"已載入模擬測試資料（Demo Mode，共 {len(demo_games)} 場，含即時比分與多莊家比價）",
                updated_at=now_tw,
            )

        try:
            scoreboard_data = self._get_json(
                config.ESPN_SCOREBOARD_URL,
                params={"dates": date_yyyymmdd} if date_yyyymmdd else None,
            )
            if not isinstance(scoreboard_data, dict):
                raise ValueError("ESPN Scoreboard 回傳格式非 JSON 物件")

            slate_date = self._extract_slate_date(scoreboard_data, date_yyyymmdd)
            events = scoreboard_data.get("events")
            if not isinstance(events, list):
                raise ValueError("ESPN Scoreboard 缺少 events 清單欄位")

            odds_api_key = self.db.get_setting("the_odds_api_key", "").strip()

            # 並行抓取輔助資料（獨立降級，總耗時約 0.5~1 秒）
            with ThreadPoolExecutor(max_workers=5) as pool:
                fut_standings = pool.submit(self._fetch_standings_safe)
                fut_injuries = pool.submit(self._fetch_injuries_safe)
                fut_schedule = pool.submit(self._fetch_recent_schedule_safe, slate_date)
                fut_multi_odds = pool.submit(self.multi_odds.fetch_odds_map, odds_api_key)

                standings_map = fut_standings.result()
                injuries_map = fut_injuries.result()
                recent_schedule = fut_schedule.result()
                multi_odds_map, multi_odds_warn = fut_multi_odds.result()

            games: list[dict[str, Any]] = []
            for event in events:
                parsed = self._parse_event(
                    event=event,
                    slate_date=slate_date,
                    standings_map=standings_map,
                    injuries_map=injuries_map,
                    recent_schedule=recent_schedule,
                    multi_odds_map=multi_odds_map,
                    updated_at=now_tw,
                )
                if parsed is not None:
                    games.append(parsed)

            if games:
                self.db.save_games(games, is_demo=False)
                settled = self.db.settle_logs_from_games(games)
                live_cnt = sum(1 for g in games if (g.get("raw") or {}).get("game_state") == "in")
                final_cnt = sum(1 for g in games if (g.get("raw") or {}).get("game_state") == "post")
                multi_tag = " ｜ 含多莊家即時賠率" if multi_odds_map else " ｜ 含 ESPN/DraftKings 即時賠率"
                settled_tag = f" ｜ 自動對獎 {settled} 筆" if settled > 0 else ""
                warn_tag = f"（{multi_odds_warn}）" if multi_odds_warn else ""
                msg = (
                    f"已更新 {slate_date} 賽程共 {len(games)} 場"
                    f"（進行中 {live_cnt} / 已結束 {final_cnt}）{multi_tag}{settled_tag}{warn_tag}"
                    f" ｜ {now_tw}"
                )
            else:
                msg = f"ESPN 目前無 {slate_date} 排定賽程（可點擊「明日盤口賽程」或「模擬模式」）"

            return FetchResult(
                games=games,
                source="espn_live",
                message=msg,
                updated_at=now_tw,
            )

        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            logger.warning("ESPN 即時抓取失敗，嘗試降級讀取 SQLite 快取：%s", err_msg)
            return self._fallback_to_cache(error_detail=err_msg, fallback_time=now_tw)

    def fetch_game_detail(self, game_id: str) -> dict[str, Any]:
        """背景抓取單場進階數據（FG%、3P%、REB、AST、STL、BLK、TOV、BPI 預測與對戰紀錄）。"""
        if not game_id or game_id.startswith("DEMO_"):
            return {}
        try:
            data = self._get_json(config.ESPN_SUMMARY_URL, params={"event": game_id})
            if not isinstance(data, dict):
                return {}

            detail: dict[str, Any] = {
                "team_stats": {},
                "bpi_home_win_prob": None,
                "season_series": "",
                "summary_bookmakers": [],
            }

            # 1. 雙方進階攻防數據（boxscore.teams）
            for team_entry in (data.get("boxscore") or {}).get("teams") or []:
                team_obj = team_entry.get("team") or {}
                _, std_abbr = config.translate_team_name(
                    abbr=str(team_obj.get("abbreviation", "")),
                    en_name=str(team_obj.get("displayName", "")),
                )
                stats_dict: dict[str, str] = {}
                for st in team_entry.get("statistics") or []:
                    name = str(st.get("name", "")).strip()
                    val = str(st.get("displayValue", "")).strip()
                    if name and val:
                        stats_dict[name] = val
                if std_abbr:
                    detail["team_stats"][std_abbr] = stats_dict

            # 2. ESPN Matchup Predictor (BPI 主隊勝率)
            predictor = data.get("predictor") or {}
            home_proj = _safe_float((predictor.get("homeTeam") or {}).get("gameProjection"))
            if home_proj is not None:
                detail["bpi_home_win_prob"] = round(home_proj, 1)

            # 3. 本季對戰紀錄（Season Series）
            series_list = data.get("seasonseries") or []
            if isinstance(series_list, list) and series_list:
                s0 = series_list[0] or {}
                score = str(s0.get("seriesScore", "")).strip()
                summary = str(s0.get("summary", "")).strip()
                detail["season_series"] = score or summary

            # 4. 補充 pickcenter 賠率（若 scoreboard 尚未帶完整賠率）
            pickcenter = data.get("pickcenter") or []
            if pickcenter:
                detail["summary_bookmakers"] = parse_espn_bookmaker_odds(pickcenter)

            return detail
        except Exception as exc:
            logger.warning("抓取單場進階數據 (event=%s) 失敗，將略過：%s", game_id, exc)
            return {}

    # ------------------------------------------------------------------
    # HTTP 基礎請求（嚴格 timeout 與瀏覽器 UA）
    # ------------------------------------------------------------------
    def _get_json(
        self,
        url: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        resp = self.session.get(
            url,
            params=params,
            headers=config.REQUEST_HEADERS,
            timeout=config.REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        return resp.json()

    # ------------------------------------------------------------------
    # 輔助端點（皆包覆 try...except，失敗回傳空結構）
    # ------------------------------------------------------------------
    def _fetch_standings_safe(self) -> dict[str, dict[str, Any]]:
        """安全抓取各隊近 10 場、場均得分、場均失分、淨勝分、連勝連敗與分區排名。"""
        result: dict[str, dict[str, Any]] = {}
        try:
            data = self._get_json(config.ESPN_STANDINGS_URL)
            if not isinstance(data, dict):
                return result

            for conf in data.get("children", []) or []:
                entries = (conf.get("standings") or {}).get("entries") or []
                for entry in entries:
                    team = entry.get("team") or {}
                    _, std_abbr = config.translate_team_name(
                        abbr=str(team.get("abbreviation", "")),
                        en_name=str(team.get("displayName", "")),
                    )
                    if not std_abbr:
                        continue

                    info: dict[str, Any] = {
                        "last10": "",
                        "point_diff": None,
                        "ppg": None,
                        "opp_ppg": None,
                        "streak": "",
                        "seed": "",
                        "vs_conf": "",
                    }
                    for st in entry.get("stats") or []:
                        st_name = str(st.get("name", "")).lower()
                        st_abbr = str(st.get("abbreviation", "")).upper()
                        disp = str(st.get("displayValue", "")).strip()
                        if st_abbr == "L10" or "last ten" in st_name:
                            info["last10"] = disp
                        elif st_name == "differential":
                            info["point_diff"] = _safe_float(st.get("value"))
                        elif st_name == "avgpointsfor":
                            info["ppg"] = _safe_float(st.get("value"))
                        elif st_name == "avgpointsagainst":
                            info["opp_ppg"] = _safe_float(st.get("value"))
                        elif st_name == "streak":
                            info["streak"] = disp
                        elif st_name == "playoffseed":
                            info["seed"] = disp
                        elif st_name == "vs. conf.":
                            info["vs_conf"] = disp

                    result[std_abbr] = info
        except Exception as exc:
            logger.warning("輔助抓取 Standings 進階數據失敗，將略過：%s", exc)
        return result

    def _fetch_injuries_safe(self) -> dict[str, list[dict[str, str]]]:
        """安全抓取 ESPN 傷病清單並將傷病狀態轉為繁體中文。"""
        by_team: dict[str, list[dict[str, str]]] = {}
        try:
            data = self._get_json(config.ESPN_INJURIES_URL)
            if not isinstance(data, dict):
                return by_team

            for team_block in data.get("injuries") or []:
                team_id = str(team_block.get("id", "")).strip()
                team_en = str(team_block.get("displayName", "")).strip()
                _, std_abbr = config.translate_team_name(en_name=team_en)
                parsed_items: list[dict[str, str]] = []

                for item in team_block.get("injuries") or []:
                    athlete = item.get("athlete") or {}
                    player_name = str(athlete.get("displayName", "")).strip()
                    if not player_name:
                        continue
                    pos = str((athlete.get("position") or {}).get("abbreviation", "")).strip()
                    status_en = str(item.get("status", "")).strip() or "Unknown"
                    status_zh = config.translate_injury_status(status_en)
                    comment = str(item.get("shortComment", "")).strip()
                    parsed_items.append(
                        {
                            "player": player_name,
                            "position": pos,
                            "status": status_zh,
                            "status_en": status_en,
                            "comment": comment,
                        }
                    )

                if team_id:
                    by_team[f"id:{team_id}"] = parsed_items
                if std_abbr:
                    by_team[f"abbr:{std_abbr}"] = parsed_items
        except Exception as exc:
            logger.warning("傷病名單抓取失敗，將以空清單降級：%s", exc)
        return by_team

    def _fetch_recent_schedule_safe(self, slate_date: str) -> dict[int, set[str]]:
        """查詢前 1~3 天出賽球隊集合（key=1,2,3 天前），用於計算休兵天數、B2B 與 4 天 3 戰。"""
        days_map: dict[int, set[str]] = {1: set(), 2: set(), 3: set()}
        try:
            base_dt = datetime.strptime(slate_date, "%Y-%m-%d")
        except ValueError:
            return days_map

        def _fetch_day(offset: int) -> tuple[int, set[str]]:
            teams: set[str] = set()
            try:
                yyyymmdd = (base_dt - timedelta(days=offset)).strftime("%Y%m%d")
                prev_data = self._get_json(
                    config.ESPN_SCOREBOARD_URL,
                    params={"dates": yyyymmdd},
                )
                if isinstance(prev_data, dict):
                    for ev in prev_data.get("events") or []:
                        comp = (ev.get("competitions") or [{}])[0]
                        for c in comp.get("competitors") or []:
                            t = c.get("team") or {}
                            _, std_abbr = config.translate_team_name(
                                abbr=str(t.get("abbreviation", "")),
                                en_name=str(t.get("displayName", "")),
                            )
                            if std_abbr:
                                teams.add(std_abbr)
            except Exception as exc:
                logger.warning("抓取前 %d 天賽程失敗，略過：%s", offset, exc)
            return offset, teams

        with ThreadPoolExecutor(max_workers=3) as pool:
            for offset, teams in pool.map(_fetch_day, (1, 2, 3)):
                days_map[offset] = teams
        return days_map

    # ------------------------------------------------------------------
    # 單場資料解析（全繁中隊名、即時與各節比分、疲勞度與多莊家盤口）
    # ------------------------------------------------------------------
    def _parse_event(
        self,
        *,
        event: dict[str, Any],
        slate_date: str,
        standings_map: dict[str, dict[str, Any]],
        injuries_map: dict[str, list[dict[str, str]]],
        recent_schedule: dict[int, set[str]],
        multi_odds_map: dict[tuple[str, str], list[dict[str, Any]]],
        updated_at: str,
    ) -> dict[str, Any] | None:
        try:
            game_id = str(event.get("id", "")).strip()
            competitions = event.get("competitions") or []
            if not game_id or not competitions:
                return None

            comp = competitions[0]
            competitors = comp.get("competitors") or []
            home_comp = next((c for c in competitors if c.get("homeAway") == "home"), None)
            away_comp = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not home_comp or not away_comp:
                return None

            home_info = self._extract_team_info(home_comp, is_home=True, standings_map=standings_map)
            away_info = self._extract_team_info(away_comp, is_home=False, standings_map=standings_map)

            start_time_tw = _utc_iso_to_tw_str(str(event.get("date", "")))
            status_obj = event.get("status") or {}
            status_type = status_obj.get("type") or {}
            game_state = str(status_type.get("state", "pre")).lower()  # pre / in / post
            raw_status = str(
                status_type.get("shortDetail")
                or status_type.get("description")
                or ""
            )
            status_zh = config.translate_game_status(raw_status, state=game_state)

            # 休兵天數、B2B 與 4 天 3 戰（近 3 天已打 >= 2 場 + 今日 = 4 天 3 戰）
            home_rest_days, home_b2b, home_3in4 = _calc_rest_and_fatigue(home_info["abbr"], recent_schedule)
            away_rest_days, away_b2b, away_3in4 = _calc_rest_and_fatigue(away_info["abbr"], recent_schedule)

            # 多莊家賠率合併（優先 The Odds API 的 Bet365 / Pinnacle，再接 ESPN 內建 DraftKings）
            espn_books = parse_espn_bookmaker_odds(comp.get("odds"))
            ext_books = multi_odds_map.get((away_info["abbr"], home_info["abbr"]), [])
            bookmakers = merge_bookmakers(ext_books, espn_books)

            primary_book = bookmakers[0] if bookmakers else {}
            ref_spread = primary_book.get("home_spread")
            ref_over_under = primary_book.get("over_under")
            odds_details = primary_book.get("details_zh") or _build_spread_label_zh(
                home_short=home_info["short_zh"],
                away_short=away_info["short_zh"],
                home_spread=ref_spread,
            )

            # 傷病名單（帶繁中隊名簡稱）
            home_injuries = self._match_team_injuries(home_info, injuries_map)
            away_injuries = self._match_team_injuries(away_info, injuries_map)
            combined_injuries = [
                {"side": "home", "team": home_info["short_zh"], "abbr": home_info["abbr"], **inj}
                for inj in home_injuries
            ] + [
                {"side": "away", "team": away_info["short_zh"], "abbr": away_info["abbr"], **inj}
                for inj in away_injuries
            ]

            return {
                "game_id": game_id,
                "sport": "nba",
                "league_slug": "nba",
                "league_name": "NBA",
                "game_date": slate_date,
                "start_time_tw": start_time_tw,
                "status": status_zh,
                "home_team": home_info["name_zh"],
                "home_abbr": home_info["abbr"],
                "home_record": home_info["record"],
                "home_home_record": home_info["split_record"],
                "home_last10": home_info["last10"],
                "away_team": away_info["name_zh"],
                "away_abbr": away_info["abbr"],
                "away_record": away_info["record"],
                "away_away_record": away_info["split_record"],
                "away_last10": away_info["last10"],
                "home_b2b": home_b2b,
                "away_b2b": away_b2b,
                "ref_spread": ref_spread,
                "ref_over_under": ref_over_under,
                "odds_details": odds_details,
                "injuries": combined_injuries,
                "raw": {
                    "home_short": home_info["short_zh"],
                    "away_short": away_info["short_zh"],
                    "game_state": game_state,
                    "period": int(status_obj.get("period") or 0),
                    "clock": str(status_obj.get("displayClock") or ""),
                    "home_score": home_info["score"],
                    "away_score": away_info["score"],
                    "home_linescores": home_info["linescores"],
                    "away_linescores": away_info["linescores"],
                    "home_point_diff": home_info["point_diff"],
                    "away_point_diff": away_info["point_diff"],
                    "home_ppg": home_info["ppg"],
                    "away_ppg": away_info["ppg"],
                    "home_opp_ppg": home_info["opp_ppg"],
                    "away_opp_ppg": away_info["opp_ppg"],
                    "home_streak": home_info["streak"],
                    "away_streak": away_info["streak"],
                    "home_seed": home_info["seed"],
                    "away_seed": away_info["seed"],
                    "home_rest_days": home_rest_days,
                    "away_rest_days": away_rest_days,
                    "home_3in4": home_3in4,
                    "away_3in4": away_3in4,
                    "bookmakers": bookmakers,
                    "odds_provider": primary_book.get("bookmaker", ""),
                    "open_spread": primary_book.get("open_spread"),
                    "home_spread_odds": primary_book.get("home_spread_odds"),
                    "away_spread_odds": primary_book.get("away_spread_odds"),
                    "home_ml_odds": primary_book.get("home_ml_odds"),
                    "away_ml_odds": primary_book.get("away_ml_odds"),
                    "over_odds": primary_book.get("over_odds"),
                    "under_odds": primary_book.get("under_odds"),
                },
                "is_demo": False,
                "updated_at": updated_at,
            }
        except Exception as exc:
            logger.warning("解析單場比賽資料時發生異常，已跳過該場：%s", exc)
            return None

    @staticmethod
    def _extract_team_info(
        comp_team: dict[str, Any],
        *,
        is_home: bool,
        standings_map: dict[str, dict[str, Any]],
    ) -> dict[str, Any]:
        team = comp_team.get("team") or {}
        team_id = str(team.get("id", "")).strip()
        en_name = str(team.get("displayName") or team.get("shortDisplayName") or "")
        raw_abbr = str(team.get("abbreviation", "")).upper().strip()

        name_zh, std_abbr = config.translate_team_name(abbr=raw_abbr, en_name=en_name, short=False)
        short_zh, _ = config.translate_team_name(abbr=raw_abbr, en_name=en_name, short=True)

        overall = ""
        split_rec = ""
        last10 = ""
        target_split = "home" if is_home else "road"

        for rec in comp_team.get("records") or []:
            rec_type = str(rec.get("type", "")).lower()
            rec_name = str(rec.get("name", "")).lower()
            summary = str(rec.get("summary", "")).strip()
            if rec_type == "total" or rec_name == "overall":
                overall = summary
            elif rec_type == target_split or rec_name == target_split:
                split_rec = summary
            elif "last" in rec_name or rec_type == "last10":
                last10 = summary

        st_extra = standings_map.get(std_abbr, {})
        if not last10:
            last10 = str(st_extra.get("last10", ""))

        # 分數與各節得分
        raw_score = comp_team.get("score")
        score_int: int | None = None
        if raw_score not in (None, ""):
            try:
                score_int = int(float(raw_score))
            except (ValueError, TypeError):
                score_int = None

        linescores: list[int] = []
        for ls in comp_team.get("linescores") or []:
            val = _safe_float(ls.get("value"))
            if val is not None:
                linescores.append(int(round(val)))

        return {
            "id": team_id,
            "name_zh": name_zh,
            "short_zh": short_zh,
            "abbr": std_abbr,
            "record": overall or "0-0",
            "split_record": split_rec or "-",
            "last10": last10 or "-",
            "score": score_int,
            "linescores": linescores,
            "point_diff": st_extra.get("point_diff"),
            "ppg": st_extra.get("ppg"),
            "opp_ppg": st_extra.get("opp_ppg"),
            "streak": str(st_extra.get("streak", "")),
            "seed": str(st_extra.get("seed", "")),
        }

    @staticmethod
    def _match_team_injuries(
        team_info: dict[str, Any],
        injuries_map: dict[str, list[dict[str, str]]],
    ) -> list[dict[str, str]]:
        if not injuries_map:
            return []
        by_id = injuries_map.get(f"id:{team_info['id']}")
        if by_id is not None:
            return by_id
        return injuries_map.get(f"abbr:{team_info['abbr']}", [])

    @staticmethod
    def _extract_slate_date(data: dict[str, Any], requested_yyyymmdd: str | None) -> str:
        day_str = str((data.get("day") or {}).get("date", "")).strip()
        if len(day_str) == 10:
            return day_str
        if requested_yyyymmdd and len(requested_yyyymmdd) == 8:
            return f"{requested_yyyymmdd[:4]}-{requested_yyyymmdd[4:6]}-{requested_yyyymmdd[6:8]}"
        return datetime.now(TW_TZ).strftime("%Y-%m-%d")

    # ------------------------------------------------------------------
    # SQLite 快取降級（同時補翻舊版快取中的英文隊名與狀態）
    # ------------------------------------------------------------------
    def _fallback_to_cache(self, *, error_detail: str, fallback_time: str) -> FetchResult:
        cached_games, last_updated = self.db.load_latest_games(include_demo=False)
        if cached_games:
            localized = [localize_game_dict(g) for g in cached_games]
            return FetchResult(
                games=localized,
                source="sqlite_cache",
                message=(
                    f"無法連線 ESPN，已自動載入本機快取（共 {len(localized)} 場，"
                    f"快取時間：{last_updated or '未知'}）"
                ),
                updated_at=last_updated or fallback_time,
                error=error_detail,
            )

        return FetchResult(
            games=[],
            source="empty",
            message=(
                "無法連線 ESPN 且本機尚無歷史快取，請檢查網路或切換至「模擬模式 (Demo)」"
            ),
            updated_at=fallback_time,
            error=error_detail,
        )

    # ------------------------------------------------------------------
    # 模擬測試資料（全繁體中文、含已結束/進行中/未開賽與多莊家模擬賠率）
    # ------------------------------------------------------------------
    @staticmethod
    def get_demo_games() -> list[dict[str, Any]]:
        now_tw = datetime.now(TW_TZ)
        today_str = now_tw.strftime("%Y-%m-%d")
        now_ts = now_tw.strftime("%Y-%m-%d %H:%M:%S")

        return [
            {
                "game_id": "DEMO_DEN_LAL",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 10:00 (台灣時間)",
                "status": "尚未開賽 (模擬)",
                "home_team": "丹佛金塊",
                "home_abbr": "DEN",
                "home_record": "20-7",
                "home_home_record": "12-2",
                "home_last10": "8-2",
                "away_team": "洛杉磯湖人",
                "away_abbr": "LAL",
                "away_record": "16-11",
                "away_away_record": "6-7",
                "away_last10": "5-5",
                "home_b2b": False,
                "away_b2b": True,
                "ref_spread": -5.5,
                "ref_over_under": 231.5,
                "odds_details": "金塊 -5.5",
                "injuries": [
                    {
                        "side": "away",
                        "team": "湖人",
                        "abbr": "LAL",
                        "player": "Anthony Davis",
                        "position": "PF",
                        "status": "出戰成疑",
                        "status_en": "Questionable",
                        "comment": "左腳踝痠痛 (模擬)",
                    },
                    {
                        "side": "home",
                        "team": "金塊",
                        "abbr": "DEN",
                        "player": "Aaron Gordon",
                        "position": "PF",
                        "status": "每日觀察",
                        "status_en": "Day-To-Day",
                        "comment": "右小腿緊繃 (模擬)",
                    },
                ],
                "raw": {
                    "home_short": "金塊",
                    "away_short": "湖人",
                    "game_state": "pre",
                    "home_score": None,
                    "away_score": None,
                    "home_linescores": [],
                    "away_linescores": [],
                    "home_point_diff": 6.4,
                    "away_point_diff": 1.2,
                    "home_ppg": 118.2,
                    "away_ppg": 113.4,
                    "home_opp_ppg": 111.8,
                    "away_opp_ppg": 112.2,
                    "home_streak": "W4",
                    "away_streak": "L2",
                    "home_seed": "2",
                    "away_seed": "6",
                    "home_rest_days": 2,
                    "away_rest_days": 0,
                    "home_3in4": False,
                    "away_3in4": True,
                    "odds_provider": "Bet365 (模擬)",
                    "open_spread": -4.5,
                    "home_spread_odds": 1.91,
                    "away_spread_odds": 1.91,
                    "home_ml_odds": 1.44,
                    "away_ml_odds": 2.85,
                    "over_odds": 1.91,
                    "under_odds": 1.91,
                    "bookmakers": [
                        {
                            "bookmaker_key": "bet365",
                            "bookmaker": "Bet365 (模擬)",
                            "home_spread": -5.5,
                            "open_spread": -4.5,
                            "home_spread_odds": 1.91,
                            "away_spread_odds": 1.91,
                            "home_ml_odds": 1.44,
                            "away_ml_odds": 2.85,
                            "over_under": 231.5,
                            "over_odds": 1.91,
                            "under_odds": 1.91,
                            "source": "Demo",
                        },
                        {
                            "bookmaker_key": "pinnacle",
                            "bookmaker": "Pinnacle (平博・模擬)",
                            "home_spread": -5.5,
                            "open_spread": -5.0,
                            "home_spread_odds": 1.95,
                            "away_spread_odds": 1.93,
                            "home_ml_odds": 1.46,
                            "away_ml_odds": 2.90,
                            "over_under": 232.0,
                            "over_odds": 1.94,
                            "under_odds": 1.92,
                            "source": "Demo",
                        },
                        {
                            "bookmaker_key": "draftkings",
                            "bookmaker": "DraftKings (模擬)",
                            "home_spread": -6.0,
                            "open_spread": -5.0,
                            "home_spread_odds": 1.92,
                            "away_spread_odds": 1.90,
                            "home_ml_odds": 1.42,
                            "away_ml_odds": 2.95,
                            "over_under": 231.5,
                            "over_odds": 1.90,
                            "under_odds": 1.92,
                            "source": "Demo",
                        },
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
            {
                "game_id": "DEMO_BOS_NYK",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 08:30 (台灣時間)",
                "status": "第 3 節 04:18 (LIVE)",
                "home_team": "波士頓塞爾提克",
                "home_abbr": "BOS",
                "home_record": "22-5",
                "home_home_record": "13-1",
                "home_last10": "9-1",
                "away_team": "紐約尼克",
                "away_abbr": "NYK",
                "away_record": "18-9",
                "away_away_record": "8-6",
                "away_last10": "7-3",
                "home_b2b": True,
                "away_b2b": False,
                "ref_spread": -6.5,
                "ref_over_under": 224.0,
                "odds_details": "塞爾提克 -6.5",
                "injuries": [
                    {
                        "side": "home",
                        "team": "塞爾提克",
                        "abbr": "BOS",
                        "player": "Kristaps Porzingis",
                        "position": "C",
                        "status": "缺陣",
                        "status_en": "Out",
                        "comment": "背靠背輪休 (模擬)",
                    }
                ],
                "raw": {
                    "home_short": "塞爾提克",
                    "away_short": "尼克",
                    "game_state": "in",
                    "home_score": 84,
                    "away_score": 79,
                    "home_linescores": [31, 28, 25],
                    "away_linescores": [27, 29, 23],
                    "home_point_diff": 9.1,
                    "away_point_diff": 4.3,
                    "home_ppg": 120.4,
                    "away_ppg": 115.6,
                    "home_opp_ppg": 111.3,
                    "away_opp_ppg": 111.3,
                    "home_streak": "W5",
                    "away_streak": "W2",
                    "home_seed": "1",
                    "away_seed": "3",
                    "home_rest_days": 0,
                    "away_rest_days": 2,
                    "home_3in4": False,
                    "away_3in4": False,
                    "odds_provider": "Bet365 (模擬)",
                    "open_spread": -7.0,
                    "home_spread_odds": 1.90,
                    "away_spread_odds": 1.92,
                    "over_odds": 1.91,
                    "under_odds": 1.91,
                    "bookmakers": [
                        {
                            "bookmaker_key": "bet365",
                            "bookmaker": "Bet365 (模擬)",
                            "home_spread": -6.5,
                            "open_spread": -7.0,
                            "home_spread_odds": 1.90,
                            "away_spread_odds": 1.92,
                            "over_under": 224.0,
                            "over_odds": 1.91,
                            "under_odds": 1.91,
                            "source": "Demo",
                        },
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
            {
                "game_id": "DEMO_OKC_GSW",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 09:00 (台灣時間)",
                "status": "已結束",
                "home_team": "奧克拉荷馬雷霆",
                "home_abbr": "OKC",
                "home_record": "21-5",
                "home_home_record": "11-2",
                "home_last10": "8-2",
                "away_team": "金州勇士",
                "away_abbr": "GSW",
                "away_record": "15-11",
                "away_away_record": "7-6",
                "away_last10": "4-6",
                "home_b2b": False,
                "away_b2b": False,
                "ref_spread": -7.0,
                "ref_over_under": 226.5,
                "odds_details": "雷霆 -7.0",
                "injuries": [],
                "raw": {
                    "home_short": "雷霆",
                    "away_short": "勇士",
                    "game_state": "post",
                    "home_score": 118,
                    "away_score": 109,
                    "home_linescores": [29, 32, 27, 30],
                    "away_linescores": [26, 28, 29, 26],
                    "home_point_diff": 8.5,
                    "away_point_diff": 2.1,
                    "home_ppg": 117.0,
                    "away_ppg": 114.2,
                    "home_opp_ppg": 108.5,
                    "away_opp_ppg": 112.1,
                    "home_streak": "W3",
                    "away_streak": "L1",
                    "home_seed": "1",
                    "away_seed": "7",
                    "home_rest_days": 1,
                    "away_rest_days": 1,
                    "home_3in4": False,
                    "away_3in4": False,
                    "odds_provider": "DraftKings (模擬)",
                    "home_spread_odds": 1.91,
                    "away_spread_odds": 1.91,
                    "over_odds": 1.90,
                    "under_odds": 1.92,
                    "bookmakers": [
                        {
                            "bookmaker_key": "draftkings",
                            "bookmaker": "DraftKings (模擬)",
                            "home_spread": -7.0,
                            "home_spread_odds": 1.91,
                            "away_spread_odds": 1.91,
                            "over_under": 226.5,
                            "over_odds": 1.90,
                            "under_odds": 1.92,
                            "source": "Demo",
                        }
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
        ]


def localize_game_dict(game: dict[str, Any]) -> dict[str, Any]:
    """確保從舊快取讀出的賽程資料也全面轉為繁體中文隊名與狀態。"""
    g = dict(game)
    home_zh, home_abbr = config.translate_team_name(
        abbr=str(g.get("home_abbr", "")),
        en_name=str(g.get("home_team", "")),
        short=False,
    )
    away_zh, away_abbr = config.translate_team_name(
        abbr=str(g.get("away_abbr", "")),
        en_name=str(g.get("away_team", "")),
        short=False,
    )
    home_short, _ = config.translate_team_name(abbr=home_abbr, en_name=home_zh, short=True)
    away_short, _ = config.translate_team_name(abbr=away_abbr, en_name=away_zh, short=True)

    g["home_team"] = home_zh
    g["home_abbr"] = home_abbr
    g["away_team"] = away_zh
    g["away_abbr"] = away_abbr

    raw = dict(g.get("raw") or {})
    raw.setdefault("home_short", home_short)
    raw.setdefault("away_short", away_short)
    g["raw"] = raw

    g["status"] = config.translate_game_status(str(g.get("status", "")), state=str(raw.get("game_state", "")))
    if g.get("odds_details"):
        g["odds_details"] = config.translate_odds_details(str(g["odds_details"]))
    return g


def _calc_rest_and_fatigue(
    abbr: str,
    recent_schedule: dict[int, set[str]],
) -> tuple[int, bool, bool]:
    """依前 1~3 天出賽紀錄推算 (休兵天數, 是否 B2B, 是否 4 天內第 3 戰)。"""
    played_1 = abbr in recent_schedule.get(1, set())
    played_2 = abbr in recent_schedule.get(2, set())
    played_3 = abbr in recent_schedule.get(3, set())

    if played_1:
        rest_days = 0
    elif played_2:
        rest_days = 1
    elif played_3:
        rest_days = 2
    else:
        rest_days = 3  # 3 天以上充足休息

    games_in_prev_3 = int(played_1) + int(played_2) + int(played_3)
    is_three_in_four = games_in_prev_3 >= 2
    return rest_days, played_1, is_three_in_four


def _build_spread_label_zh(
    *,
    home_short: str,
    away_short: str,
    home_spread: float | None,
) -> str:
    if home_spread is None:
        return ""
    if home_spread == 0:
        return "平手盤 (PK)"
    if home_spread < 0:
        return f"{home_short} {home_spread:.1f}"
    return f"{away_short} {-home_spread:.1f}"


def _utc_iso_to_tw_str(iso_str: str) -> str:
    if not iso_str:
        return "時間未定"
    try:
        normalized = iso_str.replace("Z", "+00:00")
        dt_utc = datetime.fromisoformat(normalized)
        if dt_utc.tzinfo is None:
            dt_utc = dt_utc.replace(tzinfo=timezone.utc)
        dt_tw = dt_utc.astimezone(TW_TZ)
        return dt_tw.strftime("%Y-%m-%d %H:%M (台灣時間)")
    except ValueError:
        return iso_str


def _safe_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None
