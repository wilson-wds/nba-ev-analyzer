"""NBA 即時比分與運彩期望值分析儀 — 手機版 PWA 後端伺服器（FastAPI）。

100% 共用桌面版核心（config / database / scrapers / engine），
同時支援：
1. 本機 Wi-Fi 區網手機直接開啟（執行 start_mobile_web.bat）
2. 雲端一鍵部署（Render / Zeabur / Railway），iOS 與 Android 皆可「加入主畫面」全螢幕使用。
"""

from __future__ import annotations

import logging
import os
import socket
import sys
import time
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

# 確保無論從哪個目錄啟動都能匯入專案核心模組
ROOT_DIR = Path(__file__).resolve().parent.parent
if str(ROOT_DIR) not in sys.path:
    sys.path.insert(0, str(ROOT_DIR))

import config  # noqa: E402
from database import DatabaseManager  # noqa: E402
from engine.predictor import (  # noqa: E402
    estimate_injury_suggestion,
    evaluate_bookmakers,
    evaluate_from_game_dict,
    format_betting_copy_text,
)
from engine.report_exporter import (  # noqa: E402
    build_daily_slate_a4_html,
    build_single_game_a4_html,
)
from scrapers.nba_fetcher import NBAFetcher  # noqa: E402
from scrapers.soccer_fetcher import SoccerFetcher  # noqa: E402

logger = logging.getLogger("nba_mobile_web")
TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))

STATIC_DIR = Path(__file__).resolve().parent / "static"

app = FastAPI(
    title=f"{config.APP_TITLE}（手機版 PWA）",
    version=config.APP_VERSION,
)

# 共用實例與輕量記憶體快取（避免多裝置短時間重複請求 ESPN）
db = DatabaseManager()
fetcher = NBAFetcher(db=db)
soccer_fetcher = SoccerFetcher(db=db)

_SLATE_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_DETAIL_CACHE: dict[str, tuple[float, dict[str, Any]]] = {}
_GAME_INDEX: dict[str, dict[str, Any]] = {}
SLATE_TTL_SECONDS = 25.0
DETAIL_TTL_SECONDS = 300.0


# ---------------------------------------------------------------------------
# Pydantic 請求模型
# ---------------------------------------------------------------------------
class CalculateRequest(BaseModel):
    game_id: str
    home_b2b: bool = False
    away_b2b: bool = False
    home_injury_penalty: float = 0.0
    away_injury_penalty: float = 0.0
    market_spread: float
    market_total: float | None = None
    decimal_odds: float | None = None
    home_spread_odds: float | None = None
    away_spread_odds: float | None = None
    over_odds: float | None = None
    under_odds: float | None = None
    bet_side: str = Field(default="auto")
    odds_source: str = ""
    use_manual_odds: bool = True
    save_log: bool = False


class SettingsRequest(BaseModel):
    the_odds_api_key: str = ""


class SettleHistoryRequest(BaseModel):
    actual_home_score: int = Field(ge=0)
    actual_away_score: int = Field(ge=0)
    actual_status: str = "手動結算"


# ---------------------------------------------------------------------------
# 靜態檔與 PWA 入口
# ---------------------------------------------------------------------------
if STATIC_DIR.exists():
    app.mount("/static", StaticFiles(directory=str(STATIC_DIR)), name="static")


@app.get("/", include_in_schema=False)
def serve_index() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


@app.get("/manifest.json", include_in_schema=False)
def serve_manifest() -> FileResponse:
    return FileResponse(STATIC_DIR / "manifest.json", media_type="application/manifest+json")


@app.get("/api/health")
def health_check() -> dict[str, Any]:
    return {
        "status": "ok",
        "app": config.APP_TITLE,
        "version": config.APP_VERSION,
    }


# ---------------------------------------------------------------------------
# 核心資料與計算 API
# ---------------------------------------------------------------------------
@app.get("/api/games")
def get_games(
    mode: str = Query(default="today", pattern="^(today|tomorrow|demo)$"),
    league: str = Query(default="tw_all", max_length=32),
    source: str = Query(default="tw", pattern="^(tw|espn)$"),
    parlay: str = Query(default="all", pattern="^(all|single|parlay2)$"),
    force: bool = Query(default=False),
) -> dict[str, Any]:
    """取得台灣運彩全運動（2 關內含單場）或 ESPN 賽程與盤口，並附上模型 EV 排行。"""
    league_clean = (league or "tw_all").strip().lower()
    cache_key = f"{league_clean}:{mode}:{source}:{parlay}"
    now_mono = time.monotonic()
    if not force and cache_key in _SLATE_CACHE:
        cached_at, payload = _SLATE_CACHE[cache_key]
        if now_mono - cached_at < SLATE_TTL_SECONDS:
            return payload

    use_demo = mode == "demo"
    prefer_tw = source == "tw"
    if league_clean == "tw_all" and not use_demo and prefer_tw:
        result = fetcher.fetch_tw_all_games(sport="all", parlay_filter=parlay)
    elif league_clean in ("tw_all", "nba", "basketball"):
        date_yyyymmdd: str | None = None
        if mode == "tomorrow":
            now_tw = datetime.now(TW_TZ)
            date_yyyymmdd = (now_tw - timedelta(hours=12)).strftime("%Y%m%d")
        result = fetcher.fetch_games(
            date_yyyymmdd=date_yyyymmdd,
            use_demo=use_demo,
            prefer_tw_json=prefer_tw,
        )
    elif league_clean in ("soccer_all", "soccer", "eng.1", "esp.1", "ger.1", "ita.1"):
        result = soccer_fetcher.fetch_games(
            league="soccer_all" if league_clean == "soccer" else league_clean,
            upcoming=(mode == "tomorrow"),
            use_demo=use_demo,
            prefer_tw_json=prefer_tw,
        )
    else:
        # 任意其他球種（baseball / hockey / tennis / badminton / volleyball / esports 等）
        result = fetcher.fetch_tw_all_games(sport=league_clean, parlay_filter=parlay)

    enriched_games: list[dict[str, Any]] = []
    for g in result.games:
        gid = str(g.get("game_id", ""))
        if gid:
            _GAME_INDEX[gid] = g

        h_sug, a_sug = estimate_injury_suggestion(g.get("injuries") or [])
        bm_evals = evaluate_bookmakers(g)
        bm_list = [asdict(ev) for ev in bm_evals]

        # 預先計算最佳莊家 EV 作為預設呈現
        default_pred: dict[str, Any] | None = None
        if bm_evals and bm_evals[0].home_spread is not None:
            top = bm_evals[0]
            try:
                pred = evaluate_from_game_dict(
                    g,
                    market_spread=top.home_spread,
                    market_total=top.over_under,
                    decimal_odds=None,
                    home_spread_odds=top.home_spread_odds,
                    away_spread_odds=top.away_spread_odds,
                    over_odds=top.over_odds,
                    under_odds=top.under_odds,
                    bet_side="auto",
                    odds_source=top.bookmaker,
                )
                default_pred = asdict(pred)
            except ValueError:
                default_pred = None
        elif g.get("ref_spread") is not None:
            try:
                pred = evaluate_from_game_dict(
                    g,
                    market_spread=float(g["ref_spread"]),
                    market_total=g.get("ref_over_under"),
                    bet_side="auto",
                )
                default_pred = asdict(pred)
            except ValueError:
                default_pred = None

        enriched_games.append(
            {
                **g,
                "injury_suggestion": {"home": h_sug, "away": a_sug},
                "bookmaker_evals": bm_list,
                "default_prediction": default_pred,
            }
        )

    sport_counts: dict[str, int] = {}
    for g in enriched_games:
        raw = g.get("raw") or {}
        canon = str(raw.get("canonical_sport") or g.get("sport") or "nba").lower()
        if canon == "nba":
            canon = "basketball"
        sport_counts[canon] = sport_counts.get(canon, 0) + 1
    available_sports = [
        {"key": k, "label": config.translate_sport_name(k), "count": v}
        for k, v in sport_counts.items()
    ]

    payload = {
        "mode": mode,
        "league": league_clean,
        "source": result.source,
        "message": result.message,
        "updated_at": result.updated_at,
        "has_odds_api_key": bool(db.get_setting("the_odds_api_key", "").strip()),
        "available_sports": available_sports,
        "games": enriched_games,
    }
    _SLATE_CACHE[cache_key] = (now_mono, payload)
    return payload


@app.get("/api/game/{game_id}/detail")
def get_game_detail(
    game_id: str,
    sport: str = Query(default="nba"),
    league_slug: str = Query(default="nba"),
) -> dict[str, Any]:
    """取得單場進階攻防數據、兩隊四要素與近 5/10 場情報、歷史過盤趨勢與盤口快照。"""
    game = _GAME_INDEX.get(game_id)
    raw = (game.get("raw") or {}) if game else {}
    h_abbr = str(game.get("home_abbr", "")) if game else ""
    a_abbr = str(game.get("away_abbr", "")) if game else ""
    home_trends = db.get_team_recent_trends(h_abbr, sport=sport, limit=10) if h_abbr else {}
    away_trends = db.get_team_recent_trends(a_abbr, sport=sport, limit=10) if a_abbr else {}
    snapshots = db.get_game_odds_snapshots(game_id, limit=12)

    if game_id.startswith("TW_"):
        return {
            "game_id": game_id,
            "team_stats": {},
            "intel": {"home": {}, "away": {}},
            "news_summary": raw.get("news_summary", ""),
            "home_trends": home_trends,
            "away_trends": away_trends,
            "odds_snapshots": snapshots,
        }

    if game_id.startswith("DEMO_"):
        demo_d = fetcher.get_demo_detail(game_id) if sport == "nba" else {}
        return {
            "game_id": game_id,
            **demo_d,
            "home_trends": home_trends,
            "away_trends": away_trends,
            "odds_snapshots": snapshots,
            "demo_summary": (
                "控球率 56% vs 44% ｜ 射門 15 vs 10 ｜ 射正 6 vs 4 ｜ 角球 7 vs 4"
                if sport == "soccer"
                else "投籃 48.5% vs 46.2% ｜ 三分 37.8% vs 35.1% ｜ 籃板 45.2 vs 43.1 ｜ 助攻 28.4 vs 25.8"
            ),
        }

    now_mono = time.monotonic()
    if game_id in _DETAIL_CACHE:
        cached_at, detail = _DETAIL_CACHE[game_id]
        if now_mono - cached_at < DETAIL_TTL_SECONDS:
            return {
                "game_id": game_id,
                **detail,
                "home_trends": home_trends,
                "away_trends": away_trends,
                "odds_snapshots": snapshots,
            }

    if sport == "soccer":
        detail = soccer_fetcher.fetch_game_detail(game_id, league_slug)
    else:
        detail = fetcher.fetch_game_detail(
            game_id,
            home_team_id=str(raw.get("home_team_id") or ""),
            away_team_id=str(raw.get("away_team_id") or ""),
            home_abbr=h_abbr,
            away_abbr=a_abbr,
        )
    if detail:
        _DETAIL_CACHE[game_id] = (now_mono, detail)
    return {
        "game_id": game_id,
        **detail,
        "home_trends": home_trends,
        "away_trends": away_trends,
        "odds_snapshots": snapshots,
    }


@app.get("/api/report/game/{game_id}", response_class=HTMLResponse)
def get_single_game_a4_report(game_id: str) -> HTMLResponse:
    """一鍵輸出單場 A4 單頁賽前客觀數據情報表 HTML（瀏覽器直接列印／存 PDF）。"""
    game = _GAME_INDEX.get(game_id)
    if game is None:
        for item in db.load_games(include_demo=True):
            if str(item.get("game_id", "")) == game_id:
                game = item
                _GAME_INDEX[game_id] = item
                break
    if game is None:
        raise HTTPException(status_code=404, detail="找不到該場賽事資料，請先重新整理賽程。")

    raw = game.get("raw") or {}
    sport = str(game.get("sport") or raw.get("sport") or "nba").lower()
    detail = _DETAIL_CACHE.get(game_id, (0.0, {}))[1]
    if not detail and sport == "nba":
        detail = fetcher.get_demo_detail(game_id) if game_id.startswith("DEMO_") else fetcher.fetch_game_detail(
            game_id,
            home_team_id=str(raw.get("home_team_id") or ""),
            away_team_id=str(raw.get("away_team_id") or ""),
            home_abbr=str(game.get("home_abbr") or ""),
            away_abbr=str(game.get("away_abbr") or ""),
        )
    home_trends = db.get_team_recent_trends(str(game.get("home_abbr", "")), sport=sport, limit=10)
    away_trends = db.get_team_recent_trends(str(game.get("away_abbr", "")), sport=sport, limit=10)
    snapshots = db.get_game_odds_snapshots(game_id, limit=12)

    html = build_single_game_a4_html(
        game,
        detail=detail,
        home_trends=home_trends,
        away_trends=away_trends,
        snapshots=snapshots,
    )
    return HTMLResponse(content=html)


@app.get("/api/report/daily", response_class=HTMLResponse)
def get_daily_a4_report(
    mode: str = Query(default="today", pattern="^(today|tomorrow|demo)$"),
    league: str = Query(default="tw_all", max_length=32),
) -> HTMLResponse:
    """一鍵輸出當日重點賽事 A4 總覽 HTML 情報表。"""
    payload = get_games(mode=mode, league=league, force=False)
    games = payload.get("games") or []
    title = "台灣運彩全運動當日賽事客觀數據情報總覽" if league == "tw_all" else (
        "NBA 當日重點賽事客觀數據情報總覽" if league in ("nba", "basketball") else "當日重點賽事客觀數據情報總覽"
    )
    return HTMLResponse(content=build_daily_slate_a4_html(games, title=title))


@app.post("/api/calculate")
def calculate_ev_endpoint(req: CalculateRequest) -> JSONResponse:
    """依使用者手機端調整後的 B2B / 傷兵 / 盤口 / 賠率，即時計算 EV% 與各莊家排行。"""
    game = _GAME_INDEX.get(req.game_id)
    if game is None:
        # 嘗試從 SQLite 快取找回該場資料（例如伺服器剛重啟）
        for item in db.load_games(include_demo=True):
            if str(item.get("game_id", "")) == req.game_id:
                game = item
                _GAME_INDEX[req.game_id] = item
                break

    if game is None:
        raise HTTPException(status_code=404, detail="找不到該場比賽資料，請先重新整理賽程。")

    try:
        pred = evaluate_from_game_dict(
            game,
            home_b2b=req.home_b2b,
            away_b2b=req.away_b2b,
            home_injury_penalty=req.home_injury_penalty,
            away_injury_penalty=req.away_injury_penalty,
            market_spread=req.market_spread,
            market_total=req.market_total,
            decimal_odds=req.decimal_odds if req.use_manual_odds else None,
            home_spread_odds=req.home_spread_odds,
            away_spread_odds=req.away_spread_odds,
            over_odds=req.over_odds,
            under_odds=req.under_odds,
            bet_side=req.bet_side,
            odds_source=req.odds_source or ("手動輸入" if req.use_manual_odds else "莊家即時賠率"),
        )
        bm_evals = evaluate_bookmakers(
            game,
            home_b2b=req.home_b2b,
            away_b2b=req.away_b2b,
            home_injury_penalty=req.home_injury_penalty,
            away_injury_penalty=req.away_injury_penalty,
            bet_side=req.bet_side,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc

    copy_text = format_betting_copy_text(game, pred)
    if req.save_log:
        raw = game.get("raw") or {}
        is_soccer = pred.sport == "soccer"
        h_s = str(raw.get("home_short") or game.get("home_team"))
        a_s = str(raw.get("away_short") or game.get("away_team"))
        matchup_zh = f"{h_s} vs {a_s}" if is_soccer else f"{a_s} @ {h_s}"
        is_final = str(raw.get("game_state", "")) == "post"
        db.save_analysis_log(
            {
                "game_id": req.game_id,
                "sport": pred.sport,
                "league_slug": game.get("league_slug") or ("eng.1" if is_soccer else "nba"),
                "league_name": pred.league_name,
                "game_date": game.get("game_date", ""),
                "home_team": game.get("home_team", ""),
                "away_team": game.get("away_team", ""),
                "matchup": matchup_zh,
                "home_b2b": req.home_b2b,
                "away_b2b": req.away_b2b,
                "home_injury_penalty": abs(req.home_injury_penalty),
                "away_injury_penalty": abs(req.away_injury_penalty),
                "market_spread": pred.market_spread,
                "market_total": pred.market_total,
                "decimal_odds": pred.decimal_odds,
                "predicted_margin": pred.predicted_margin,
                "edge": pred.edge,
                "win_probability": pred.win_probability,
                "ev_percent": pred.ev_percent,
                "kelly_fraction_pct": pred.kelly_fraction_pct,
                "evaluated_side": pred.evaluated_side,
                "evaluated_side_label": pred.evaluated_side_label,
                "odds_source": pred.odds_source,
                "predicted_total": pred.predicted_total,
                "total_side_label": pred.total_side_label,
                "total_ev_percent": pred.total_ev_percent,
                "recommendation": pred.recommendation,
                "actual_home_score": raw.get("home_score") if is_final else None,
                "actual_away_score": raw.get("away_score") if is_final else None,
                "actual_status": game.get("status", "") if is_final else "未完賽",
                "is_final": is_final,
                "copy_summary": copy_text,
            }
        )

    return JSONResponse(
        {
            "prediction": asdict(pred),
            "copy_text": copy_text,
            "bookmaker_evals": [asdict(ev) for ev in bm_evals],
        }
    )


@app.get("/api/history")
def list_history(
    sport: str = Query(default="all", pattern="^(all|nba|soccer)$"),
    outcome: str = Query(default="all", pattern="^(all|settled|pending)$"),
    limit: int = Query(default=100, ge=1, le=500),
) -> dict[str, Any]:
    """查詢歷史分析結果、實際賽果與命中率／ROI 統計。"""
    s_arg = None if sport == "all" else sport
    o_arg = None if outcome == "all" else outcome
    return {
        "stats": db.get_analysis_stats(sport=s_arg),
        "logs": db.get_analysis_logs(sport=s_arg, outcome_filter=o_arg, limit=limit),
    }


@app.post("/api/history/sync")
def sync_history_results() -> dict[str, Any]:
    """向 ESPN 查詢所有待開獎紀錄之最終比分並自動對獎結算。"""
    pending = db.get_analysis_logs(outcome_filter="pending", limit=100)
    cache: dict[tuple[str, str, str], tuple[int, int, str] | None] = {}
    checked = 0
    settled = 0
    for rec in pending:
        gid = str(rec.get("game_id") or "")
        sport = str(rec.get("sport") or "nba")
        slug = str(rec.get("league_slug") or "nba")
        if not gid or gid.startswith("DEMO_"):
            continue
        checked += 1
        key = (sport, slug, gid)
        if key not in cache:
            cache[key] = soccer_fetcher.fetch_event_final_score(
                sport=sport, league_slug=slug, game_id=gid
            )
        res = cache[key]
        if res is not None:
            h_sc, a_sc, st_zh = res
            if db.settle_analysis_log(
                int(rec["id"]),
                actual_home_score=h_sc,
                actual_away_score=a_sc,
                actual_status=st_zh,
            ):
                settled += 1
    return {"checked": checked, "settled": settled, "stats": db.get_analysis_stats()}


@app.post("/api/history/{log_id}/settle")
def manual_settle_history(log_id: int, req: SettleHistoryRequest) -> dict[str, Any]:
    ok = db.settle_analysis_log(
        log_id,
        actual_home_score=req.actual_home_score,
        actual_away_score=req.actual_away_score,
        actual_status=req.actual_status,
    )
    if not ok:
        raise HTTPException(status_code=404, detail="找不到該筆歷史紀錄")
    return {"settled": True, "stats": db.get_analysis_stats()}


@app.delete("/api/history/{log_id}")
def delete_history(log_id: int) -> dict[str, Any]:
    if not db.delete_analysis_log(log_id):
        raise HTTPException(status_code=404, detail="找不到該筆歷史紀錄")
    return {"deleted": True}


@app.get("/api/settings")
def get_settings() -> dict[str, Any]:
    key = db.get_setting("the_odds_api_key", "").strip()
    masked = f"{key[:4]}****{key[-4:]}" if len(key) >= 10 else ("已設定" if key else "")
    return {
        "has_odds_api_key": bool(key),
        "masked_key": masked,
    }


@app.post("/api/settings")
def save_settings(req: SettingsRequest) -> dict[str, Any]:
    db.set_setting("the_odds_api_key", req.the_odds_api_key.strip())
    _SLATE_CACHE.clear()
    has_key = bool(req.the_odds_api_key.strip())
    return {
        "saved": True,
        "has_odds_api_key": has_key,
        "message": "已啟用多莊家賠率 (Bet365 / Pinnacle 等)" if has_key else "已清空 Key，改用免費 ESPN/DraftKings 賠率",
    }


def detect_lan_ip() -> str:
    """偵測本機區網 IPv4 位址，方便顯示給手機掃描連線。"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("8.8.8.8", 80))
            return str(s.getsockname()[0])
    except OSError:
        return "127.0.0.1"


if __name__ == "__main__":
    import uvicorn

    port = int(os.environ.get("PORT", "8000"))
    lan_ip = detect_lan_ip()
    print("=" * 60)
    print(f"  {config.APP_TITLE} - 手機版 PWA 伺服器")
    print(f"  本機電腦開啟：http://127.0.0.1:{port}")
    print(f"  同 Wi-Fi 手機開啟：http://{lan_ip}:{port}")
    print("=" * 60)
    uvicorn.run(app, host="0.0.0.0", port=port)
