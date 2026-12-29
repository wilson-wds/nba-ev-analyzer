"""SQLite 本機快取與分析紀錄存取層。

提供兩張核心資料表：
- games：存放賽程與對戰快照，斷網時可回退載入最後一次成功的資料。
- analysis_logs：存放使用者的運彩盤口試算與期望值紀錄。
"""

from __future__ import annotations

import json
import logging
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Iterator

import config

logger = logging.getLogger(__name__)

TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


def _now_tw_str() -> str:
    """回傳台灣時間（UTC+8）格式化的時間字串。"""
    return datetime.now(TW_TZ).strftime("%Y-%m-%d %H:%M:%S")


class DatabaseManager:
    """管理 nba_data.db 的建表、讀寫與錯誤降級處理。"""

    def __init__(self, db_path: str | Path | None = None) -> None:
        self.db_path = Path(db_path) if db_path is not None else config.DB_PATH
        self.init_db()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """建立並安全關閉 SQLite 連線（確保 Windows 下不殘留檔案鎖）。"""
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), timeout=10.0)
        conn.row_factory = sqlite3.Row
        try:
            yield conn
            conn.commit()
        except Exception:
            conn.rollback()
            raise
        finally:
            conn.close()

    def init_db(self) -> None:
        """自動建立 games 與 analysis_logs 兩張資料表及索引。"""
        with self._connect() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS games (
                    game_id TEXT PRIMARY KEY,
                    game_date TEXT NOT NULL,
                    start_time_tw TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT '',
                    home_team TEXT NOT NULL,
                    home_abbr TEXT NOT NULL,
                    home_record TEXT NOT NULL DEFAULT '',
                    home_home_record TEXT NOT NULL DEFAULT '',
                    home_last10 TEXT NOT NULL DEFAULT '',
                    away_team TEXT NOT NULL,
                    away_abbr TEXT NOT NULL,
                    away_record TEXT NOT NULL DEFAULT '',
                    away_away_record TEXT NOT NULL DEFAULT '',
                    away_last10 TEXT NOT NULL DEFAULT '',
                    home_b2b INTEGER NOT NULL DEFAULT 0,
                    away_b2b INTEGER NOT NULL DEFAULT 0,
                    ref_spread REAL,
                    ref_over_under REAL,
                    odds_details TEXT NOT NULL DEFAULT '',
                    injuries_json TEXT NOT NULL DEFAULT '[]',
                    raw_json TEXT NOT NULL DEFAULT '{}',
                    is_demo INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_games_date_demo
                ON games (game_date, is_demo, updated_at)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS analysis_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_id TEXT NOT NULL,
                    matchup TEXT NOT NULL,
                    home_b2b INTEGER NOT NULL DEFAULT 0,
                    away_b2b INTEGER NOT NULL DEFAULT 0,
                    home_injury_penalty REAL NOT NULL DEFAULT 0.0,
                    away_injury_penalty REAL NOT NULL DEFAULT 0.0,
                    market_spread REAL NOT NULL,
                    market_total REAL,
                    decimal_odds REAL NOT NULL,
                    predicted_margin REAL NOT NULL,
                    edge REAL NOT NULL,
                    win_probability REAL NOT NULL,
                    ev_percent REAL NOT NULL,
                    kelly_fraction_pct REAL NOT NULL,
                    recommendation TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_analysis_logs_created
                ON analysis_logs (created_at DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS app_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS odds_snapshots (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    game_id TEXT NOT NULL,
                    game_date TEXT NOT NULL DEFAULT '',
                    sport TEXT NOT NULL DEFAULT 'nba',
                    league_slug TEXT NOT NULL DEFAULT 'nba',
                    bookmaker TEXT NOT NULL DEFAULT '',
                    home_spread REAL,
                    over_under REAL,
                    home_spread_odds REAL,
                    away_spread_odds REAL,
                    over_odds REAL,
                    under_odds REAL,
                    captured_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_odds_snapshots_game_time
                ON odds_snapshots (game_id, captured_at DESC)
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS backtest_history (
                    game_id TEXT PRIMARY KEY,
                    game_date TEXT NOT NULL,
                    sport TEXT NOT NULL DEFAULT 'nba',
                    home_team TEXT NOT NULL,
                    home_abbr TEXT NOT NULL,
                    away_team TEXT NOT NULL,
                    away_abbr TEXT NOT NULL,
                    home_record TEXT NOT NULL DEFAULT '',
                    away_record TEXT NOT NULL DEFAULT '',
                    home_home_record TEXT NOT NULL DEFAULT '',
                    away_away_record TEXT NOT NULL DEFAULT '',
                    home_b2b INTEGER NOT NULL DEFAULT 0,
                    away_b2b INTEGER NOT NULL DEFAULT 0,
                    home_score INTEGER NOT NULL,
                    away_score INTEGER NOT NULL,
                    closing_spread REAL,
                    closing_total REAL,
                    home_spread_odds REAL,
                    away_spread_odds REAL,
                    over_odds REAL,
                    under_odds REAL,
                    odds_provider TEXT NOT NULL DEFAULT '',
                    extra_json TEXT NOT NULL DEFAULT '{}',
                    updated_at TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_backtest_history_date
                ON backtest_history (sport, game_date DESC)
                """
            )
            self._migrate_schema(conn)

    @staticmethod
    def _migrate_schema(conn: sqlite3.Connection) -> None:
        """安全升級舊版資料庫欄位，確保既有 nba_data.db 無縫相容。"""
        games_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(games)").fetchall()
        }
        games_additions = [
            ("sport", "TEXT NOT NULL DEFAULT 'nba'"),
            ("league_slug", "TEXT NOT NULL DEFAULT 'nba'"),
            ("league_name", "TEXT NOT NULL DEFAULT 'NBA'"),
        ]
        for col, col_def in games_additions:
            if col not in games_cols:
                conn.execute(f"ALTER TABLE games ADD COLUMN {col} {col_def}")

        log_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(analysis_logs)").fetchall()
        }
        log_additions = [
            ("sport", "TEXT NOT NULL DEFAULT 'nba'"),
            ("league_slug", "TEXT NOT NULL DEFAULT 'nba'"),
            ("league_name", "TEXT NOT NULL DEFAULT 'NBA'"),
            ("game_date", "TEXT NOT NULL DEFAULT ''"),
            ("home_team", "TEXT NOT NULL DEFAULT ''"),
            ("away_team", "TEXT NOT NULL DEFAULT ''"),
            ("evaluated_side", "TEXT NOT NULL DEFAULT ''"),
            ("evaluated_side_label", "TEXT NOT NULL DEFAULT ''"),
            ("odds_source", "TEXT NOT NULL DEFAULT ''"),
            ("predicted_total", "REAL"),
            ("total_side_label", "TEXT NOT NULL DEFAULT ''"),
            ("total_ev_percent", "REAL"),
            ("actual_home_score", "INTEGER"),
            ("actual_away_score", "INTEGER"),
            ("actual_status", "TEXT NOT NULL DEFAULT ''"),
            ("spread_outcome", "TEXT NOT NULL DEFAULT 'pending'"),
            ("total_outcome", "TEXT NOT NULL DEFAULT ''"),
            ("settled_at", "TEXT NOT NULL DEFAULT ''"),
            ("copy_summary", "TEXT NOT NULL DEFAULT ''"),
        ]
        for col, col_def in log_additions:
            if col not in log_cols:
                conn.execute(f"ALTER TABLE analysis_logs ADD COLUMN {col} {col_def}")

        bt_cols = {
            row["name"] for row in conn.execute("PRAGMA table_info(backtest_history)").fetchall()
        }
        if bt_cols and "extra_json" not in bt_cols:
            conn.execute("ALTER TABLE backtest_history ADD COLUMN extra_json TEXT NOT NULL DEFAULT '{}'")

    # ------------------------------------------------------------------
    # games 讀寫
    # ------------------------------------------------------------------
    def save_games(
        self,
        games: list[dict[str, Any]],
        *,
        is_demo: bool = False,
        clear_same_batch: bool = False,
    ) -> int:
        """將賽程清單寫入（或更新）SQLite 快取，回傳成功寫入筆數。"""
        if not games:
            return 0

        now_str = _now_tw_str()
        saved_count = 0

        try:
            with self._connect() as conn:
                if clear_same_batch:
                    conn.execute(
                        "DELETE FROM games WHERE is_demo = ?",
                        (1 if is_demo else 0,),
                    )

                for item in games:
                    game_id = str(item.get("game_id", "")).strip()
                    if not game_id:
                        continue

                    injuries_val = item.get("injuries", [])
                    if isinstance(injuries_val, str):
                        injuries_json = injuries_val
                    else:
                        injuries_json = json.dumps(injuries_val, ensure_ascii=False)

                    raw_val = item.get("raw", {})
                    if isinstance(raw_val, str):
                        raw_json = raw_val
                    else:
                        raw_json = json.dumps(raw_val, ensure_ascii=False)

                    conn.execute(
                        """
                        INSERT INTO games (
                            game_id, game_date, start_time_tw, status,
                            home_team, home_abbr, home_record, home_home_record, home_last10,
                            away_team, away_abbr, away_record, away_away_record, away_last10,
                            home_b2b, away_b2b,
                            ref_spread, ref_over_under, odds_details,
                            injuries_json, raw_json, is_demo, updated_at,
                            sport, league_slug, league_name
                        ) VALUES (
                            ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?, ?, ?, ?,
                            ?, ?,
                            ?, ?, ?,
                            ?, ?, ?, ?,
                            ?, ?, ?
                        )
                        ON CONFLICT(game_id) DO UPDATE SET
                            game_date = excluded.game_date,
                            start_time_tw = excluded.start_time_tw,
                            status = excluded.status,
                            home_team = excluded.home_team,
                            home_abbr = excluded.home_abbr,
                            home_record = excluded.home_record,
                            home_home_record = excluded.home_home_record,
                            home_last10 = excluded.home_last10,
                            away_team = excluded.away_team,
                            away_abbr = excluded.away_abbr,
                            away_record = excluded.away_record,
                            away_away_record = excluded.away_away_record,
                            away_last10 = excluded.away_last10,
                            home_b2b = excluded.home_b2b,
                            away_b2b = excluded.away_b2b,
                            ref_spread = excluded.ref_spread,
                            ref_over_under = excluded.ref_over_under,
                            odds_details = excluded.odds_details,
                            injuries_json = excluded.injuries_json,
                            raw_json = excluded.raw_json,
                            is_demo = excluded.is_demo,
                            updated_at = excluded.updated_at,
                            sport = excluded.sport,
                            league_slug = excluded.league_slug,
                            league_name = excluded.league_name
                        """,
                        (
                            game_id,
                            str(item.get("game_date", "")),
                            str(item.get("start_time_tw", "")),
                            str(item.get("status", "")),
                            str(item.get("home_team", "")),
                            str(item.get("home_abbr", "")).upper(),
                            str(item.get("home_record", "")),
                            str(item.get("home_home_record", "")),
                            str(item.get("home_last10", "")),
                            str(item.get("away_team", "")),
                            str(item.get("away_abbr", "")).upper(),
                            str(item.get("away_record", "")),
                            str(item.get("away_away_record", "")),
                            str(item.get("away_last10", "")),
                            1 if item.get("home_b2b") else 0,
                            1 if item.get("away_b2b") else 0,
                            _to_optional_float(item.get("ref_spread")),
                            _to_optional_float(item.get("ref_over_under")),
                            str(item.get("odds_details", "")),
                            injuries_json,
                            raw_json,
                            1 if (is_demo or item.get("is_demo")) else 0,
                            str(item.get("updated_at") or now_str),
                            str(item.get("sport") or "nba"),
                            str(item.get("league_slug") or "nba"),
                            str(item.get("league_name") or "NBA"),
                        ),
                    )
                    saved_count += 1
        except sqlite3.Error as exc:
            logger.exception("寫入 games 資料表失敗: %s", exc)
            return 0

        return saved_count

    def load_games(
        self,
        game_date: str | None = None,
        *,
        include_demo: bool = False,
    ) -> list[dict[str, Any]]:
        """依日期讀取快取賽程；未指定日期則讀取所有符合條件之賽程。"""
        try:
            with self._connect() as conn:
                if game_date:
                    if include_demo:
                        rows = conn.execute(
                            """
                            SELECT * FROM games
                            WHERE game_date = ?
                            ORDER BY start_time_tw ASC, game_id ASC
                            """,
                            (game_date,),
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT * FROM games
                            WHERE game_date = ? AND is_demo = 0
                            ORDER BY start_time_tw ASC, game_id ASC
                            """,
                            (game_date,),
                        ).fetchall()
                else:
                    if include_demo:
                        rows = conn.execute(
                            """
                            SELECT * FROM games
                            ORDER BY game_date DESC, start_time_tw ASC
                            """
                        ).fetchall()
                    else:
                        rows = conn.execute(
                            """
                            SELECT * FROM games
                            WHERE is_demo = 0
                            ORDER BY game_date DESC, start_time_tw ASC
                            """
                        ).fetchall()
            return [self._row_to_game_dict(row) for row in rows]
        except sqlite3.Error as exc:
            logger.exception("讀取 games 資料表失敗: %s", exc)
            return []

    def load_latest_games(
        self,
        *,
        include_demo: bool = False,
        sport: str = "nba",
        league_slug: str | None = None,
    ) -> tuple[list[dict[str, Any]], str | None]:
        """載入最後一次成功快取的同日期批次賽程，回傳 (games, last_updated_at)。"""
        try:
            with self._connect() as conn:
                conds: list[str] = []
                params: list[Any] = []
                if sport and sport not in ("all", "tw_all"):
                    conds.append("sport = ?")
                    params.append(sport)
                if not include_demo:
                    conds.append("is_demo = 0")
                if league_slug and league_slug not in ("all", "tw_all", "soccer_all"):
                    conds.append("league_slug = ?")
                    params.append(league_slug)
                where_sql = ("WHERE " + " AND ".join(conds)) if conds else ""

                latest = conn.execute(
                    f"""
                    SELECT game_date, MAX(updated_at) AS last_updated
                    FROM games
                    {where_sql}
                    GROUP BY game_date
                    ORDER BY last_updated DESC, game_date DESC
                    LIMIT 1
                    """,
                    tuple(params),
                ).fetchone()

                if not latest:
                    return [], None

                latest_date = latest["game_date"]
                last_updated = latest["last_updated"]

                row_conds = [*conds, "game_date = ?"]
                row_params = [*params, latest_date]
                rows = conn.execute(
                    f"""
                    SELECT * FROM games
                    WHERE {' AND '.join(row_conds)}
                    ORDER BY start_time_tw ASC, game_id ASC
                    """,
                    tuple(row_params),
                ).fetchall()

            return [self._row_to_game_dict(row) for row in rows], last_updated
        except sqlite3.Error as exc:
            logger.exception("載入最新快取賽程失敗: %s", exc)
            return [], None

    # ------------------------------------------------------------------
    # analysis_logs 讀寫與自動對獎結算
    # ------------------------------------------------------------------
    def save_analysis_log(self, record: dict[str, Any]) -> int | None:
        """寫入一筆運彩分析紀錄（含分析結果與若已完賽之實際賽果自動判定），成功回傳 ID。"""
        now_str = _now_tw_str()
        actual_h = _to_optional_int(record.get("actual_home_score"))
        actual_a = _to_optional_int(record.get("actual_away_score"))
        actual_status = str(record.get("actual_status", ""))
        spread_outcome = str(record.get("spread_outcome") or "pending")
        total_outcome = str(record.get("total_outcome") or "")
        settled_at = str(record.get("settled_at") or "")

        market_spread = float(record.get("market_spread", 0.0))
        market_total = _to_optional_float(record.get("market_total"))
        evaluated_side = str(record.get("evaluated_side", "")).strip().lower()
        total_side_label = str(record.get("total_side_label", ""))

        if actual_h is not None and actual_a is not None and record.get("is_final"):
            spread_outcome, total_outcome = evaluate_actual_outcomes(
                actual_home_score=actual_h,
                actual_away_score=actual_a,
                market_spread=market_spread,
                evaluated_side=evaluated_side,
                market_total=market_total,
                total_side_label=total_side_label,
            )
            settled_at = now_str

        try:
            with self._connect() as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO analysis_logs (
                        game_id, matchup,
                        home_b2b, away_b2b,
                        home_injury_penalty, away_injury_penalty,
                        market_spread, market_total, decimal_odds,
                        predicted_margin, edge, win_probability,
                        ev_percent, kelly_fraction_pct, recommendation,
                        created_at,
                        sport, league_slug, league_name, game_date,
                        home_team, away_team, evaluated_side, evaluated_side_label,
                        odds_source, predicted_total, total_side_label, total_ev_percent,
                        actual_home_score, actual_away_score, actual_status,
                        spread_outcome, total_outcome, settled_at, copy_summary
                    ) VALUES (
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                        ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?
                    )
                    """,
                    (
                        str(record.get("game_id", "")),
                        str(record.get("matchup", "")),
                        1 if record.get("home_b2b") else 0,
                        1 if record.get("away_b2b") else 0,
                        float(record.get("home_injury_penalty", 0.0)),
                        float(record.get("away_injury_penalty", 0.0)),
                        market_spread,
                        market_total,
                        float(record.get("decimal_odds", config.DEFAULT_DECIMAL_ODDS)),
                        float(record.get("predicted_margin", 0.0)),
                        float(record.get("edge", 0.0)),
                        float(record.get("win_probability", 0.5)),
                        float(record.get("ev_percent", 0.0)),
                        float(record.get("kelly_fraction_pct", 0.0)),
                        str(record.get("recommendation", "")),
                        str(record.get("created_at") or now_str),
                        str(record.get("sport") or "nba"),
                        str(record.get("league_slug") or "nba"),
                        str(record.get("league_name") or "NBA"),
                        str(record.get("game_date") or ""),
                        str(record.get("home_team") or ""),
                        str(record.get("away_team") or ""),
                        evaluated_side,
                        str(record.get("evaluated_side_label") or ""),
                        str(record.get("odds_source") or ""),
                        _to_optional_float(record.get("predicted_total")),
                        total_side_label,
                        _to_optional_float(record.get("total_ev_percent")),
                        actual_h,
                        actual_a,
                        actual_status,
                        spread_outcome,
                        total_outcome,
                        settled_at,
                        str(record.get("copy_summary") or ""),
                    ),
                )
                return int(cursor.lastrowid) if cursor.lastrowid is not None else None
        except (sqlite3.Error, ValueError, TypeError) as exc:
            logger.exception("寫入 analysis_logs 失敗: %s", exc)
            return None

    def get_analysis_logs(
        self,
        game_id: str | None = None,
        *,
        sport: str | None = None,
        outcome_filter: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        """查詢歷史分析紀錄（支援依場次、球種與結算狀態篩選）。"""
        try:
            conds: list[str] = []
            params: list[Any] = []
            if game_id:
                conds.append("game_id = ?")
                params.append(game_id)
            if sport and sport != "all":
                conds.append("sport = ?")
                params.append(sport)
            if outcome_filter == "settled":
                conds.append("spread_outcome IN ('win', 'loss', 'push')")
            elif outcome_filter == "pending":
                conds.append("(spread_outcome IS NULL OR spread_outcome = '' OR spread_outcome = 'pending')")

            where_sql = f"WHERE {' AND '.join(conds)}" if conds else ""
            params.append(limit)
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT * FROM analysis_logs
                    {where_sql}
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    tuple(params),
                ).fetchall()
            return [dict(row) for row in rows]
        except sqlite3.Error as exc:
            logger.exception("讀取 analysis_logs 失敗: %s", exc)
            return []

    def settle_analysis_log(
        self,
        log_id: int,
        *,
        actual_home_score: int,
        actual_away_score: int,
        actual_status: str = "已結束",
    ) -> bool:
        """手動或自動更新單筆歷史紀錄之實際比分並重新結算過盤／大小分結果。"""
        now_str = _now_tw_str()
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT * FROM analysis_logs WHERE id = ?", (log_id,)
                ).fetchone()
                if row is None:
                    return False
                data = dict(row)
                eval_side = _infer_evaluated_side(data)
                sp_out, tot_out = evaluate_actual_outcomes(
                    actual_home_score=actual_home_score,
                    actual_away_score=actual_away_score,
                    market_spread=float(data.get("market_spread") or 0.0),
                    evaluated_side=eval_side,
                    market_total=_to_optional_float(data.get("market_total")),
                    total_side_label=str(data.get("total_side_label") or ""),
                )
                conn.execute(
                    """
                    UPDATE analysis_logs
                    SET actual_home_score = ?,
                        actual_away_score = ?,
                        actual_status = ?,
                        spread_outcome = ?,
                        total_outcome = ?,
                        settled_at = ?
                    WHERE id = ?
                    """,
                    (
                        int(actual_home_score),
                        int(actual_away_score),
                        actual_status,
                        sp_out,
                        tot_out,
                        now_str,
                        log_id,
                    ),
                )
            return True
        except sqlite3.Error as exc:
            logger.exception("更新 analysis_logs 結算結果失敗 (id=%s): %s", log_id, exc)
            return False

    def settle_logs_from_games(self, games: list[dict[str, Any]]) -> int:
        """將已完賽之賽程清單自動比對並結算對應的歷史分析紀錄，回傳本次新結算筆數。"""
        final_map: dict[str, tuple[int, int, str]] = {}
        for g in games:
            raw = g.get("raw") or {}
            if raw.get("game_state") != "post":
                continue
            h_sc = _to_optional_int(raw.get("home_score"))
            a_sc = _to_optional_int(raw.get("away_score"))
            gid = str(g.get("game_id", "")).strip()
            if gid and h_sc is not None and a_sc is not None:
                final_map[gid] = (h_sc, a_sc, str(g.get("status") or "已結束"))

        if not final_map:
            return 0

        settled_count = 0
        now_str = _now_tw_str()
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM analysis_logs
                    WHERE spread_outcome IS NULL OR spread_outcome = '' OR spread_outcome = 'pending'
                    """
                ).fetchall()
                for row in rows:
                    data = dict(row)
                    gid = str(data.get("game_id", "")).strip()
                    if gid not in final_map:
                        continue
                    h_sc, a_sc, st_zh = final_map[gid]
                    eval_side = _infer_evaluated_side(data)
                    sp_out, tot_out = evaluate_actual_outcomes(
                        actual_home_score=h_sc,
                        actual_away_score=a_sc,
                        market_spread=float(data.get("market_spread") or 0.0),
                        evaluated_side=eval_side,
                        market_total=_to_optional_float(data.get("market_total")),
                        total_side_label=str(data.get("total_side_label") or ""),
                    )
                    conn.execute(
                        """
                        UPDATE analysis_logs
                        SET actual_home_score = ?,
                            actual_away_score = ?,
                            actual_status = ?,
                            spread_outcome = ?,
                            total_outcome = ?,
                            settled_at = ?
                        WHERE id = ?
                        """,
                        (h_sc, a_sc, st_zh, sp_out, tot_out, now_str, data["id"]),
                    )
                    settled_count += 1
        except sqlite3.Error as exc:
            logger.exception("批次自動結算歷史分析紀錄失敗: %s", exc)
        return settled_count

    def delete_analysis_log(self, log_id: int) -> bool:
        """刪除單筆歷史分析紀錄。"""
        try:
            with self._connect() as conn:
                cur = conn.execute("DELETE FROM analysis_logs WHERE id = ?", (log_id,))
                return cur.rowcount > 0
        except sqlite3.Error as exc:
            logger.exception("刪除 analysis_logs 失敗 (id=%s): %s", log_id, exc)
            return False

    def get_analysis_stats(self, *, sport: str | None = None) -> dict[str, Any]:
        """彙整歷史分析之命中率、模擬 1 單位均注損益與 ROI%。"""
        logs = self.get_analysis_logs(sport=sport, limit=1000)
        total = len(logs)
        sp_w = sp_l = sp_p = pending = 0
        tot_w = tot_l = tot_p = 0
        profit_units = 0.0
        staked_units = 0.0

        for item in logs:
            out = str(item.get("spread_outcome") or "pending").lower()
            odds = float(item.get("decimal_odds") or config.DEFAULT_DECIMAL_ODDS)
            if out == "win":
                sp_w += 1
                staked_units += 1.0
                profit_units += max(0.0, odds - 1.0)
            elif out == "loss":
                sp_l += 1
                staked_units += 1.0
                profit_units -= 1.0
            elif out == "push":
                sp_p += 1
            else:
                pending += 1

            t_out = str(item.get("total_outcome") or "").lower()
            if t_out == "win":
                tot_w += 1
            elif t_out == "loss":
                tot_l += 1
            elif t_out == "push":
                tot_p += 1

        decided = sp_w + sp_l
        win_rate = (sp_w / decided * 100.0) if decided > 0 else None
        roi_pct = (profit_units / staked_units * 100.0) if staked_units > 0 else None
        tot_decided = tot_w + tot_l
        tot_win_rate = (tot_w / tot_decided * 100.0) if tot_decided > 0 else None

        return {
            "total": total,
            "settled": sp_w + sp_l + sp_p,
            "pending": pending,
            "spread_wins": sp_w,
            "spread_losses": sp_l,
            "spread_pushes": sp_p,
            "spread_win_rate": round(win_rate, 1) if win_rate is not None else None,
            "profit_units": round(profit_units, 2),
            "roi_pct": round(roi_pct, 1) if roi_pct is not None else None,
            "total_wins": tot_w,
            "total_losses": tot_l,
            "total_pushes": tot_p,
            "total_win_rate": round(tot_win_rate, 1) if tot_win_rate is not None else None,
        }

    # ------------------------------------------------------------------
    # odds_snapshots 讀寫與球隊近期得失分／過盤／大小分客觀統計
    # ------------------------------------------------------------------
    def save_odds_snapshots(
        self,
        games: list[dict[str, Any]],
        *,
        is_demo: bool = False,
    ) -> int:
        """記錄每日抓取的盤口快照（僅於首次或盤口數值變動時寫入，避免重複膨脹）。"""
        if not games or is_demo:
            return 0

        now_str = _now_tw_str()
        today_prefix = now_str[:10]
        inserted = 0

        try:
            with self._connect() as conn:
                for g in games:
                    if g.get("is_demo"):
                        continue
                    gid = str(g.get("game_id", "")).strip()
                    if not gid or gid.startswith("DEMO_"):
                        continue
                    raw = g.get("raw") if isinstance(g.get("raw"), dict) else {}
                    books = raw.get("bookmakers") or []
                    sport = str(g.get("sport") or raw.get("sport") or "nba")
                    slug = str(g.get("league_slug") or raw.get("league_slug") or "nba")
                    g_date = str(g.get("game_date") or "")

                    candidates: list[dict[str, Any]] = []
                    if books:
                        for bm in books[:5]:
                            if isinstance(bm, dict):
                                candidates.append(bm)
                    elif g.get("ref_spread") is not None or g.get("ref_over_under") is not None:
                        candidates.append(
                            {
                                "bookmaker": str(raw.get("odds_provider") or "參考盤口"),
                                "home_spread": g.get("ref_spread"),
                                "over_under": g.get("ref_over_under"),
                                "home_spread_odds": raw.get("home_spread_odds"),
                                "away_spread_odds": raw.get("away_spread_odds"),
                                "over_odds": raw.get("over_odds"),
                                "under_odds": raw.get("under_odds"),
                            }
                        )

                    for bm in candidates:
                        bm_name = str(bm.get("bookmaker") or "參考盤口").strip()
                        sp = _to_optional_float(bm.get("home_spread"))
                        ou = _to_optional_float(bm.get("over_under"))
                        if sp is None and ou is None:
                            continue
                        h_od = _to_optional_float(bm.get("home_spread_odds"))
                        a_od = _to_optional_float(bm.get("away_spread_odds"))
                        o_od = _to_optional_float(bm.get("over_odds"))
                        u_od = _to_optional_float(bm.get("under_odds"))

                        last = conn.execute(
                            """
                            SELECT home_spread, over_under, captured_at
                            FROM odds_snapshots
                            WHERE game_id = ? AND bookmaker = ?
                            ORDER BY id DESC LIMIT 1
                            """,
                            (gid, bm_name),
                        ).fetchone()

                        if last is not None:
                            same_day = str(last["captured_at"] or "").startswith(today_prefix)
                            same_sp = last["home_spread"] == sp
                            same_ou = last["over_under"] == ou
                            if same_day and same_sp and same_ou:
                                continue

                        conn.execute(
                            """
                            INSERT INTO odds_snapshots (
                                game_id, game_date, sport, league_slug, bookmaker,
                                home_spread, over_under,
                                home_spread_odds, away_spread_odds,
                                over_odds, under_odds, captured_at
                            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                            """,
                            (gid, g_date, sport, slug, bm_name, sp, ou, h_od, a_od, o_od, u_od, now_str),
                        )
                        inserted += 1
        except sqlite3.Error as exc:
            logger.exception("寫入 odds_snapshots 失敗: %s", exc)
            return 0
        return inserted

    def get_game_odds_snapshots(
        self,
        game_id: str,
        *,
        limit: int = 20,
    ) -> list[dict[str, Any]]:
        """讀取單場歷史盤口快照清單（依時間由舊到新）。"""
        if not game_id:
            return []
        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM odds_snapshots
                    WHERE game_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                    """,
                    (game_id.strip(), limit),
                ).fetchall()
            return [dict(r) for r in reversed(rows)]
        except sqlite3.Error as exc:
            logger.exception("讀取 odds_snapshots 失敗 (%s): %s", game_id, exc)
            return []

    def get_team_recent_trends(
        self,
        team_abbr: str,
        *,
        sport: str = "nba",
        limit: int = 10,
    ) -> dict[str, Any]:
        """依據本機 SQLite 累積的完賽快照，統計單隊近期得失分分布、歷史讓分過盤與大小分趨勢。"""
        abbr = (team_abbr or "").strip().upper()
        empty = {
            "team_abbr": abbr,
            "sample_size": 0,
            "avg_pts_for": None,
            "avg_pts_against": None,
            "avg_total": None,
            "avg_margin": None,
            "ats_wins": 0,
            "ats_losses": 0,
            "ats_pushes": 0,
            "ou_overs": 0,
            "ou_unders": 0,
            "ou_pushes": 0,
            "recent_games": [],
        }
        if not abbr:
            return empty

        try:
            with self._connect() as conn:
                rows = conn.execute(
                    """
                    SELECT * FROM games
                    WHERE is_demo = 0 AND sport = ?
                      AND (UPPER(home_abbr) = ? OR UPPER(away_abbr) = ?)
                    ORDER BY game_date DESC, start_time_tw DESC
                    LIMIT 60
                    """,
                    (sport, abbr, abbr),
                ).fetchall()
        except sqlite3.Error as exc:
            logger.exception("查詢球隊歷史趨勢失敗 (%s): %s", abbr, exc)
            return empty

        pts_for_list: list[int] = []
        pts_against_list: list[int] = []
        totals_list: list[int] = []
        margins_list: list[int] = []
        ats_w = ats_l = ats_p = 0
        ou_o = ou_u = ou_p = 0
        recent_games: list[dict[str, Any]] = []

        for row in rows:
            g = self._row_to_game_dict(row)
            raw = g.get("raw") or {}
            if str(raw.get("game_state", "")).lower() != "post":
                continue
            h_sc = _to_optional_int(raw.get("home_score"))
            a_sc = _to_optional_int(raw.get("away_score"))
            if h_sc is None or a_sc is None:
                continue

            is_home = str(g.get("home_abbr", "")).upper() == abbr
            pf = h_sc if is_home else a_sc
            pa = a_sc if is_home else h_sc
            tot = h_sc + a_sc
            margin = pf - pa

            pts_for_list.append(pf)
            pts_against_list.append(pa)
            totals_list.append(tot)
            margins_list.append(margin)

            ref_sp = _to_optional_float(g.get("ref_spread"))
            ats_tag = ""
            if ref_sp is not None:
                team_sp = ref_sp if is_home else -ref_sp
                diff_ats = margin + team_sp
                if abs(diff_ats) <= 1e-9:
                    ats_p += 1
                    ats_tag = "走"
                elif diff_ats > 0:
                    ats_w += 1
                    ats_tag = "過"
                else:
                    ats_l += 1
                    ats_tag = "未"

            ref_ou = _to_optional_float(g.get("ref_over_under"))
            ou_tag = ""
            if ref_ou is not None:
                diff_ou = tot - ref_ou
                if abs(diff_ou) <= 1e-9:
                    ou_p += 1
                    ou_tag = "走"
                elif diff_ou > 0:
                    ou_o += 1
                    ou_tag = "大"
                else:
                    ou_u += 1
                    ou_tag = "小"

            opp_short = (
                str(raw.get("away_short") or g.get("away_abbr") or "")
                if is_home
                else str(raw.get("home_short") or g.get("home_abbr") or "")
            )
            recent_games.append(
                {
                    "game_date": g.get("game_date", ""),
                    "is_home": is_home,
                    "opp": opp_short,
                    "pts_for": pf,
                    "pts_against": pa,
                    "total": tot,
                    "ref_spread": ref_sp,
                    "ref_ou": ref_ou,
                    "ats": ats_tag,
                    "ou": ou_tag,
                }
            )
            if len(recent_games) >= limit:
                break

        n = len(recent_games)
        if n == 0:
            return empty

        return {
            "team_abbr": abbr,
            "sample_size": n,
            "avg_pts_for": round(sum(pts_for_list) / n, 1),
            "avg_pts_against": round(sum(pts_against_list) / n, 1),
            "avg_total": round(sum(totals_list) / n, 1),
            "avg_margin": round(sum(margins_list) / n, 1),
            "ats_wins": ats_w,
            "ats_losses": ats_l,
            "ats_pushes": ats_p,
            "ou_overs": ou_o,
            "ou_unders": ou_u,
            "ou_pushes": ou_p,
            "recent_games": recent_games,
        }

    # ------------------------------------------------------------------
    # backtest_history 讀寫（歷史完賽比分與收盤賠率快取，供策略回測使用）
    # ------------------------------------------------------------------
    def save_backtest_games(self, records: list[dict[str, Any]]) -> int:
        """批次寫入或更新歷史完賽賽果與收盤賠率。"""
        if not records:
            return 0
        now_str = _now_tw_str()
        saved = 0
        try:
            with self._connect() as conn:
                for rec in records:
                    gid = str(rec.get("game_id", "")).strip()
                    if not gid:
                        continue
                    h_sc = _to_optional_int(rec.get("home_score"))
                    a_sc = _to_optional_int(rec.get("away_score"))
                    if h_sc is None or a_sc is None:
                        continue
                    extra_val = rec.get("extra", {})
                    extra_json = extra_val if isinstance(extra_val, str) else json.dumps(extra_val, ensure_ascii=False)
                    conn.execute(
                        """
                        INSERT INTO backtest_history (
                            game_id, game_date, sport,
                            home_team, home_abbr, away_team, away_abbr,
                            home_record, away_record, home_home_record, away_away_record,
                            home_b2b, away_b2b, home_score, away_score,
                            closing_spread, closing_total,
                            home_spread_odds, away_spread_odds,
                            over_odds, under_odds, odds_provider, extra_json, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        ON CONFLICT(game_id) DO UPDATE SET
                            game_date = excluded.game_date,
                            home_team = excluded.home_team,
                            away_team = excluded.away_team,
                            home_record = excluded.home_record,
                            away_record = excluded.away_record,
                            home_home_record = excluded.home_home_record,
                            away_away_record = excluded.away_away_record,
                            home_b2b = excluded.home_b2b,
                            away_b2b = excluded.away_b2b,
                            home_score = excluded.home_score,
                            away_score = excluded.away_score,
                            closing_spread = COALESCE(excluded.closing_spread, backtest_history.closing_spread),
                            closing_total = COALESCE(excluded.closing_total, backtest_history.closing_total),
                            home_spread_odds = COALESCE(excluded.home_spread_odds, backtest_history.home_spread_odds),
                            away_spread_odds = COALESCE(excluded.away_spread_odds, backtest_history.away_spread_odds),
                            over_odds = COALESCE(excluded.over_odds, backtest_history.over_odds),
                            under_odds = COALESCE(excluded.under_odds, backtest_history.under_odds),
                            odds_provider = CASE
                                WHEN excluded.odds_provider != '' THEN excluded.odds_provider
                                ELSE backtest_history.odds_provider
                            END,
                            extra_json = CASE
                                WHEN excluded.extra_json != '{}' THEN excluded.extra_json
                                ELSE backtest_history.extra_json
                            END,
                            updated_at = excluded.updated_at
                        """,
                        (
                            gid,
                            str(rec.get("game_date", "")),
                            str(rec.get("sport") or "nba"),
                            str(rec.get("home_team", "")),
                            str(rec.get("home_abbr", "")).upper(),
                            str(rec.get("away_team", "")),
                            str(rec.get("away_abbr", "")).upper(),
                            str(rec.get("home_record", "")),
                            str(rec.get("away_record", "")),
                            str(rec.get("home_home_record", "")),
                            str(rec.get("away_away_record", "")),
                            1 if rec.get("home_b2b") else 0,
                            1 if rec.get("away_b2b") else 0,
                            h_sc,
                            a_sc,
                            _to_optional_float(rec.get("closing_spread")),
                            _to_optional_float(rec.get("closing_total")),
                            _to_optional_float(rec.get("home_spread_odds")),
                            _to_optional_float(rec.get("away_spread_odds")),
                            _to_optional_float(rec.get("over_odds")),
                            _to_optional_float(rec.get("under_odds")),
                            str(rec.get("odds_provider", "")),
                            extra_json,
                            str(rec.get("updated_at") or now_str),
                        ),
                    )
                    saved += 1
        except sqlite3.Error as exc:
            logger.exception("寫入 backtest_history 失敗: %s", exc)
            return 0
        return saved

    def load_backtest_games(
        self,
        *,
        sport: str = "nba",
        days: int | None = None,
        require_spread: bool = True,
        limit: int = 500,
    ) -> list[dict[str, Any]]:
        """依日期由舊到新讀取歷史回測賽果與收盤賠率。"""
        try:
            conds = ["sport = ?"]
            params: list[Any] = [sport]
            if require_spread:
                conds.append("closing_spread IS NOT NULL")
            if days is not None and days > 0:
                cutoff = (datetime.now(TW_TZ) - timedelta(days=days + 1)).strftime("%Y-%m-%d")
                conds.append("game_date >= ?")
                params.append(cutoff)
            params.append(limit)
            where_sql = " AND ".join(conds)
            with self._connect() as conn:
                rows = conn.execute(
                    f"""
                    SELECT * FROM backtest_history
                    WHERE {where_sql}
                    ORDER BY game_date ASC, game_id ASC
                    LIMIT ?
                    """,
                    tuple(params),
                ).fetchall()
            out: list[dict[str, Any]] = []
            for r in rows:
                d = dict(r)
                d["home_b2b"] = bool(d.get("home_b2b"))
                d["away_b2b"] = bool(d.get("away_b2b"))
                try:
                    d["extra"] = json.loads(d.pop("extra_json", "{}") or "{}")
                except json.JSONDecodeError:
                    d["extra"] = {}
                out.append(d)
            return out
        except sqlite3.Error as exc:
            logger.exception("讀取 backtest_history 失敗: %s", exc)
            return []

    # ------------------------------------------------------------------
    # app_settings 讀寫（保存多莊家 API Key 等本機偏好設定）
    # ------------------------------------------------------------------
    def set_setting(self, key: str, value: str) -> bool:
        """寫入或更新本機設定值。"""
        now_str = _now_tw_str()
        try:
            with self._connect() as conn:
                conn.execute(
                    """
                    INSERT INTO app_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key.strip(), value.strip(), now_str),
                )
            return True
        except sqlite3.Error as exc:
            logger.exception("寫入 app_settings 失敗 (%s): %s", key, exc)
            return False

    def get_setting(self, key: str, default: str = "") -> str:
        """讀取本機設定值；查無資料或異常時回傳 default。"""
        try:
            with self._connect() as conn:
                row = conn.execute(
                    "SELECT value FROM app_settings WHERE key = ?",
                    (key.strip(),),
                ).fetchone()
            return str(row["value"]) if row is not None else default
        except sqlite3.Error as exc:
            logger.exception("讀取 app_settings 失敗 (%s): %s", key, exc)
            return default

    @staticmethod
    def _row_to_game_dict(row: sqlite3.Row) -> dict[str, Any]:
        """將 SQLite Row 轉換為應用程式統一使用的 dict 結構。"""
        data = dict(row)
        data["home_b2b"] = bool(data.get("home_b2b"))
        data["away_b2b"] = bool(data.get("away_b2b"))
        data["is_demo"] = bool(data.get("is_demo"))

        try:
            data["injuries"] = json.loads(data.pop("injuries_json", "[]") or "[]")
        except json.JSONDecodeError:
            data["injuries"] = []

        try:
            data["raw"] = json.loads(data.pop("raw_json", "{}") or "{}")
        except json.JSONDecodeError:
            data["raw"] = {}

        return data


def _to_optional_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (ValueError, TypeError):
        return None


def _to_optional_int(value: Any) -> int | None:
    if value is None or value == "":
        return None
    try:
        return int(round(float(value)))
    except (ValueError, TypeError):
        return None


def _infer_evaluated_side(log_row: dict[str, Any]) -> str:
    """相容舊版紀錄：若未存 evaluated_side，依預測分差與盤口推回原評估方向。"""
    side = str(log_row.get("evaluated_side") or "").strip().lower()
    if side in ("home", "away"):
        return side
    label = str(log_row.get("evaluated_side_label") or "")
    if "客隊" in label:
        return "away"
    if "主隊" in label:
        return "home"
    pm = float(log_row.get("predicted_margin") or 0.0)
    ms = float(log_row.get("market_spread") or 0.0)
    return "home" if (pm + ms) >= 0.0 else "away"


def evaluate_actual_outcomes(
    *,
    actual_home_score: int,
    actual_away_score: int,
    market_spread: float,
    evaluated_side: str,
    market_total: float | None = None,
    total_side_label: str = "",
) -> tuple[str, str]:
    """依實際比分結算讓分盤與大小分結果，回傳 (spread_outcome, total_outcome)。"""
    actual_margin = actual_home_score - actual_away_score
    home_cover_val = actual_margin + market_spread

    if abs(home_cover_val) < 1e-9:
        spread_outcome = "push"
    elif evaluated_side == "away":
        spread_outcome = "win" if home_cover_val < 0 else "loss"
    else:
        spread_outcome = "win" if home_cover_val > 0 else "loss"

    total_outcome = ""
    if market_total is not None and total_side_label:
        actual_total = actual_home_score + actual_away_score
        diff = actual_total - market_total
        if abs(diff) < 1e-9:
            total_outcome = "push"
        elif "大分" in total_side_label or "Over" in total_side_label:
            total_outcome = "win" if diff > 0 else "loss"
        elif "小分" in total_side_label or "Under" in total_side_label:
            total_outcome = "win" if diff < 0 else "loss"

    return spread_outcome, total_outcome
