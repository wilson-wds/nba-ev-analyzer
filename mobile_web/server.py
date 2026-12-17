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
from fastapi.responses import FileResponse, JSONResponse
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
)
from scrapers.nba_fetcher import NBAFetcher  # noqa: E402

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
    force: bool = Query(default=False),
) -> dict[str, Any]:
    """取得今日即時比分、明日盤口賽程或 Demo 測試資料，並附上預先計算好的莊家 EV 排行。"""
    now_mono = time.monotonic()
    if not force and mode in _SLATE_CACHE:
        cached_at, payload = _SLATE_CACHE[mode]
        if now_mono - cached_at < SLATE_TTL_SECONDS:
            return payload

    date_yyyymmdd: str | None = None
    use_demo = mode == "demo"
    if mode == "tomorrow":
        now_tw = datetime.now(TW_TZ)
        date_yyyymmdd = (now_tw - timedelta(hours=12)).strftime("%Y%m%d")

    result = fetcher.fetch_games(date_yyyymmdd=date_yyyymmdd, use_demo=use_demo)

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

    payload = {
        "mode": mode,
        "source": result.source,
        "message": result.message,
        "updated_at": result.updated_at,
        "has_odds_api_key": bool(db.get_setting("the_odds_api_key", "").strip()),
        "games": enriched_games,
    }
    _SLATE_CACHE[mode] = (now_mono, payload)
    return payload


@app.get("/api/game/{game_id}/detail")
def get_game_detail(game_id: str) -> dict[str, Any]:
    """取得單場進階攻防數據（FG%、3P%、籃板、助攻、失誤、BPI 主隊勝率、本季對戰）。"""
    if game_id.startswith("DEMO_"):
        return {
            "game_id": game_id,
            "team_stats": {},
            "bpi_home_win_prob": 61.5,
            "season_series": "模擬對戰 1-0",
            "demo_summary": "投籃 48.5% vs 46.2% ｜ 三分 37.8% vs 35.1% ｜ 籃板 45.2 vs 43.1 ｜ 助攻 28.4 vs 25.8",
        }

    now_mono = time.monotonic()
    if game_id in _DETAIL_CACHE:
        cached_at, detail = _DETAIL_CACHE[game_id]
        if now_mono - cached_at < DETAIL_TTL_SECONDS:
            return {"game_id": game_id, **detail}

    detail = fetcher.fetch_game_detail(game_id)
    if detail:
        _DETAIL_CACHE[game_id] = (now_mono, detail)
    return {"game_id": game_id, **detail}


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

    if req.save_log:
        raw = game.get("raw") or {}
        matchup_zh = f"{raw.get('away_short') or game.get('away_team')} @ {raw.get('home_short') or game.get('home_team')}"
        db.save_analysis_log(
            {
                "game_id": req.game_id,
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
                "recommendation": pred.recommendation,
            }
        )

    return JSONResponse(
        {
            "prediction": asdict(pred),
            "bookmaker_evals": [asdict(ev) for ev in bm_evals],
        }
    )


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
