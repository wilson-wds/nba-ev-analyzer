"""歐洲足球四大聯賽（英超／西甲／德甲／義甲）ESPN 即時比分、積分榜與多莊家盤口抓取模組。

支援：
- eng.1：英超（Premier League）
- esp.1：西甲（La Liga）
- ger.1：德甲（Bundesliga）
- ita.1：義甲（Serie A）
- soccer_all：同時並行抓取四大聯賽並依狀態與開賽時間排序。
"""

from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta, timezone
from typing import Any

import requests

import config
from database import DatabaseManager
from scrapers.nba_fetcher import FetchResult, _safe_float, _utc_iso_to_tw_str
from scrapers.odds_fetcher import (
    MultiBookOddsFetcher,
    merge_bookmakers,
    parse_espn_bookmaker_odds,
)
from scrapers.tw_json_loader import load_tw_parlay_games

logger = logging.getLogger(__name__)
TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


class SoccerFetcher:
    """封裝歐洲足球四大聯賽 ESPN 即時比分、積分榜進失球、盤口與 SQLite 離線降級。"""

    def __init__(
        self,
        db: DatabaseManager | None = None,
        session: requests.Session | None = None,
    ) -> None:
        self.db = db or DatabaseManager()
        self.session = session or requests.Session()
        self.multi_odds = MultiBookOddsFetcher(session=self.session)

    def fetch_games(
        self,
        *,
        league: str = "soccer_all",
        upcoming: bool = False,
        use_demo: bool = False,
        prefer_tw_json: bool = True,
    ) -> FetchResult:
        """抓取單一或全部四大聯賽賽程與盤口（預設優先讀取台灣運彩過 2 關 JSON，異常或過期自動降級 ESPN）。"""
        now_tw = datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")

        if use_demo:
            demo = self.get_demo_games(league=league)
            self.db.save_games(demo, is_demo=True)
            self.db.settle_logs_from_games(demo)
            return FetchResult(
                games=demo,
                source="demo",
                message=f"已載入足球四大聯賽模擬資料（共 {len(demo)} 場，含英超/西甲/德甲/義甲）",
                updated_at=now_tw,
            )

        if prefer_tw_json and not upcoming:
            tw_games, tw_updated, skip_reason = load_tw_parlay_games(
                sport="soccer",
                league_slug=None if league == "soccer_all" else league,
            )
            if tw_games and skip_reason is None:
                self.db.save_games(tw_games, is_demo=False)
                self.db.save_odds_snapshots(tw_games, is_demo=False)
                settled = self.db.settle_logs_from_games(tw_games)
                settled_tag = f" ｜ 自動對獎 {settled} 筆" if settled > 0 else ""
                upd_short = tw_updated[:16] if tw_updated else now_tw[:16]
                return FetchResult(
                    games=tw_games,
                    source="tw_parlay_json",
                    message=f"已載入台灣運彩過 2 關賽事共 {len(tw_games)} 場（情報更新時間：{upd_short}）{settled_tag}",
                    updated_at=tw_updated or now_tw,
                )
            if skip_reason:
                logger.info("足球台灣運彩 JSON 未啟用（%s），自動降級使用 ESPN 國際盤抓取。", skip_reason)

        target_slugs = (
            list(config.SOCCER_LEAGUE_ORDER)
            if league == "soccer_all" or league not in config.SOCCER_LEAGUES
            else [league]
        )
        odds_api_key = self.db.get_setting("the_odds_api_key", "").strip()

        all_games: list[dict[str, Any]] = []
        warnings: list[str] = []
        any_ok = False

        try:
            with ThreadPoolExecutor(max_workers=min(4, len(target_slugs))) as pool:
                futures = [
                    pool.submit(
                        self._fetch_single_league,
                        slug=slug,
                        upcoming=upcoming,
                        odds_api_key=odds_api_key,
                        updated_at=now_tw,
                    )
                    for slug in target_slugs
                ]
                for fut in futures:
                    ok, league_games, warn = fut.result()
                    if ok:
                        any_ok = True
                    if league_games:
                        all_games.extend(league_games)
                    if warn:
                        warnings.append(warn)

            if not any_ok:
                raise RuntimeError("所有目標聯賽皆連線失敗")

            # 排序：進行中 (in) -> 未開賽 (pre) -> 已完場 (post)，同類依時間排序
            state_order = {"in": 0, "pre": 1, "post": 2}
            all_games.sort(
                key=lambda g: (
                    state_order.get(str((g.get("raw") or {}).get("game_state", "pre")), 1),
                    str(g.get("start_time_tw", "")),
                    str(g.get("game_id", "")),
                )
            )

            if all_games:
                self.db.save_games(all_games, is_demo=False)
                self.db.save_odds_snapshots(all_games, is_demo=False)
                settled = self.db.settle_logs_from_games(all_games)
                live_cnt = sum(1 for g in all_games if (g.get("raw") or {}).get("game_state") == "in")
                final_cnt = sum(1 for g in all_games if (g.get("raw") or {}).get("game_state") == "post")
                label = "足球四大聯賽" if len(target_slugs) > 1 else str(config.SOCCER_LEAGUES[target_slugs[0]]["name_zh"])
                mode_tag = "近期預告盤口" if upcoming else "本輪即時比分"
                settled_tag = f" ｜ 自動對獎 {settled} 筆" if settled > 0 else ""
                warn_tag = f"（{warnings[0]}）" if warnings else ""
                msg = (
                    f"已更新 {label} {mode_tag}共 {len(all_games)} 場"
                    f"（進行中 {live_cnt} / 完場 {final_cnt}）{settled_tag}{warn_tag} ｜ {now_tw}"
                )
            else:
                label = "足球四大聯賽" if len(target_slugs) > 1 else str(config.SOCCER_LEAGUES[target_slugs[0]]["name_zh"])
                msg = f"ESPN 目前無 {label} 排定賽程（可切換「明日/近期盤口」或「模擬模式」）"

            return FetchResult(
                games=all_games,
                source="espn_live",
                message=msg,
                updated_at=now_tw,
            )
        except Exception as exc:
            err_msg = f"{type(exc).__name__}: {exc}"
            logger.warning("足球 ESPN 抓取失敗，降級讀取本機快取：%s", err_msg)
            cached, last_ts = self.db.load_latest_games(
                include_demo=False,
                sport="soccer",
                league_slug=None if len(target_slugs) > 1 else target_slugs[0],
            )
            if cached:
                return FetchResult(
                    games=cached,
                    source="sqlite_cache",
                    message=f"無法連線 ESPN，已載入足球快取（共 {len(cached)} 場，時間：{last_ts or '未知'}）",
                    updated_at=last_ts or now_tw,
                    error=err_msg,
                )
            return FetchResult(
                games=[],
                source="empty",
                message="無法連線 ESPN 且尚無足球快取，請檢查網路或切換「模擬模式 (Demo)」",
                updated_at=now_tw,
                error=err_msg,
            )

    def _fetch_single_league(
        self,
        *,
        slug: str,
        upcoming: bool,
        odds_api_key: str,
        updated_at: str,
    ) -> tuple[bool, list[dict[str, Any]], str | None]:
        league_cfg = config.SOCCER_LEAGUES[slug]
        sb_url = config.ESPN_SOCCER_SCOREBOARD_TMPL.format(league=slug)

        try:
            sb_data = self._get_json(sb_url)
            if not isinstance(sb_data, dict):
                return False, [], None

            events: list[dict[str, Any]] = []
            if upcoming:
                # 從 ESPN calendar 取出未來 3 個比賽日並並行抓取，確保週末/週中下一輪一定有盤口
                next_dates = self._extract_next_calendar_dates(sb_data, max_days=3)
                seen_ids: set[str] = set()
                # 先保留預設 scoreboard 中的未開賽賽事
                for ev in sb_data.get("events") or []:
                    st = str(((ev.get("status") or {}).get("type") or {}).get("state", "")).lower()
                    eid = str(ev.get("id", ""))
                    if st == "pre" and eid and eid not in seen_ids:
                        seen_ids.add(eid)
                        events.append(ev)
                for ymd in next_dates:
                    try:
                        d_json = self._get_json(sb_url, params={"dates": ymd})
                        for ev in (d_json.get("events") or []) if isinstance(d_json, dict) else []:
                            eid = str(ev.get("id", ""))
                            if eid and eid not in seen_ids:
                                seen_ids.add(eid)
                                events.append(ev)
                    except Exception:
                        continue
            else:
                events = list(sb_data.get("events") or [])
                # 若今日無賽事，自動抓下一個最近比賽日避免畫面全空
                if not events:
                    next_dates = self._extract_next_calendar_dates(sb_data, max_days=1)
                    if next_dates:
                        try:
                            d_json = self._get_json(sb_url, params={"dates": next_dates[0]})
                            if isinstance(d_json, dict):
                                events = list(d_json.get("events") or [])
                        except Exception:
                            pass

            with ThreadPoolExecutor(max_workers=2) as pool:
                fut_st = pool.submit(self._fetch_standings_safe, slug)
                fut_odds = pool.submit(
                    self.multi_odds.fetch_odds_map,
                    odds_api_key,
                    sport_key=str(league_cfg["odds_sport"]),
                    is_soccer=True,
                )
                standings_map = fut_st.result()
                multi_odds_map, warn = fut_odds.result()

            games: list[dict[str, Any]] = []
            for ev in events:
                parsed = self._parse_event(
                    event=ev,
                    slug=slug,
                    league_name=str(league_cfg["name_zh"]),
                    standings_map=standings_map,
                    multi_odds_map=multi_odds_map,
                    updated_at=updated_at,
                )
                if parsed is not None:
                    games.append(parsed)
            return True, games, warn
        except Exception as exc:
            logger.warning("抓取足球聯賽 %s 失敗：%s", slug, exc)
            return False, [], None

    def fetch_game_detail(self, game_id: str, league_slug: str) -> dict[str, Any]:
        """抓取單場足球進階數據（射門、射正、控球率、角球、犯規、黃紅牌、pickcenter 補充盤口）。"""
        if not game_id or game_id.startswith("DEMO_") or league_slug not in config.SOCCER_LEAGUES:
            return {}
        try:
            url = config.ESPN_SOCCER_SUMMARY_TMPL.format(league=league_slug)
            data = self._get_json(url, params={"event": game_id})
            if not isinstance(data, dict):
                return {}

            team_stats: dict[str, dict[str, str]] = {}
            for entry in (data.get("boxscore") or {}).get("teams") or []:
                t_obj = entry.get("team") or {}
                abbr = str(t_obj.get("abbreviation", "")).upper().strip()
                stats_dict: dict[str, str] = {}
                for st in entry.get("statistics") or []:
                    nm = str(st.get("name", "")).strip()
                    val = str(st.get("displayValue", "")).strip()
                    if nm and val:
                        stats_dict[nm] = val
                if abbr:
                    team_stats[abbr] = stats_dict

            pickcenter = data.get("pickcenter") or []
            summary_books = parse_espn_bookmaker_odds(pickcenter) if pickcenter else []

            return {
                "sport": "soccer",
                "team_stats": team_stats,
                "summary_bookmakers": summary_books,
            }
        except Exception as exc:
            logger.warning("抓取足球單場詳情失敗 (%s/%s): %s", league_slug, game_id, exc)
            return {}

    def fetch_event_final_score(
        self,
        *,
        sport: str,
        league_slug: str,
        game_id: str,
    ) -> tuple[int, int, str] | None:
        """依 sport / league_slug / game_id 查詢 ESPN 單場最終比分（供歷史紀錄自動對獎）。"""
        if not game_id or game_id.startswith("DEMO_"):
            return None
        try:
            if sport == "soccer" and league_slug in config.SOCCER_LEAGUES:
                url = config.ESPN_SOCCER_SUMMARY_TMPL.format(league=league_slug)
            else:
                url = config.ESPN_SUMMARY_URL
            data = self._get_json(url, params={"event": game_id})
            if not isinstance(data, dict):
                return None

            header = data.get("header") or {}
            comp = ((header.get("competitions") or [None])[0]) or {}
            status_type = (comp.get("status") or {}).get("type") or {}
            state = str(status_type.get("state", "")).lower()
            if state != "post":
                return None

            h_score: int | None = None
            a_score: int | None = None
            for c in comp.get("competitors") or []:
                sc = c.get("score")
                if sc in (None, ""):
                    continue
                val = int(round(float(sc)))
                if c.get("homeAway") == "home":
                    h_score = val
                elif c.get("homeAway") == "away":
                    a_score = val
            if h_score is None or a_score is None:
                return None

            raw_st = str(status_type.get("shortDetail") or status_type.get("description") or "")
            st_zh = (
                config.translate_soccer_status(raw_st, state="post")
                if sport == "soccer"
                else config.translate_game_status(raw_st, state="post")
            )
            return h_score, a_score, st_zh
        except Exception as exc:
            logger.warning("自動對獎查詢賽果失敗 (%s/%s): %s", sport, game_id, exc)
            return None

    # ------------------------------------------------------------------
    # 內部輔助方法
    # ------------------------------------------------------------------
    def _get_json(self, url: str, *, params: dict[str, Any] | None = None) -> Any:
        resp = self.session.get(
            url,
            params=params,
            headers=config.REQUEST_HEADERS,
            timeout=config.REQUEST_TIMEOUT,
        )
        resp.raise_for_status()
        return resp.json()

    @staticmethod
    def _extract_next_calendar_dates(sb_data: dict[str, Any], *, max_days: int = 3) -> list[str]:
        leagues = sb_data.get("leagues") or []
        cal = (leagues[0].get("calendar") or []) if leagues and isinstance(leagues[0], dict) else []
        today_utc = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        dates: list[str] = []
        for entry in cal:
            d_str = str(entry)[:10]
            if len(d_str) == 10 and d_str >= today_utc:
                ymd = d_str.replace("-", "")
                if ymd not in dates:
                    dates.append(ymd)
                if len(dates) >= max_days:
                    break
        return dates

    def _fetch_standings_safe(self, slug: str) -> dict[str, dict[str, Any]]:
        """抓取該聯賽積分榜（名次、積分、勝平負、場均進球、場均失球、場均淨勝球）。"""
        res: dict[str, dict[str, Any]] = {}
        try:
            url = config.ESPN_SOCCER_STANDINGS_TMPL.format(league=slug)
            data = self._get_json(url)
            if not isinstance(data, dict):
                return res
            for child in data.get("children") or []:
                entries = (child.get("standings") or {}).get("entries") or []
                for ent in entries:
                    t = ent.get("team") or {}
                    en_name = str(t.get("displayName", "")).strip()
                    abbr = str(t.get("abbreviation", "")).upper().strip()
                    tid = str(t.get("id", "")).strip()
                    vals: dict[str, float | str] = {}
                    for st in ent.get("stats") or []:
                        nm = str(st.get("name", "")).lower()
                        if nm in ("gamesplayed", "wins", "ties", "losses", "points", "pointsfor", "pointsagainst", "pointdifferential", "rank"):
                            v = _safe_float(st.get("value"))
                            if v is not None:
                                vals[nm] = v
                        elif nm == "overall":
                            vals["overall"] = str(st.get("displayValue", "")).strip()

                    gp = float(vals.get("gamesplayed") or 0)
                    gf = float(vals.get("pointsfor") or 0)
                    ga = float(vals.get("pointsagainst") or 0)
                    gd = float(vals.get("pointdifferential") or (gf - ga))
                    pts = int(vals.get("points") or 0)
                    rank = int(vals.get("rank") or 0)
                    w = int(vals.get("wins") or 0)
                    d = int(vals.get("ties") or 0)
                    l = int(vals.get("losses") or 0)
                    avg_gf = round(gf / gp, 2) if gp > 0 else None
                    avg_ga = round(ga / gp, 2) if gp > 0 else None
                    avg_gd = round(gd / gp, 2) if gp > 0 else None

                    info = {
                        "gp": int(gp),
                        "points": pts,
                        "rank": str(rank) if rank > 0 else "",
                        "record": f"{w}勝{d}平{l}負" if gp > 0 else str(vals.get("overall") or "-"),
                        "wdl": f"{w}-{d}-{l}",
                        "gf": int(gf),
                        "ga": int(ga),
                        "gd": int(gd),
                        "avg_gf": avg_gf,
                        "avg_ga": avg_ga,
                        "avg_gd": avg_gd,
                    }
                    if tid:
                        res[f"id:{tid}"] = info
                    if abbr:
                        res[f"abbr:{abbr}"] = info
                    if en_name:
                        res[f"name:{en_name.lower()}"] = info
        except Exception as exc:
            logger.warning("抓取足球積分榜失敗 (%s): %s", slug, exc)
        return res

    def _parse_event(
        self,
        *,
        event: dict[str, Any],
        slug: str,
        league_name: str,
        standings_map: dict[str, dict[str, Any]],
        multi_odds_map: dict[tuple[str, str], list[dict[str, Any]]],
        updated_at: str,
    ) -> dict[str, Any] | None:
        try:
            game_id = str(event.get("id", "")).strip()
            comps = event.get("competitions") or []
            if not game_id or not comps:
                return None
            comp = comps[0]
            competitors = comp.get("competitors") or []
            h_comp = next((c for c in competitors if c.get("homeAway") == "home"), None)
            a_comp = next((c for c in competitors if c.get("homeAway") == "away"), None)
            if not h_comp or not a_comp:
                return None

            h_info = self._extract_team(h_comp, standings_map)
            a_info = self._extract_team(a_comp, standings_map)

            start_iso = str(event.get("date", ""))
            start_tw = _utc_iso_to_tw_str(start_iso)
            game_date = start_tw[:10] if len(start_tw) >= 10 and start_tw[4] == "-" else datetime.now(TW_TZ).strftime("%Y-%m-%d")

            st_obj = event.get("status") or {}
            st_type = st_obj.get("type") or {}
            game_state = str(st_type.get("state", "pre")).lower()
            raw_st = str(st_type.get("shortDetail") or st_type.get("description") or "")
            status_zh = config.translate_soccer_status(raw_st, state=game_state)

            espn_books = parse_espn_bookmaker_odds(comp.get("odds"))
            ext_books = multi_odds_map.get((a_info["short_zh"], h_info["short_zh"]), [])
            bookmakers = merge_bookmakers(ext_books, espn_books)

            primary = bookmakers[0] if bookmakers else {}
            ref_spread = primary.get("home_spread")
            ref_ou = primary.get("over_under")

            # 盤口繁中摘要（若無讓球盤則顯示大小球或 1X2 主勝賠率）
            if ref_spread is not None:
                if ref_spread == 0:
                    odds_details = f"[{league_name}] 平手盤 (0)"
                elif ref_spread < 0:
                    odds_details = f"[{league_name}] {h_info['short_zh']} {ref_spread:+.2g}"
                else:
                    odds_details = f"[{league_name}] {a_info['short_zh']} {-ref_spread:+.2g}"
            elif ref_ou is not None:
                odds_details = f"[{league_name}] 大小球 {ref_ou:.1f}"
            elif primary.get("home_ml_odds"):
                odds_details = f"[{league_name}] 主勝 {primary['home_ml_odds']:.2f}"
            else:
                odds_details = f"[{league_name}] 盤口未開"

            return {
                "game_id": game_id,
                "sport": "soccer",
                "league_slug": slug,
                "league_name": league_name,
                "game_date": game_date,
                "start_time_tw": start_tw,
                "status": status_zh,
                "home_team": h_info["name_zh"],
                "home_abbr": h_info["abbr"],
                "home_record": h_info["record"],
                "home_home_record": f"{h_info['points']}分" if h_info["points"] is not None else "-",
                "home_last10": h_info["form"] or "-",
                "away_team": a_info["name_zh"],
                "away_abbr": a_info["abbr"],
                "away_record": a_info["record"],
                "away_away_record": f"{a_info['points']}分" if a_info["points"] is not None else "-",
                "away_last10": a_info["form"] or "-",
                "home_b2b": False,
                "away_b2b": False,
                "ref_spread": ref_spread,
                "ref_over_under": ref_ou,
                "odds_details": odds_details,
                "injuries": [],
                "raw": {
                    "sport": "soccer",
                    "league_slug": slug,
                    "league_name": league_name,
                    "home_short": h_info["short_zh"],
                    "away_short": a_info["short_zh"],
                    "game_state": game_state,
                    "clock": str(st_obj.get("displayClock") or ""),
                    "home_score": h_info["score"],
                    "away_score": a_info["score"],
                    "home_linescores": [],
                    "away_linescores": [],
                    "home_ppg": h_info["avg_gf"],
                    "away_ppg": a_info["avg_gf"],
                    "home_opp_ppg": h_info["avg_ga"],
                    "away_opp_ppg": a_info["avg_ga"],
                    "home_point_diff": h_info["avg_gd"],
                    "away_point_diff": a_info["avg_gd"],
                    "home_points": h_info["points"],
                    "away_points": a_info["points"],
                    "home_form": h_info["form"],
                    "away_form": a_info["form"],
                    "home_seed": h_info["rank"],
                    "away_seed": a_info["rank"],
                    "home_streak": "",
                    "away_streak": "",
                    "home_rest_days": None,
                    "away_rest_days": None,
                    "home_3in4": False,
                    "away_3in4": False,
                    "bookmakers": bookmakers,
                    "odds_provider": primary.get("bookmaker", ""),
                    "open_spread": primary.get("open_spread"),
                    "home_spread_odds": primary.get("home_spread_odds"),
                    "away_spread_odds": primary.get("away_spread_odds"),
                    "home_ml_odds": primary.get("home_ml_odds"),
                    "draw_ml_odds": primary.get("draw_ml_odds"),
                    "away_ml_odds": primary.get("away_ml_odds"),
                    "over_odds": primary.get("over_odds"),
                    "under_odds": primary.get("under_odds"),
                },
                "is_demo": False,
                "updated_at": updated_at,
            }
        except Exception as exc:
            logger.warning("解析足球單場賽事失敗：%s", exc)
            return None

    @staticmethod
    def _extract_team(comp_team: dict[str, Any], standings_map: dict[str, dict[str, Any]]) -> dict[str, Any]:
        team = comp_team.get("team") or {}
        tid = str(team.get("id", "")).strip()
        en_name = str(team.get("displayName") or team.get("shortDisplayName") or "").strip()
        raw_abbr = str(team.get("abbreviation", "")).upper().strip()
        name_zh, std_abbr = config.translate_soccer_team_name(abbr=raw_abbr, en_name=en_name, short=False)
        short_zh, _ = config.translate_soccer_team_name(abbr=raw_abbr, en_name=en_name, short=True)

        st = (
            standings_map.get(f"id:{tid}")
            or standings_map.get(f"abbr:{std_abbr}")
            or standings_map.get(f"name:{en_name.lower()}")
            or {}
        )
        rec_summary = ""
        for r in comp_team.get("records") or []:
            if str(r.get("type", "")).lower() == "total":
                rec_summary = str(r.get("summary", "")).strip()
                break

        raw_score = comp_team.get("score")
        score_int: int | None = None
        if raw_score not in (None, ""):
            try:
                score_int = int(round(float(raw_score)))
            except (ValueError, TypeError):
                score_int = None

        return {
            "id": tid,
            "name_zh": name_zh,
            "short_zh": short_zh,
            "abbr": std_abbr,
            "score": score_int,
            "form": str(comp_team.get("form") or "").upper().strip(),
            "record": st.get("record") or rec_summary or "-",
            "points": st.get("points"),
            "rank": str(st.get("rank") or ""),
            "avg_gf": st.get("avg_gf"),
            "avg_ga": st.get("avg_ga"),
            "avg_gd": st.get("avg_gd"),
        }

    @staticmethod
    def get_demo_games(league: str = "soccer_all") -> list[dict[str, Any]]:
        """提供四大聯賽繁中模擬賽事（英超/西甲/德甲/義甲），離線亦可測試完整足球泊松模型與自動對獎。"""
        now_tw = datetime.now(TW_TZ)
        today_str = now_tw.strftime("%Y-%m-%d")
        now_ts = now_tw.strftime("%Y-%m-%d %H:%M:%S")

        all_demo = [
            {
                "game_id": "DEMO_EPL_ARS_MNC",
                "sport": "soccer",
                "league_slug": "eng.1",
                "league_name": "英超",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 23:30 (台灣時間)",
                "status": "尚未開賽 (模擬)",
                "home_team": "兵工廠",
                "home_abbr": "ARS",
                "home_record": "11勝3平2負",
                "home_home_record": "36分",
                "home_last10": "WWDWW",
                "away_team": "曼徹斯特城",
                "away_abbr": "MNC",
                "away_record": "9勝4平3負",
                "away_away_record": "31分",
                "away_last10": "WLWDD",
                "home_b2b": False,
                "away_b2b": True,
                "ref_spread": -0.5,
                "ref_over_under": 2.5,
                "odds_details": "[英超] 兵工廠 -0.5",
                "injuries": [],
                "raw": {
                    "sport": "soccer",
                    "league_slug": "eng.1",
                    "league_name": "英超",
                    "home_short": "兵工廠",
                    "away_short": "曼城",
                    "game_state": "pre",
                    "home_score": None,
                    "away_score": None,
                    "home_linescores": [],
                    "away_linescores": [],
                    "home_ppg": 2.15,
                    "away_ppg": 1.88,
                    "home_opp_ppg": 0.88,
                    "away_opp_ppg": 1.19,
                    "home_point_diff": 1.27,
                    "away_point_diff": 0.69,
                    "home_points": 36,
                    "away_points": 31,
                    "home_form": "WWDWW",
                    "away_form": "WLWDD",
                    "home_seed": "1",
                    "away_seed": "3",
                    "odds_provider": "Bet365 (模擬)",
                    "home_spread_odds": 2.02,
                    "away_spread_odds": 1.88,
                    "home_ml_odds": 2.02,
                    "draw_ml_odds": 3.45,
                    "away_ml_odds": 3.70,
                    "over_odds": 1.92,
                    "under_odds": 1.92,
                    "bookmakers": [
                        {
                            "bookmaker_key": "pinnacle",
                            "bookmaker": "Pinnacle (平博・模擬)",
                            "home_spread": -0.5,
                            "home_spread_odds": 2.06,
                            "away_spread_odds": 1.86,
                            "home_ml_odds": 2.06,
                            "draw_ml_odds": 3.55,
                            "away_ml_odds": 3.75,
                            "over_under": 2.5,
                            "over_odds": 1.95,
                            "under_odds": 1.93,
                        },
                        {
                            "bookmaker_key": "bet365",
                            "bookmaker": "Bet365 (模擬)",
                            "home_spread": -0.5,
                            "home_spread_odds": 2.02,
                            "away_spread_odds": 1.88,
                            "home_ml_odds": 2.02,
                            "draw_ml_odds": 3.45,
                            "away_ml_odds": 3.70,
                            "over_under": 2.5,
                            "over_odds": 1.92,
                            "under_odds": 1.92,
                        },
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
            {
                "game_id": "DEMO_LIGA_RMA_BAR",
                "sport": "soccer",
                "league_slug": "esp.1",
                "league_name": "西甲",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 04:00 (台灣時間)",
                "status": "進行中 64' (LIVE)",
                "home_team": "皇家馬德里",
                "home_abbr": "RMA",
                "home_record": "11勝3平2負",
                "home_home_record": "36分",
                "home_last10": "WWWDW",
                "away_team": "巴塞隆納",
                "away_abbr": "BAR",
                "away_record": "12勝2平2負",
                "away_away_record": "38分",
                "away_last10": "WWWWL",
                "home_b2b": False,
                "away_b2b": False,
                "ref_spread": -0.5,
                "ref_over_under": 3.0,
                "odds_details": "[西甲] 皇馬 -0.5",
                "injuries": [],
                "raw": {
                    "sport": "soccer",
                    "league_slug": "esp.1",
                    "league_name": "西甲",
                    "home_short": "皇馬",
                    "away_short": "巴薩",
                    "game_state": "in",
                    "home_score": 2,
                    "away_score": 1,
                    "home_linescores": [],
                    "away_linescores": [],
                    "home_ppg": 2.19,
                    "away_ppg": 2.44,
                    "home_opp_ppg": 0.94,
                    "away_opp_ppg": 1.06,
                    "home_point_diff": 1.25,
                    "away_point_diff": 1.38,
                    "home_points": 36,
                    "away_points": 38,
                    "home_form": "WWWDW",
                    "away_form": "WWWWL",
                    "home_seed": "2",
                    "away_seed": "1",
                    "odds_provider": "Bet365 (模擬)",
                    "home_spread_odds": 2.15,
                    "away_spread_odds": 1.78,
                    "home_ml_odds": 2.15,
                    "draw_ml_odds": 3.60,
                    "away_ml_odds": 3.10,
                    "over_odds": 1.88,
                    "under_odds": 1.98,
                    "bookmakers": [
                        {
                            "bookmaker_key": "bet365",
                            "bookmaker": "Bet365 (模擬)",
                            "home_spread": -0.5,
                            "home_spread_odds": 2.15,
                            "away_spread_odds": 1.78,
                            "home_ml_odds": 2.15,
                            "draw_ml_odds": 3.60,
                            "away_ml_odds": 3.10,
                            "over_under": 3.0,
                            "over_odds": 1.88,
                            "under_odds": 1.98,
                        },
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
            {
                "game_id": "DEMO_BUN_MUN_DOR",
                "sport": "soccer",
                "league_slug": "ger.1",
                "league_name": "德甲",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 01:30 (台灣時間)",
                "status": "尚未開賽 (模擬)",
                "home_team": "拜仁慕尼黑",
                "home_abbr": "MUN",
                "home_record": "11勝2平1負",
                "home_home_record": "35分",
                "home_last10": "WWWWW",
                "away_team": "多特蒙德",
                "away_abbr": "DOR",
                "away_record": "8勝3平3負",
                "away_away_record": "27分",
                "away_last10": "WDLWW",
                "home_b2b": False,
                "away_b2b": False,
                "ref_spread": -1.5,
                "ref_over_under": 3.5,
                "odds_details": "[德甲] 拜仁 -1.5",
                "injuries": [],
                "raw": {
                    "sport": "soccer",
                    "league_slug": "ger.1",
                    "league_name": "德甲",
                    "home_short": "拜仁",
                    "away_short": "多特",
                    "game_state": "pre",
                    "home_score": None,
                    "away_score": None,
                    "home_linescores": [],
                    "away_linescores": [],
                    "home_ppg": 2.86,
                    "away_ppg": 1.93,
                    "home_opp_ppg": 0.93,
                    "away_opp_ppg": 1.43,
                    "home_point_diff": 1.93,
                    "away_point_diff": 0.50,
                    "home_points": 35,
                    "away_points": 27,
                    "home_form": "WWWWW",
                    "away_form": "WDLWW",
                    "home_seed": "1",
                    "away_seed": "4",
                    "odds_provider": "DraftKings (模擬)",
                    "home_spread_odds": 2.05,
                    "away_spread_odds": 1.85,
                    "home_ml_odds": 1.42,
                    "draw_ml_odds": 4.80,
                    "away_ml_odds": 6.50,
                    "over_odds": 1.95,
                    "under_odds": 1.90,
                    "bookmakers": [
                        {
                            "bookmaker_key": "draftkings",
                            "bookmaker": "DraftKings (模擬)",
                            "home_spread": -1.5,
                            "home_spread_odds": 2.05,
                            "away_spread_odds": 1.85,
                            "home_ml_odds": 1.42,
                            "draw_ml_odds": 4.80,
                            "away_ml_odds": 6.50,
                            "over_under": 3.5,
                            "over_odds": 1.95,
                            "under_odds": 1.90,
                        },
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
            {
                "game_id": "DEMO_SER_INT_MIL",
                "sport": "soccer",
                "league_slug": "ita.1",
                "league_name": "義甲",
                "game_date": today_str,
                "start_time_tw": f"{today_str} 03:45 (台灣時間)",
                "status": "完場",
                "home_team": "國際米蘭",
                "home_abbr": "INT",
                "home_record": "11勝3平2負",
                "home_home_record": "36分",
                "home_last10": "WDWWW",
                "away_team": "AC米蘭",
                "away_abbr": "MIL",
                "away_record": "8勝4平4負",
                "away_away_record": "28分",
                "away_last10": "LDWWL",
                "home_b2b": False,
                "away_b2b": False,
                "ref_spread": -0.5,
                "ref_over_under": 2.5,
                "odds_details": "[義甲] 國米 -0.5",
                "injuries": [],
                "raw": {
                    "sport": "soccer",
                    "league_slug": "ita.1",
                    "league_name": "義甲",
                    "home_short": "國米",
                    "away_short": "AC米蘭",
                    "game_state": "post",
                    "home_score": 2,
                    "away_score": 0,
                    "home_linescores": [],
                    "away_linescores": [],
                    "home_ppg": 2.12,
                    "away_ppg": 1.62,
                    "home_opp_ppg": 0.88,
                    "away_opp_ppg": 1.19,
                    "home_point_diff": 1.24,
                    "away_point_diff": 0.43,
                    "home_points": 36,
                    "away_points": 28,
                    "home_form": "WDWWW",
                    "away_form": "LDWWL",
                    "home_seed": "1",
                    "away_seed": "5",
                    "odds_provider": "Bet365 (模擬)",
                    "home_spread_odds": 1.88,
                    "away_spread_odds": 2.02,
                    "home_ml_odds": 1.88,
                    "draw_ml_odds": 3.50,
                    "away_ml_odds": 4.10,
                    "over_odds": 1.90,
                    "under_odds": 1.95,
                    "bookmakers": [
                        {
                            "bookmaker_key": "bet365",
                            "bookmaker": "Bet365 (模擬)",
                            "home_spread": -0.5,
                            "home_spread_odds": 1.88,
                            "away_spread_odds": 2.02,
                            "home_ml_odds": 1.88,
                            "draw_ml_odds": 3.50,
                            "away_ml_odds": 4.10,
                            "over_under": 2.5,
                            "over_odds": 1.90,
                            "under_odds": 1.95,
                        },
                    ],
                },
                "is_demo": True,
                "updated_at": now_ts,
            },
        ]
        if league in config.SOCCER_LEAGUES:
            return [g for g in all_demo if g["league_slug"] == league]
        return all_demo
