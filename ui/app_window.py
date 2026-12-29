"""CustomTkinter 桌面主視窗 v2.0（全繁體中文、即時記分板、多莊家賠率自動 EV 比價與全影響因子）。

核心防呆與穩定性設計：
1. 所有網路抓取（主賽程、自動刷新、單場進階數據）皆於 daemon 背景執行緒執行，
   並透過 queue.Queue 由主執行緒安全輪詢更新畫面，100% 避免跨執行緒 Tkinter 閃退。
2. 所有隊名、狀態、盤口與傷病狀態全面呈現繁體中文。
3. 支援即時與最終比分、各節比分表、每 60 秒自動刷新開關。
4. 自動套用抓到的真實博彩公司讓分盤與小數賠率算出期望值（EV%），並支援設定 The Odds API Key 啟用 Bet365 / Pinnacle 等多莊家比價。
"""

from __future__ import annotations

import logging
import queue
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta, timezone
from tkinter import messagebox
from typing import Any

import customtkinter as ctk

import config
from database import DatabaseManager
from engine.predictor import (
    BookmakerEvaluation,
    PredictionResult,
    estimate_injury_suggestion,
    evaluate_bookmakers,
    evaluate_from_game_dict,
    format_betting_copy_text,
)
from engine.report_exporter import (
    build_daily_slate_a4_html,
    build_single_game_a4_html,
    export_html_to_file,
)
from license_manager import LicenseStatus, load_saved_license_status
from scrapers.nba_fetcher import FetchResult, NBAFetcher, localize_game_dict
from scrapers.soccer_fetcher import SoccerFetcher
from ui.backtest_dialog import BacktestDialog
from ui.dialogs import HistoryDialog, UserGuideDialog
from ui.license_dialog import LicenseInfoDialog

logger = logging.getLogger(__name__)

FONT_FAMILY = "Microsoft JhengHei UI"
TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


class NBAAnalyzerApp(ctk.CTk):
    """NBA 即時比分、全因子賽前數據與多莊家運彩期望值分析桌面主視窗。"""

    def __init__(
        self,
        db: DatabaseManager | None = None,
        fetcher: NBAFetcher | None = None,
        *,
        auto_fetch_on_start: bool = True,
        license_status: LicenseStatus | None = None,
    ) -> None:
        super().__init__()

        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")

        self.db = db or DatabaseManager()
        self.fetcher = fetcher or NBAFetcher(db=self.db)
        self.soccer_fetcher = SoccerFetcher(db=self.db)
        self.license_status = license_status

        self.active_league_key: str = "tw_all"  # "tw_all" | "nba" | "soccer_all" | "eng.1" | "esp.1" | "ger.1" | "ita.1"
        self._last_copy_text: str = ""
        self._last_prediction: PredictionResult | None = None
        self._last_fetch_upcoming: bool = False

        self._all_games: list[dict[str, Any]] = []
        self.games: list[dict[str, Any]] = []
        self.active_sport_filter: str = "all"   # 動態球種篩選
        self.active_parlay_filter: str = "all"  # "all" | "single" | "parlay2"
        self._sport_filter_buttons: dict[str, ctk.CTkButton] = {}
        self.selected_game: dict[str, Any] | None = None
        self._game_buttons: dict[str, Any] = {}
        self._detail_cache: dict[str, dict[str, Any]] = {}
        self._is_fetching: bool = False
        self._last_fetch_date: str | None = None
        self._last_fetch_demo: bool = False
        self._active_bookmaker_name: str = ""
        self._active_bookmaker_raw: dict[str, Any] | None = None

        self._fetch_queue: queue.Queue[FetchResult] = queue.Queue()
        self._detail_queue: queue.Queue[tuple[str, dict[str, Any]]] = queue.Queue()
        self._auto_refresh_job: str | None = None

        # 主視窗屬性
        self.title(f"{config.APP_TITLE} v{config.APP_VERSION}")
        self.geometry("1320x840")
        self.minsize(1100, 720)
        self.configure(fg_color=config.COLORS["bg_main"])

        self.report_callback_exception = self._handle_tk_exception  # type: ignore[assignment]

        # 狀態變數
        self.home_b2b_var = tk.BooleanVar(value=False)
        self.away_b2b_var = tk.BooleanVar(value=False)
        self.auto_refresh_var = tk.BooleanVar(value=False)
        self.prefer_tw_json_var = tk.BooleanVar(value=True)
        self.parlay_filter_var = tk.StringVar(value="全部")
        self.bet_side_var = tk.StringVar(value="自動檢視偏差方")

        self._build_layout()
        self._load_initial_cache()
        self.after(200, self._poll_detail_queue)

        if auto_fetch_on_start:
            self.after(250, lambda: self.start_fetch_games(date_yyyymmdd=None, use_demo=False))
        if self.license_status is not None:
            self.after(600_000, self._periodic_license_check)

    # ------------------------------------------------------------------
    # 主佈局建構
    # ------------------------------------------------------------------
    def _build_layout(self) -> None:
        self.grid_columnconfigure(0, weight=0, minsize=335)
        self.grid_columnconfigure(1, weight=1)
        self.grid_rowconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=0)

        self._build_left_sidebar()
        self._build_right_workspace()
        self._build_status_bar()

    def _build_left_sidebar(self) -> None:
        c = config.COLORS
        sidebar = ctk.CTkFrame(
            self,
            width=335,
            corner_radius=0,
            fg_color=c["bg_panel"],
            border_width=1,
            border_color=c["border"],
        )
        sidebar.grid(row=0, column=0, sticky="nsew")
        sidebar.grid_propagate(False)
        sidebar.grid_columnconfigure(0, weight=1)
        sidebar.grid_rowconfigure(7, weight=1)

        # 標題區
        header = ctk.CTkFrame(sidebar, fg_color="transparent")
        header.grid(row=0, column=0, sticky="ew", padx=14, pady=(12, 4))

        ctk.CTkLabel(
            header,
            text="NBA & 足球 賽前數據情報儀",
            font=ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).pack(fill="x")

        ctk.CTkLabel(
            header,
            text="客觀基本面 ｜ 四要素效率 ｜ 歷史統計研究",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_muted"],
            anchor="w",
        ).pack(fill="x", pady=(2, 0))

        # 球種／聯賽切換列（NBA + 英超/西甲/德甲/義甲）
        league_box = ctk.CTkFrame(sidebar, fg_color=c["bg_card"], corner_radius=8, border_width=1, border_color=c["border"])
        league_box.grid(row=1, column=0, sticky="ew", padx=14, pady=(4, 6))
        league_box.grid_columnconfigure((0, 1, 2), weight=1)

        self._league_buttons: dict[str, ctk.CTkButton] = {}
        league_items = [
            ("tw_all", "🇹🇼 全部2關內"),
            ("nba", "🏀 NBA"),
            ("soccer_all", "⚽ 足球"),
            ("eng.1", "英超"),
            ("esp.1", "西甲"),
            ("ger.1", "德甲"),
        ]
        for idx, (l_key, l_label) in enumerate(league_items):
            r, col = divmod(idx, 3)
            btn = ctk.CTkButton(
                league_box,
                text=l_label,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
                height=28,
                corner_radius=6,
                fg_color=c["accent_yellow"] if l_key == self.active_league_key else c["bg_input"],
                hover_color=c["accent_yellow_hover"] if l_key == self.active_league_key else c["button_secondary_hover"],
                text_color=c["text_on_yellow"] if l_key == self.active_league_key else c["text_primary"],
                command=lambda k=l_key: self._switch_league(k),
            )
            btn.grid(row=r, column=col, sticky="ew", padx=3, pady=3)
            self._league_buttons[l_key] = btn

        # 操作按鈕區
        btn_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
        btn_frame.grid(row=2, column=0, sticky="ew", padx=14, pady=(2, 6))
        btn_frame.grid_columnconfigure((0, 1), weight=1)

        self.btn_refresh_today = ctk.CTkButton(
            btn_frame,
            text="更新今日即時比分",
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            height=36,
            command=lambda: self.start_fetch_games(date_yyyymmdd=None, use_demo=False, upcoming=False),
        )
        self.btn_refresh_today.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        self.btn_refresh_tomorrow = ctk.CTkButton(
            btn_frame,
            text="明日 / 近期盤口",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            height=30,
            command=self._fetch_upcoming_slate,
        )
        self.btn_refresh_tomorrow.grid(row=1, column=0, sticky="ew", padx=(0, 3), pady=(0, 6))

        self.btn_demo_mode = ctk.CTkButton(
            btn_frame,
            text="模擬模式 (Demo)",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["accent_yellow"],
            height=30,
            command=lambda: self.start_fetch_games(date_yyyymmdd=None, use_demo=True, upcoming=False),
        )
        self.btn_demo_mode.grid(row=1, column=1, sticky="ew", padx=(3, 0), pady=(0, 6))

        # 歷史紀錄與使用說明按鈕列
        self.btn_history = ctk.CTkButton(
            btn_frame,
            text="📊 歷史紀錄與對獎",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color="#1E3A5F",
            hover_color="#254B7A",
            text_color="#E0F2FE",
            height=30,
            command=self._open_history_dialog,
        )
        self.btn_history.grid(row=2, column=0, sticky="ew", padx=(0, 3), pady=(0, 6))

        self.btn_user_guide = ctk.CTkButton(
            btn_frame,
            text="❓ 使用說明",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color="#2E2A14",
            hover_color="#453E1B",
            border_width=1,
            border_color=c["accent_yellow"],
            text_color=c["accent_yellow"],
            height=30,
            command=self._open_user_guide,
        )
        self.btn_user_guide.grid(row=2, column=1, sticky="ew", padx=(3, 0), pady=(0, 6))

        self.btn_odds_settings = ctk.CTkButton(
            btn_frame,
            text="多莊家盤口設定 (Bet365 / Pinnacle)",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color="#262626",
            hover_color=c["button_secondary_hover"],
            border_width=1,
            border_color=c["border"],
            text_color=c["text_secondary"],
            height=28,
            command=self._open_odds_settings_dialog,
        )
        self.btn_odds_settings.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(0, 6))

        self.btn_export_single_a4 = ctk.CTkButton(
            btn_frame,
            text="📄 匯出單場 A4 情報",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color="#141414",
            hover_color="#2A2A2A",
            border_width=1,
            border_color=c["accent_yellow"],
            text_color=c["accent_yellow"],
            height=28,
            command=self._export_single_a4_report,
        )
        self.btn_export_single_a4.grid(row=4, column=0, sticky="ew", padx=(0, 3))

        self.btn_export_daily_a4 = ctk.CTkButton(
            btn_frame,
            text="📑 匯出當日 A4 總覽",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color="#141414",
            hover_color="#2A2A2A",
            border_width=1,
            border_color=c["text_primary"],
            text_color=c["text_primary"],
            height=28,
            command=self._export_daily_a4_report,
        )
        self.btn_export_daily_a4.grid(row=4, column=1, sticky="ew", padx=(3, 0))

        self.btn_backtest = ctk.CTkButton(
            btn_frame,
            text="📈 策略回測・ROI 與資金曲線",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color="#143322",
            hover_color="#1B4730",
            border_width=1,
            border_color=c["positive_green"],
            text_color="#86EFAC",
            height=30,
            command=self._open_backtest_dialog,
        )
        self.btn_backtest.grid(row=5, column=0, columnspan=2, sticky="ew", pady=(6, 0))

        # 資料來源切換（台灣運彩 JSON vs ESPN 國際盤）與自動刷新開關
        auto_row = ctk.CTkFrame(sidebar, fg_color="transparent")
        auto_row.grid(row=3, column=0, sticky="ew", padx=16, pady=(4, 2))
        self.sw_prefer_tw_json = ctk.CTkSwitch(
            auto_row,
            text="優先台灣運彩過2關 JSON（關＝ESPN）",
            variable=self.prefer_tw_json_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            text_color=c["accent_yellow"],
            progress_color=c["accent_yellow"],
            button_color="#FFFFFF",
            command=self._on_toggle_tw_json_source,
        )
        self.sw_prefer_tw_json.pack(anchor="w", pady=(0, 4))

        self.sw_auto_refresh = ctk.CTkSwitch(
            auto_row,
            text="每 60 秒自動刷新即時比分",
            variable=self.auto_refresh_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
            progress_color=c["accent_yellow"],
            button_color="#FFFFFF",
            command=self._toggle_auto_refresh,
        )
        self.sw_auto_refresh.pack(anchor="w")

        # 過關條件快速篩選（全部 / 僅看單場 / 須過2關）
        self.seg_parlay_filter = ctk.CTkSegmentedButton(
            sidebar,
            values=["全部", "僅看單場", "須過2關"],
            variable=self.parlay_filter_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            selected_color=c["accent_yellow"],
            selected_hover_color=c["accent_yellow_hover"],
            text_color=c["text_primary"],
            unselected_color=c["bg_input"],
            unselected_hover_color=c["button_secondary_hover"],
            command=self._on_parlay_filter_changed,
        )
        self.seg_parlay_filter.grid(row=4, column=0, sticky="ew", padx=14, pady=(4, 2))

        # 動態運動分類篩選列（依 JSON 實際包含之球種自動產生）
        self.sport_filter_frame = ctk.CTkFrame(sidebar, fg_color="transparent")
        self.sport_filter_frame.grid(row=5, column=0, sticky="ew", padx=14, pady=(2, 2))

        # 賽程數量標題
        self.lbl_game_count = ctk.CTkLabel(
            sidebar,
            text="賽程列表（0 場）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_game_count.grid(row=6, column=0, sticky="ew", padx=16, pady=(2, 4))

        # 可捲動賽程列表
        self.games_scroll = ctk.CTkScrollableFrame(
            sidebar,
            fg_color=c["bg_main"],
            corner_radius=8,
            border_width=1,
            border_color=c["border"],
        )
        self.games_scroll.grid(row=7, column=0, sticky="nsew", padx=12, pady=(0, 12))
        self.games_scroll.grid_columnconfigure(0, weight=1)

    def _build_right_workspace(self) -> None:
        c = config.COLORS
        self.right_scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=c["bg_main"],
            corner_radius=0,
        )
        self.right_scroll.grid(row=0, column=1, sticky="nsew", padx=(4, 0))
        self.right_scroll.grid_columnconfigure(0, weight=1)

        self._build_mode_status_banner(self.right_scroll)
        self._build_scoreboard_and_stats_card(self.right_scroll)
        self._build_locked_detail_card(self.right_scroll)
        self._build_intel_comparison_card(self.right_scroll)
        self._build_bookmakers_and_adjust_card(self.right_scroll)
        self._build_ev_calculator_card(self.right_scroll)
        self._update_license_banner()

    def _build_mode_status_banner(self, parent: ctk.CTkFrame) -> None:
        c = config.COLORS
        self.mode_banner = ctk.CTkFrame(
            parent,
            fg_color="#1D1A0F",
            corner_radius=8,
            border_width=1,
            border_color=c["accent_yellow"],
        )
        self.mode_banner.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 2))
        self.mode_banner.grid_columnconfigure(0, weight=1)

        self.lbl_mode_status = ctk.CTkLabel(
            self.mode_banner,
            text="目前為體驗模式（可免費瀏覽賽程列表＋第 1 場完整示範）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        )
        self.lbl_mode_status.grid(row=0, column=0, sticky="ew", padx=12, pady=7)

        self.btn_mode_unlock = ctk.CTkButton(
            self.mode_banner,
            text="🔓 立即開通完整版",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            height=28,
            width=145,
            command=lambda: self._open_license_info(),
        )
        self.btn_mode_unlock.grid(row=0, column=1, padx=(8, 12), pady=6)

    def _build_locked_detail_card(self, parent: ctk.CTkFrame) -> None:
        c = config.COLORS
        self.locked_detail_card = ctk.CTkFrame(
            parent,
            fg_color="#17171A",
            corner_radius=12,
            border_width=2,
            border_color=c["accent_yellow"],
        )
        self.locked_detail_card.grid(row=2, column=0, sticky="ew", padx=14, pady=10)
        self.locked_detail_card.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.locked_detail_card,
            text="🔒 此場完整進階分析與模型指標為【完整版專屬】",
            font=ctk.CTkFont(family=FONT_FAMILY, size=16, weight="bold"),
            text_color=c["accent_yellow"],
        ).grid(row=0, column=0, padx=20, pady=(20, 6))

        ctk.CTkLabel(
            self.locked_detail_card,
            text=(
                "體驗模式可免費檢視所有賽程、基本戰績、盤口與第 1 場完整示範。\n"
                "輸入授權開通碼即可立即解鎖全場次：\n"
                "• 模型預測分差 / 盤口偏差值 (Edge) / 勝率與期望值 (EV%) / 1/4 凱利比例\n"
                "• 球隊 vs 球隊四要素（eFG% / TOV% / ORB% / FTr）與近 5・10 場效率對比\n"
                "• 傷兵影響權重明細、多莊家比價、歷史統計追蹤與 A4 情報表匯出"
            ),
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
            justify="center",
        ).grid(row=1, column=0, padx=24, pady=(0, 14))

        ctk.CTkButton(
            self.locked_detail_card,
            text="🔓 輸入開通碼立即解鎖完整版",
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            height=40,
            width=260,
            command=lambda: self._open_license_info("輸入開通碼即可立即解鎖此場與當日全場次進階分析！"),
        ).grid(row=2, column=0, pady=(0, 20))

        self.locked_detail_card.grid_remove()

    # ---- 右側頂部：即時記分板、各節比分與完整影響數據 ----
    def _build_scoreboard_and_stats_card(self, parent: ctk.CTkFrame) -> None:
        c = config.COLORS
        card = ctk.CTkFrame(
            parent,
            fg_color=c["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=c["border"],
        )
        card.grid(row=1, column=0, sticky="ew", padx=14, pady=(8, 8))
        card.grid_columnconfigure(0, weight=1)

        # 頂部即時記分板
        sb_frame = ctk.CTkFrame(card, fg_color=c["bg_panel"], corner_radius=8)
        sb_frame.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 6))
        sb_frame.grid_columnconfigure((0, 2), weight=2)
        sb_frame.grid_columnconfigure(1, weight=1)

        # 客隊區
        away_box = ctk.CTkFrame(sb_frame, fg_color="transparent")
        away_box.grid(row=0, column=0, sticky="ew", padx=12, pady=10)
        self.lbl_away_title = ctk.CTkLabel(
            away_box,
            text="客隊：--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold"),
            text_color=c["text_primary"],
            anchor="w",
        )
        self.lbl_away_title.pack(anchor="w")
        self.lbl_away_sub = ctk.CTkLabel(
            away_box,
            text="戰績 -- ｜ 近10場 --",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_muted"],
            anchor="w",
        )
        self.lbl_away_sub.pack(anchor="w", pady=(2, 0))

        # 中央即時比分與狀態
        center_box = ctk.CTkFrame(sb_frame, fg_color="transparent")
        center_box.grid(row=0, column=1, sticky="ew", padx=6, pady=8)
        self.lbl_score_big = ctk.CTkLabel(
            center_box,
            text="VS",
            font=ctk.CTkFont(family=FONT_FAMILY, size=28, weight="bold"),
            text_color=c["accent_yellow"],
        )
        self.lbl_score_big.pack()
        self.lbl_live_status = ctk.CTkLabel(
            center_box,
            text="請選擇賽事",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
        )
        self.lbl_live_status.pack(pady=(2, 0))
        self.lbl_start_time = ctk.CTkLabel(
            center_box,
            text="--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_muted"],
        )
        self.lbl_start_time.pack()

        # 主隊區
        home_box = ctk.CTkFrame(sb_frame, fg_color="transparent")
        home_box.grid(row=0, column=2, sticky="ew", padx=12, pady=10)
        self.lbl_home_title = ctk.CTkLabel(
            home_box,
            text="主隊：--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold"),
            text_color=c["text_primary"],
            anchor="e",
        )
        self.lbl_home_title.pack(anchor="e")
        self.lbl_home_sub = ctk.CTkLabel(
            home_box,
            text="戰績 -- ｜ 近10場 --",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_muted"],
            anchor="e",
        )
        self.lbl_home_sub.pack(anchor="e", pady=(2, 0))

        # 各節比分條（進行中或已結束時顯示）
        self.lbl_linescores = ctk.CTkLabel(
            sb_frame,
            text="",
            font=ctk.CTkFont(family="Consolas", size=12),
            text_color=c["text_secondary"],
            justify="center",
        )
        self.lbl_linescores.grid(row=1, column=0, columnspan=3, sticky="ew", padx=12, pady=(0, 8))
        self.lbl_linescores.grid_remove()

        # 影響因子警示標籤區（B2B / 4天3戰 / 休兵差 / 丹佛高海拔 / 盤口走勢）
        self.badges_frame = ctk.CTkFrame(card, fg_color="transparent")
        self.badges_frame.grid(row=1, column=0, sticky="ew", padx=16, pady=(2, 6))

        # 核心影響比賽數據對比表
        stats_grid = ctk.CTkFrame(card, fg_color=c["bg_panel"], corner_radius=8)
        stats_grid.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 6))
        for col in range(9):
            stats_grid.grid_columnconfigure(col, weight=1)

        headers = ["主/客", "球隊", "總戰績", "主/客戰績", "近10場", "場均得分", "場均失分", "淨勝分", "氣勢/休兵"]
        self.stats_header_labels: list[ctk.CTkLabel] = []
        for idx, text in enumerate(headers):
            hl = ctk.CTkLabel(
                stats_grid,
                text=text,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
                text_color=c["accent_yellow"],
            )
            hl.grid(row=0, column=idx, padx=4, pady=(8, 4))
            self.stats_header_labels.append(hl)

        self.away_stat_labels: list[ctk.CTkLabel] = []
        self.home_stat_labels: list[ctk.CTkLabel] = []

        for row_idx, (role_text, target_list) in enumerate(
            [("客隊", self.away_stat_labels), ("主隊", self.home_stat_labels)],
            start=1,
        ):
            ctk.CTkLabel(
                stats_grid,
                text=role_text,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
                text_color=c["text_secondary"],
            ).grid(row=row_idx, column=0, padx=4, pady=(2, 8 if row_idx == 2 else 4))

            for col_idx in range(1, 9):
                lbl = ctk.CTkLabel(
                    stats_grid,
                    text="--",
                    font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                    text_color=c["text_primary"],
                )
                lbl.grid(row=row_idx, column=col_idx, padx=4, pady=(2, 8 if row_idx == 2 else 4))
                target_list.append(lbl)

        # 進階攻防效率與 BPI 預測列（背景抓取 summary 後自動填入）
        self.lbl_advanced_stats = ctk.CTkLabel(
            card,
            text="進階攻防數據（投籃% / 三分% / 籃板 / 助攻 / 失誤 / BPI 勝率）：選擇比賽後自動載入",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
            anchor="w",
            justify="left",
        )
        self.lbl_advanced_stats.grid(row=3, column=0, sticky="ew", padx=16, pady=(2, 6))

        # 傷病情報簡表 + 一鍵帶入建議扣分
        inj_top = ctk.CTkFrame(card, fg_color="transparent")
        inj_top.grid(row=4, column=0, sticky="ew", padx=16, pady=(0, 2))
        inj_top.grid_columnconfigure(0, weight=1)

        self.lbl_inj_header = ctk.CTkLabel(
            inj_top,
            text="傷病情報摘要（ESPN 公開回報，繁中狀態）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_inj_header.grid(row=0, column=0, sticky="w")

        self.btn_apply_inj_suggest = ctk.CTkButton(
            inj_top,
            text="套用建議傷兵扣分",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["accent_yellow"],
            width=130,
            height=24,
            command=self._apply_suggested_injuries,
        )
        self.btn_apply_inj_suggest.grid(row=0, column=1, sticky="e")

        self.txt_injuries = ctk.CTkTextbox(
            card,
            height=68,
            fg_color=c["bg_panel"],
            text_color=c["text_secondary"],
            border_width=1,
            border_color=c["border"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            wrap="word",
        )
        self.txt_injuries.grid(row=5, column=0, sticky="ew", padx=16, pady=(2, 12))
        self._set_textbox_readonly(self.txt_injuries, "尚未選擇比賽。")

    # ---- 右側中上段：數據情報對比面板（球隊 vs 球隊）＋ 歷史過盤與盤口快照 ----
    def _build_intel_comparison_card(self, parent: ctk.CTkFrame) -> None:
        c = config.COLORS
        self.intel_card = ctk.CTkFrame(
            parent,
            fg_color=c["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=c["border"],
        )
        card = self.intel_card
        card.grid(row=2, column=0, sticky="ew", padx=14, pady=6)
        card.grid_columnconfigure(0, weight=1)

        top_row = ctk.CTkFrame(card, fg_color="transparent")
        top_row.grid(row=0, column=0, sticky="ew", padx=16, pady=(12, 6))
        top_row.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            top_row,
            text="數據情報對比面板（球隊 vs 球隊：整季效率 / 近 5・10 場得失分 / 四要素）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        ctk.CTkButton(
            top_row,
            text="📄 匯出本場 A4 情報表",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            width=145,
            height=26,
            command=self._export_single_a4_report,
        ).grid(row=0, column=1, sticky="e")

        # 左右並排對比表格
        tbl = ctk.CTkFrame(card, fg_color=c["bg_panel"], corner_radius=8)
        tbl.grid(row=1, column=0, sticky="ew", padx=16, pady=(0, 8))
        tbl.grid_columnconfigure(0, weight=2)
        tbl.grid_columnconfigure(1, weight=2)
        tbl.grid_columnconfigure(2, weight=2)

        self.lbl_intel_col_away = ctk.CTkLabel(
            tbl,
            text="客隊：--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
        )
        self.lbl_intel_col_away.grid(row=0, column=0, padx=8, pady=(8, 4))

        ctk.CTkLabel(
            tbl,
            text="客觀數據指標（僅供賽事研究）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            text_color=c["text_muted"],
        ).grid(row=0, column=1, padx=8, pady=(8, 4))

        self.lbl_intel_col_home = ctk.CTkLabel(
            tbl,
            text="主隊：--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
        )
        self.lbl_intel_col_home.grid(row=0, column=2, padx=8, pady=(8, 4))

        self._intel_metric_defs: list[tuple[str, str]] = [
            ("season_ppg", "整季場均得分 / 失分"),
            ("l5_ppg", "近 5 場平均得失分 / 總分"),
            ("l10_ppg", "近 10 場平均得失分 / 總分"),
            ("pace_rtg", "估算節奏 (Pace) / 攻防效率 (ORtg・DRtg)"),
            ("four_efg_tov", "四要素：有效命中率 (eFG%) / 失誤率 (TOV%)"),
            ("four_orb_ftr", "四要素：進攻籃板率 (ORB%) / 罰球率 (FTr)"),
            ("shoot_splits", "傳統命中率 (FG% / 3P% / FT%)"),
        ]
        self._intel_rows: dict[str, tuple[ctk.CTkLabel, ctk.CTkLabel]] = {}
        for r_idx, (m_key, m_label) in enumerate(self._intel_metric_defs, start=1):
            pad_b = 8 if r_idx == len(self._intel_metric_defs) else 3
            a_lbl = ctk.CTkLabel(
                tbl,
                text="--",
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                text_color=c["text_primary"],
            )
            a_lbl.grid(row=r_idx, column=0, padx=8, pady=(2, pad_b))

            ctk.CTkLabel(
                tbl,
                text=m_label,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                text_color=c["text_secondary"],
            ).grid(row=r_idx, column=1, padx=8, pady=(2, pad_b))

            h_lbl = ctk.CTkLabel(
                tbl,
                text="--",
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                text_color=c["text_primary"],
            )
            h_lbl.grid(row=r_idx, column=2, padx=8, pady=(2, pad_b))
            self._intel_rows[m_key] = (a_lbl, h_lbl)

        # 歷史過盤、大小分趨勢與盤口快照區
        trend_box = ctk.CTkFrame(card, fg_color=c["bg_panel"], corner_radius=8, border_width=1, border_color=c["border"])
        trend_box.grid(row=2, column=0, sticky="ew", padx=16, pady=(0, 12))
        trend_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            trend_box,
            text="歷史統計參考：本機盤口快照與近期得失分／大小分趨勢",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 2))

        self.lbl_trends_summary = ctk.CTkLabel(
            trend_box,
            text="選擇賽事後自動彙整本機 SQLite 歷史過盤、得失分分布與盤口快照。",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_secondary"],
            anchor="w",
            justify="left",
        )
        self.lbl_trends_summary.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 8))

        # 台灣運彩過關提醒與外部情報摘要區塊（隨 intel_card 於未開通時自動鎖定隱藏）
        self.news_summary_box = ctk.CTkFrame(card, fg_color="#1D1A0F", corner_radius=8, border_width=1, border_color=c["accent_yellow"])
        self.news_summary_box.grid(row=3, column=0, sticky="ew", padx=16, pady=(0, 12))
        self.news_summary_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            self.news_summary_box,
            text="📰 台灣運彩過關標的提醒 ＆ 外部情報摘要",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 2))

        self.lbl_news_summary = ctk.CTkLabel(
            self.news_summary_box,
            text="",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_primary"],
            anchor="w",
            justify="left",
            wraplength=820,
        )
        self.lbl_news_summary.grid(row=1, column=0, sticky="ew", padx=12, pady=(0, 10))
        self.news_summary_box.grid_remove()

    # ---- 右側中段：各大莊家即時盤口對照與變數微調 ----
    def _build_bookmakers_and_adjust_card(self, parent: ctk.CTkFrame) -> None:
        c = config.COLORS
        self.bookmakers_card = ctk.CTkFrame(
            parent,
            fg_color=c["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=c["border"],
        )
        card = self.bookmakers_card
        card.grid(row=3, column=0, sticky="ew", padx=14, pady=6)
        card.grid_columnconfigure((0, 1, 2, 3), weight=1)

        # 多莊家即時盤口比價標題
        bm_top = ctk.CTkFrame(card, fg_color="transparent")
        bm_top.grid(row=0, column=0, columnspan=4, sticky="ew", padx=16, pady=(12, 6))
        bm_top.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            bm_top,
            text="國際博彩公司即時讓分盤與自動 EV% 比價（點擊可切換套用該莊家賠率）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w")

        self.lbl_odds_hint = ctk.CTkLabel(
            bm_top,
            text="",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_muted"],
            anchor="e",
        )
        self.lbl_odds_hint.grid(row=0, column=1, sticky="e")

        self.bookmakers_frame = ctk.CTkFrame(card, fg_color=c["bg_panel"], corner_radius=8)
        self.bookmakers_frame.grid(row=1, column=0, columnspan=4, sticky="ew", padx=16, pady=(0, 10))
        self.bookmakers_frame.grid_columnconfigure(0, weight=1)

        # 即時變數微調區
        ctk.CTkLabel(
            card,
            text="即時變數微調（自動連動重算各莊家 EV% 與凱利注碼）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        ).grid(row=2, column=0, columnspan=4, sticky="ew", padx=16, pady=(2, 6))

        self.chk_home_b2b = ctk.CTkCheckBox(
            card,
            text=f"主隊背靠背 B2B ({config.B2B_PENALTY_HOME:+.1f} 分)",
            variable=self.home_b2b_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_primary"],
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            checkmark_color=c["text_on_yellow"],
            command=self._on_variable_changed,
        )
        self.chk_home_b2b.grid(row=3, column=0, sticky="w", padx=16, pady=(0, 12))

        self.chk_away_b2b = ctk.CTkCheckBox(
            card,
            text=f"客隊背靠背 B2B ({config.B2B_PENALTY_AWAY:+.1f} 分)",
            variable=self.away_b2b_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_primary"],
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            checkmark_color=c["text_on_yellow"],
            command=self._on_variable_changed,
        )
        self.chk_away_b2b.grid(row=3, column=1, sticky="w", padx=8, pady=(0, 12))

        inj_h_box = ctk.CTkFrame(card, fg_color="transparent")
        inj_h_box.grid(row=3, column=2, sticky="ew", padx=8, pady=(0, 12))
        self.lbl_home_inj_cap = ctk.CTkLabel(
            inj_h_box,
            text="主隊傷兵扣分：",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
        )
        self.lbl_home_inj_cap.pack(side="left")
        self.entry_home_injury = ctk.CTkEntry(
            inj_h_box,
            width=72,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
        )
        self.entry_home_injury.pack(side="left", padx=(4, 0))
        self.entry_home_injury.insert(0, "0.0")
        self.entry_home_injury.bind("<Return>", lambda _e: self._on_variable_changed())

        inj_a_box = ctk.CTkFrame(card, fg_color="transparent")
        inj_a_box.grid(row=3, column=3, sticky="ew", padx=(8, 16), pady=(0, 12))
        self.lbl_away_inj_cap = ctk.CTkLabel(
            inj_a_box,
            text="客隊傷兵扣分：",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
        )
        self.lbl_away_inj_cap.pack(side="left")
        self.entry_away_injury = ctk.CTkEntry(
            inj_a_box,
            width=72,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
        )
        self.entry_away_injury.pack(side="left", padx=(4, 0))
        self.entry_away_injury.insert(0, "0.0")
        self.entry_away_injury.bind("<Return>", lambda _e: self._on_variable_changed())

    # ---- 右側下段：運彩盤口與 EV 計算機 ----
    def _build_ev_calculator_card(self, parent: ctk.CTkFrame) -> None:
        c = config.COLORS
        self.ev_card = ctk.CTkFrame(
            parent,
            fg_color=c["bg_card"],
            corner_radius=10,
            border_width=1,
            border_color=c["border"],
        )
        card = self.ev_card
        card.grid(row=4, column=0, sticky="ew", padx=14, pady=(6, 14))
        card.grid_columnconfigure((0, 1, 2, 3), weight=1)

        ctk.CTkLabel(
            card,
            text="盤口估值與客觀統計精算機（僅供賽事研究參考，可手動微調參數）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, columnspan=4, sticky="ew", padx=16, pady=(12, 8))

        labels = [
            "主隊讓分盤（主讓負 / 受讓正）",
            "盤口大小分（選填）",
            "小數賠率（自動帶入參考賠率）",
            "統計評估方向",
        ]
        self.calc_field_labels: list[ctk.CTkLabel] = []
        for idx, text in enumerate(labels):
            fl = ctk.CTkLabel(
                card,
                text=text,
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                text_color=c["text_secondary"],
                anchor="w",
            )
            fl.grid(row=1, column=idx, sticky="w", padx=(16 if idx == 0 else 8, 8), pady=(0, 2))
            self.calc_field_labels.append(fl)

        self.entry_spread = ctk.CTkEntry(
            card,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            placeholder_text="例如 -5.5 或 +3.5",
        )
        self.entry_spread.grid(row=2, column=0, sticky="ew", padx=(16, 8), pady=(0, 10))
        self.entry_spread.bind("<Return>", lambda _e: self.calculate_and_display(use_manual_odds=True))

        self.entry_total = ctk.CTkEntry(
            card,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            placeholder_text="例如 226.5",
        )
        self.entry_total.grid(row=2, column=1, sticky="ew", padx=8, pady=(0, 10))
        self.entry_total.bind("<Return>", lambda _e: self.calculate_and_display(use_manual_odds=True))

        self.entry_odds = ctk.CTkEntry(
            card,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            placeholder_text="1.91",
        )
        self.entry_odds.grid(row=2, column=2, sticky="ew", padx=8, pady=(0, 10))
        self.entry_odds.insert(0, f"{config.DEFAULT_DECIMAL_ODDS:.2f}")
        self.entry_odds.bind("<Return>", lambda _e: self.calculate_and_display(use_manual_odds=True))

        self.seg_bet_side = ctk.CTkSegmentedButton(
            card,
            values=["自動檢視偏差方", "檢視主隊盤口", "檢視客隊盤口"],
            variable=self.bet_side_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            selected_color="#A16207",
            selected_hover_color="#854D0E",
            text_color=c["text_primary"],
            unselected_color=c["bg_input"],
            unselected_hover_color=c["button_secondary_hover"],
            command=lambda _v: self._on_variable_changed(),
        )
        self.seg_bet_side.grid(row=2, column=3, sticky="ew", padx=(8, 16), pady=(0, 10))

        # 計算按鈕與驗證訊息
        action_row = ctk.CTkFrame(card, fg_color="transparent")
        action_row.grid(row=3, column=0, columnspan=4, sticky="ew", padx=16, pady=(0, 10))
        action_row.grid_columnconfigure(2, weight=1)

        self.btn_calculate = ctk.CTkButton(
            action_row,
            text="即時計算並存檔",
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            width=165,
            height=38,
            command=lambda: self.calculate_and_display(save_log=True, use_manual_odds=True),
        )
        self.btn_calculate.grid(row=0, column=0, sticky="w")

        self.btn_open_history_inline = ctk.CTkButton(
            action_row,
            text="📊 查看歷史紀錄",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            width=130,
            height=38,
            command=self._open_history_dialog,
        )
        self.btn_open_history_inline.grid(row=0, column=1, sticky="w", padx=(8, 0))

        self.lbl_calc_error = ctk.CTkLabel(
            action_row,
            text="",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["negative_red"],
            anchor="w",
        )
        self.lbl_calc_error.grid(row=0, column=2, sticky="ew", padx=(14, 0))

        # 4 格高對比指標看板
        metrics_frame = ctk.CTkFrame(card, fg_color="transparent")
        metrics_frame.grid(row=4, column=0, columnspan=4, sticky="ew", padx=16, pady=(2, 8))
        metrics_frame.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self.metric_margin = self._create_metric_box(metrics_frame, 0, "模型估算分差（主 - 客）")
        self.metric_edge = self._create_metric_box(metrics_frame, 1, "盤口偏差值（Edge）")
        self.metric_ev = self._create_metric_box(metrics_frame, 2, "模型統計勝率 / EV%")
        self.metric_kelly = self._create_metric_box(metrics_frame, 3, "1/4 凱利風險比例（參考）")

        # 綜合判定與大小分預測橫幅（支援一鍵複製 ＋ 滑鼠反白選取文字）
        self.banner_frame = ctk.CTkFrame(
            card,
            fg_color=c["bg_panel"],
            corner_radius=8,
            border_width=1,
            border_color=c["border"],
        )
        self.banner_frame.grid(row=5, column=0, columnspan=4, sticky="ew", padx=16, pady=(2, 12))
        self.banner_frame.grid_columnconfigure(0, weight=1)

        banner_head = ctk.CTkFrame(self.banner_frame, fg_color="transparent")
        banner_head.grid(row=0, column=0, sticky="ew", padx=14, pady=(10, 4))
        banner_head.grid_columnconfigure(0, weight=1)

        self.lbl_recommendation = ctk.CTkLabel(
            banner_head,
            text="選擇賽事後將自動以抓到的莊家賠率算出期望值。",
            font=ctk.CTkFont(family=FONT_FAMILY, size=15, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_recommendation.grid(row=0, column=0, sticky="ew")

        self.btn_copy_rec = ctk.CTkButton(
            banner_head,
            text="📋 複製客觀情報摘要",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            width=165,
            height=30,
            command=self._copy_recommendation_text,
        )
        self.btn_copy_rec.grid(row=0, column=1, sticky="e", padx=(10, 0))

        self.lbl_total_summary = ctk.CTkLabel(
            self.banner_frame,
            text="大小分模型預測：--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_total_summary.grid(row=1, column=0, sticky="ew", padx=14, pady=(0, 4))

        self.lbl_breakdown = ctk.CTkLabel(
            self.banner_frame,
            text="全因子模型拆解：--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_muted"],
            anchor="w",
            justify="left",
        )
        self.lbl_breakdown.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 6))

        # 可直接滑鼠反白選取 Ctrl+C 複製的建議投注摘要框
        self.txt_copy_summary = ctk.CTkTextbox(
            self.banner_frame,
            height=96,
            fg_color=c["bg_main"],
            text_color=c["text_primary"],
            border_width=1,
            border_color=c["border"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            wrap="word",
        )
        self.txt_copy_summary.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 10))
        self._set_textbox_selectable_readonly(self.txt_copy_summary, "完成統計計算後，此處將顯示可反白複製的客觀數據情報摘要（僅供賽事研究參考）。")

    def _create_metric_box(
        self,
        parent: ctk.CTkFrame,
        col: int,
        title: str,
    ) -> tuple[ctk.CTkLabel, ctk.CTkLabel]:
        c = config.COLORS
        box = ctk.CTkFrame(
            parent,
            fg_color=c["bg_panel"],
            corner_radius=8,
            border_width=1,
            border_color=c["border"],
        )
        box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 5, 0 if col == 3 else 5))

        ctk.CTkLabel(
            box,
            text=title,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            text_color=c["text_muted"],
        ).pack(anchor="w", padx=12, pady=(10, 2))

        val_lbl = ctk.CTkLabel(
            box,
            text="--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=20, weight="bold"),
            text_color=c["text_primary"],
        )
        val_lbl.pack(anchor="w", padx=12, pady=(0, 2))

        sub_lbl = ctk.CTkLabel(
            box,
            text="--",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_secondary"],
        )
        sub_lbl.pack(anchor="w", padx=12, pady=(0, 10))
        return val_lbl, sub_lbl

    # ---- 底部狀態列 ----
    def _build_status_bar(self) -> None:
        c = config.COLORS
        bar = ctk.CTkFrame(
            self,
            height=34,
            corner_radius=0,
            fg_color=c["bg_panel"],
            border_width=1,
            border_color=c["border"],
        )
        bar.grid(row=1, column=0, columnspan=2, sticky="ew")
        bar.grid_columnconfigure(1, weight=1)

        self.lbl_source_badge = ctk.CTkLabel(
            bar,
            text=" 初始化 ",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=c["button_secondary"],
            text_color=c["accent_yellow"],
            corner_radius=4,
            padx=8,
        )
        self.lbl_source_badge.grid(row=0, column=0, padx=(12, 8), pady=5)

        self.lbl_status = ctk.CTkLabel(
            bar,
            text="就緒",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_status.grid(row=0, column=1, sticky="ew", pady=5)

        self.progress_bar = ctk.CTkProgressBar(
            bar,
            width=140,
            height=10,
            mode="indeterminate",
            progress_color=c["accent_yellow"],
            fg_color=c["bg_input"],
        )
        self.progress_bar.grid(row=0, column=2, padx=(8, 8), pady=5)
        self.progress_bar.grid_remove()

        lic_text = self.license_status.summary_badge() if self.license_status else "授權管理"
        self.btn_license_badge = ctk.CTkButton(
            bar,
            text=lic_text,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["accent_yellow"],
            height=24,
            width=165,
            command=self._open_license_info,
        )
        self.btn_license_badge.grid(row=0, column=3, padx=(4, 12), pady=5)

    def _is_pro_unlocked(self) -> bool:
        return bool(self.license_status and self.license_status.valid)

    def _is_game_unlocked(self, game: dict[str, Any] | None) -> bool:
        if self._is_pro_unlocked():
            return True
        pool = self._all_games or self.games
        if not game or not pool:
            return False
        # 體驗模式保留第 1 場作為免費示範場次
        return str(game.get("game_id", "")) == str(pool[0].get("game_id", ""))

    def _require_pro_or_prompt(self, feature_name: str, *, allow_demo_game: bool = False) -> bool:
        if self._is_pro_unlocked():
            return True
        if allow_demo_game and self._is_game_unlocked(self.selected_game):
            return True
        self._open_license_info(f"「{feature_name}」為完整版專屬功能，請輸入開通碼立即解鎖！")
        return False

    def _update_license_banner(self) -> None:
        c = config.COLORS
        if self._is_pro_unlocked() and self.license_status is not None:
            badge = self.license_status.summary_badge()
            self.mode_banner.configure(fg_color="#102116", border_color=c["positive_green"])
            self.lbl_mode_status.configure(
                text=f"✓ 已開通完整版（{badge}）— 全場次進階分析與匯出功能已解鎖",
                text_color=c["positive_green"],
            )
            self.btn_mode_unlock.configure(
                text="授權狀態 / 續約",
                fg_color=c["button_secondary"],
                hover_color=c["button_secondary_hover"],
                text_color=c["text_primary"],
            )
            if hasattr(self, "btn_license_badge"):
                self.btn_license_badge.configure(text=f"✓ {badge}")
        else:
            self.mode_banner.configure(fg_color="#1D1A0F", border_color=c["accent_yellow"])
            self.lbl_mode_status.configure(
                text="目前為體驗模式（可免費瀏覽賽程列表＋第 1 場完整示範）",
                text_color=c["accent_yellow"],
            )
            self.btn_mode_unlock.configure(
                text="🔓 立即開通完整版",
                fg_color=c["accent_yellow"],
                hover_color=c["accent_yellow_hover"],
                text_color=c["text_on_yellow"],
            )
            if hasattr(self, "btn_license_badge"):
                self.btn_license_badge.configure(text="體驗模式｜立即開通")

    def _open_license_info(self, prompt_reason: str = "") -> None:
        status = self.license_status or load_saved_license_status(self.db, check_network_time=False)
        LicenseInfoDialog(
            self,
            db=self.db,
            current_status=status,
            on_updated=self._on_license_updated,
            prompt_reason=prompt_reason,
        )

    def _on_license_updated(self, new_status: LicenseStatus) -> None:
        self.license_status = new_status
        self._update_license_banner()
        self._render_games_list()
        if self.selected_game is not None:
            self.select_game(self.selected_game)
        self._set_status(f"✓ 已成功開通完整版：{new_status.reason}", source=None)

    def _periodic_license_check(self) -> None:
        if self.license_status is None:
            return
        st = load_saved_license_status(self.db, check_network_time=False)
        was_valid = self._is_pro_unlocked()
        self.license_status = st
        self._update_license_banner()
        if was_valid and not st.valid:
            self._render_games_list()
            if self.selected_game is not None:
                self.select_game(self.selected_game)
            messagebox.showwarning("授權已到期", f"{st.reason}\n\n系統已自動切換為體驗模式，隨時可輸入續約開通碼重新解鎖。")
        self.after(600_000, self._periodic_license_check)

    # ------------------------------------------------------------------
    # 多莊家 API Key 設定彈窗（支援 Bet365 / Pinnacle / FanDuel / BetMGM）
    # ------------------------------------------------------------------
    def _open_odds_settings_dialog(self) -> None:
        c = config.COLORS
        dlg = ctk.CTkToplevel(self)
        dlg.title("多莊家即時賠率設定（Bet365 / Pinnacle / DraftKings）")
        dlg.geometry("540x310")
        dlg.configure(fg_color=c["bg_main"])
        dlg.transient(self)
        dlg.grab_set()

        ctk.CTkLabel(
            dlg,
            text="多莊家即時賠率來源設定",
            font=ctk.CTkFont(family=FONT_FAMILY, size=16, weight="bold"),
            text_color=c["accent_yellow"],
        ).pack(anchor="w", padx=20, pady=(16, 6))

        ctk.CTkLabel(
            dlg,
            text=(
                "• 免設定狀態：程式已自動從 ESPN 抓取 DraftKings 即時讓分與雙邊小數賠率。\n"
                "• 進階多莊家：若要同時抓取 Bet365、Pinnacle、FanDuel、BetMGM 並自動比價，\n"
                "  請於 the-odds-api.com 申請免費 API Key（每月 500 次免費額度）填入下方。\n"
                "  （不直接硬爬反爬蟲網頁，確保執行檔 100% 穩定不被封鎖）"
            ),
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
            justify="left",
        ).pack(anchor="w", padx=20, pady=(0, 12))

        ctk.CTkLabel(
            dlg,
            text="The Odds API Key（留空代表僅使用內建 ESPN / DraftKings 即時賠率）：",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_primary"],
        ).pack(anchor="w", padx=20, pady=(0, 4))

        entry_key = ctk.CTkEntry(
            dlg,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family="Consolas", size=12),
            placeholder_text="貼上你的免費 The Odds API Key...",
        )
        entry_key.pack(fill="x", padx=20, pady=(0, 16))
        existing_key = self.db.get_setting("the_odds_api_key", "")
        if existing_key:
            entry_key.insert(0, existing_key)

        btn_row = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_row.pack(fill="x", padx=20, pady=(0, 14))

        def _save_and_refresh() -> None:
            new_key = entry_key.get().strip()
            self.db.set_setting("the_odds_api_key", new_key)
            dlg.destroy()
            status_msg = (
                "已儲存多莊家 API Key，正在重新抓取 Bet365 / Pinnacle 等即時賠率..."
                if new_key
                else "已清空 API Key，將使用內建免金鑰 ESPN / DraftKings 即時賠率"
            )
            self._set_status(status_msg, source="loading")
            self.start_fetch_games(date_yyyymmdd=self._last_fetch_date, use_demo=False)

        ctk.CTkButton(
            btn_row,
            text="儲存並立即更新賠率",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            command=_save_and_refresh,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="取消",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            command=dlg.destroy,
        ).pack(side="left", padx=(10, 0))

    def _open_user_guide(self) -> None:
        UserGuideDialog(self)

    def _open_history_dialog(self) -> None:
        if not self._require_pro_or_prompt("歷史紀錄與自動對獎"):
            return
        HistoryDialog(
            self,
            db=self.db,
            soccer_fetcher=self.soccer_fetcher,
            on_copy_text=self._copy_to_clipboard,
        )

    def _open_backtest_dialog(self) -> None:
        BacktestDialog(self, db=self.db)

    def _copy_to_clipboard(self, text: str) -> None:
        self.clipboard_clear()
        self.clipboard_append(text)
        self.update()

    def _copy_recommendation_text(self) -> None:
        text = self._last_copy_text.strip()
        if not text:
            self._set_status("尚未產生情報摘要，請先選擇賽事並完成計算。", source=None)
            return
        self._copy_to_clipboard(text)
        self.btn_copy_rec.configure(text="✓ 已複製到剪貼簿！")
        self._set_status("✓ 已將客觀數據情報摘要複製到剪貼簿，可直接貼上分享！", source=None)
        self.after(2000, lambda: self.btn_copy_rec.configure(text="📋 複製客觀情報摘要"))

    def _export_single_a4_report(self) -> None:
        """一鍵匯出目前選中場次的 A4 單頁賽前客觀數據情報表（HTML，支援列印或另存 PDF）。"""
        if not self._require_pro_or_prompt("匯出單場 A4 情報表", allow_demo_game=True):
            return
        if self.selected_game is None:
            messagebox.showinfo(config.APP_TITLE, "請先從左側清單選擇一場賽事，再匯出單場 A4 情報表。")
            return
        g = self.selected_game
        gid = str(g.get("game_id", ""))
        raw = g.get("raw") or {}
        sport = str(g.get("sport") or raw.get("sport") or "nba").lower()
        detail = self._detail_cache.get(gid)
        if detail is None and gid.startswith("DEMO_") and sport == "nba":
            detail = self.fetcher.get_demo_detail(gid)
        pred_dict = None
        if self._last_prediction is not None:
            from dataclasses import asdict
            pred_dict = asdict(self._last_prediction)

        home_trends = self.db.get_team_recent_trends(str(g.get("home_abbr", "")), sport=sport, limit=10)
        away_trends = self.db.get_team_recent_trends(str(g.get("away_abbr", "")), sport=sport, limit=10)
        snapshots = self.db.get_game_odds_snapshots(gid, limit=12)

        html = build_single_game_a4_html(
            g,
            detail=detail,
            prediction=pred_dict,
            home_trends=home_trends,
            away_trends=away_trends,
            snapshots=snapshots,
        )
        prefix = f"A4_{g.get('away_abbr', 'AWAY')}_at_{g.get('home_abbr', 'HOME')}"
        out_path = export_html_to_file(html, filename_prefix=prefix)
        self._set_status(f"✓ 已匯出單場 A4 情報表：{out_path}（已於瀏覽器開啟，可按列印另存 PDF）", source=None)
        try:
            webbrowser.open(out_path.as_uri())
        except Exception:
            messagebox.showinfo(config.APP_TITLE, f"已匯出 A4 情報表至：\n{out_path}")

    def _export_daily_a4_report(self) -> None:
        """一鍵匯出當日全部重點賽事 A4 總覽情報表（HTML，支援列印或另存 PDF）。"""
        if not self._require_pro_or_prompt("匯出當日全賽程 A4 總覽"):
            return
        if not self.games:
            messagebox.showinfo(config.APP_TITLE, "目前賽程清單為空，請先更新賽程或載入模擬資料。")
            return
        league_title = (
            "NBA 當日重點賽事客觀數據情報總覽"
            if self.active_league_key == "nba"
            else "歐洲足球當日賽事客觀數據情報總覽"
        )
        html = build_daily_slate_a4_html(self.games, title=league_title)
        out_path = export_html_to_file(html, filename_prefix=f"A4_Daily_{self.active_league_key}")
        self._set_status(f"✓ 已匯出當日 A4 總覽情報表：{out_path}（已於瀏覽器開啟，可按列印另存 PDF）", source=None)
        try:
            webbrowser.open(out_path.as_uri())
        except Exception:
            messagebox.showinfo(config.APP_TITLE, f"已匯出當日 A4 總覽情報表至：\n{out_path}")

    def _switch_league(self, league_key: str) -> None:
        if self._is_fetching:
            return
        c = config.COLORS
        self.active_league_key = league_key
        for k, btn in self._league_buttons.items():
            if k == league_key:
                btn.configure(
                    fg_color=c["accent_yellow"],
                    hover_color=c["accent_yellow_hover"],
                    text_color=c["text_on_yellow"],
                )
            else:
                btn.configure(
                    fg_color=c["bg_input"],
                    hover_color=c["button_secondary_hover"],
                    text_color=c["text_primary"],
                )
        self._apply_sport_ui_labels(is_soccer=(league_key not in ("nba", "tw_all")))
        self.start_fetch_games(date_yyyymmdd=None, use_demo=False, upcoming=False)

    def _apply_sport_ui_labels(self, *, is_soccer: bool) -> None:
        if is_soccer:
            soccer_headers = ["主/客", "球隊", "聯賽戰績", "積分", "近5場", "場均進球", "場均失球", "場均淨球", "聯賽排名"]
            for lbl, txt in zip(self.stats_header_labels, soccer_headers):
                lbl.configure(text=txt)
            self.chk_home_b2b.configure(text=f"主隊一週雙賽/歐戰 ({config.SOCCER_CONGESTION_PENALTY_HOME:+.2f} 球)")
            self.chk_away_b2b.configure(text=f"客隊一週雙賽/歐戰 ({config.SOCCER_CONGESTION_PENALTY_AWAY:+.2f} 球)")
            self.lbl_home_inj_cap.configure(text="主隊傷停扣球：")
            self.lbl_away_inj_cap.configure(text="客隊傷停扣球：")
            calc_labels = [
                "主隊亞洲讓球（主讓負 / 受讓正）",
                "盤口大小球（如 2.5）",
                "小數賠率（自動帶入參考賠率）",
                "統計評估方向",
            ]
            for lbl, txt in zip(self.calc_field_labels, calc_labels):
                lbl.configure(text=txt)
        else:
            nba_headers = ["主/客", "球隊", "總戰績", "主/客戰績", "近10場", "場均得分", "場均失分", "淨勝分", "氣勢/休兵"]
            for lbl, txt in zip(self.stats_header_labels, nba_headers):
                lbl.configure(text=txt)
            self.chk_home_b2b.configure(text=f"主隊背靠背 B2B ({config.B2B_PENALTY_HOME:+.1f} 分)")
            self.chk_away_b2b.configure(text=f"客隊背靠背 B2B ({config.B2B_PENALTY_AWAY:+.1f} 分)")
            self.lbl_home_inj_cap.configure(text="主隊傷兵扣分：")
            self.lbl_away_inj_cap.configure(text="客隊傷兵扣分：")
            calc_labels = [
                "主隊讓分盤（主讓負 / 受讓正）",
                "盤口大小分（選填）",
                "小數賠率（自動帶入參考賠率）",
                "統計評估方向",
            ]
            for lbl, txt in zip(self.calc_field_labels, calc_labels):
                lbl.configure(text=txt)

    # ------------------------------------------------------------------
    # 資料載入、背景執行緒與 60 秒自動刷新
    # ------------------------------------------------------------------
    def _load_initial_cache(self) -> None:
        cached_games, last_ts = self.db.load_latest_games(include_demo=False, sport="nba")
        if cached_games:
            localized = [localize_game_dict(g) for g in cached_games]
            self._apply_fetch_result(
                FetchResult(
                    games=localized,
                    source="sqlite_cache",
                    message=f"已載入上次本機快取（共 {len(localized)} 場，快取時間：{last_ts or '未知'}）",
                    updated_at=last_ts or "",
                )
            )
        else:
            self._set_status("本機尚無快取，準備連線 ESPN 抓取今日即時比分與賠率...", source="init")

    def _fetch_upcoming_slate(self) -> None:
        if self.active_league_key != "nba":
            self.start_fetch_games(date_yyyymmdd=None, use_demo=False, upcoming=True)
            return
        now_tw = datetime.now(TW_TZ)
        us_east_today = (now_tw - timedelta(hours=12)).strftime("%Y%m%d")
        self.start_fetch_games(date_yyyymmdd=us_east_today, use_demo=False, upcoming=True)

    def _on_toggle_tw_json_source(self) -> None:
        if self.prefer_tw_json_var.get():
            self._set_status("已切換為優先讀取台灣運彩過 2 關 JSON（若無檔案或過期將自動降級 ESPN）...", source="loading")
        else:
            self._set_status("已手動切換回 ESPN 國際盤即時抓取模式...", source="loading")
        self.start_fetch_games(date_yyyymmdd=None, use_demo=False, upcoming=False)

    def _toggle_auto_refresh(self) -> None:
        if self.auto_refresh_var.get():
            self._set_status("已開啟每 60 秒自動背景刷新即時比分。", source=None)
            self._schedule_auto_refresh()
        else:
            if self._auto_refresh_job is not None:
                try:
                    self.after_cancel(self._auto_refresh_job)
                except Exception:
                    pass
                self._auto_refresh_job = None
            self._set_status("已關閉自動刷新即時比分。", source=None)

    def _schedule_auto_refresh(self) -> None:
        if self._auto_refresh_job is not None:
            try:
                self.after_cancel(self._auto_refresh_job)
            except Exception:
                pass
        if self.auto_refresh_var.get():
            self._auto_refresh_job = self.after(
                config.AUTO_REFRESH_INTERVAL_MS,
                self._run_auto_refresh_tick,
            )

    def _run_auto_refresh_tick(self) -> None:
        self._auto_refresh_job = None
        if not self.auto_refresh_var.get():
            return
        if not self._is_fetching and not self._last_fetch_demo:
            self.start_fetch_games(
                date_yyyymmdd=self._last_fetch_date,
                use_demo=False,
                upcoming=self._last_fetch_upcoming,
            )
        self._schedule_auto_refresh()

    def start_fetch_games(
        self,
        *,
        date_yyyymmdd: str | None = None,
        use_demo: bool = False,
        upcoming: bool = False,
    ) -> None:
        if self._is_fetching:
            return

        self._is_fetching = True
        self._last_fetch_date = date_yyyymmdd
        self._last_fetch_demo = use_demo
        self._last_fetch_upcoming = upcoming
        league_key = self.active_league_key
        self._set_fetch_buttons_state("disabled")
        self.progress_bar.grid()
        self.progress_bar.start()

        if league_key != "nba":
            l_title = "足球四大聯賽" if league_key == "soccer_all" else str(config.SOCCER_LEAGUES.get(league_key, {}).get("name_zh", "足球"))
            if use_demo:
                self._set_status(f"正在載入 {l_title} 模擬測試資料...", source="loading")
            elif upcoming:
                self._set_status(f"正在背景抓取 {l_title} 近期下一輪賽程、積分榜與莊家盤口...", source="loading")
            else:
                self._set_status(f"正在背景同步 {l_title} 即時比分、積分榜進失球與莊家賠率...", source="loading")
        elif use_demo:
            self._set_status("正在載入 NBA 全繁中模擬測試資料（含即時比分與多莊家比價）...", source="loading")
        elif date_yyyymmdd:
            self._set_status(f"正在背景抓取 NBA {date_yyyymmdd} 賽程、休兵疲勞度、傷病與國際莊家賠率...", source="loading")
        else:
            self._set_status("正在背景同步 NBA 今日即時比分、各節分數、戰績數據與莊家賠率...", source="loading")

        worker = threading.Thread(
            target=self._fetch_worker,
            kwargs={
                "league_key": league_key,
                "date_yyyymmdd": date_yyyymmdd,
                "use_demo": use_demo,
                "upcoming": upcoming,
            },
            daemon=True,
        )
        worker.start()
        self.after(80, self._poll_fetch_queue)

    def _fetch_worker(
        self,
        *,
        league_key: str,
        date_yyyymmdd: str | None,
        use_demo: bool,
        upcoming: bool,
    ) -> None:
        try:
            prefer_tw = bool(self.prefer_tw_json_var.get())
            if league_key == "tw_all":
                if use_demo:
                    result = self.fetcher.fetch_games(date_yyyymmdd=None, use_demo=True, prefer_tw_json=False)
                elif prefer_tw:
                    result = self.fetcher.fetch_tw_all_games(sport="all", parlay_filter="all")
                else:
                    result = self.fetcher.fetch_games(date_yyyymmdd=date_yyyymmdd, use_demo=False, prefer_tw_json=False)
            elif league_key == "nba":
                result = self.fetcher.fetch_games(
                    date_yyyymmdd=date_yyyymmdd,
                    use_demo=use_demo,
                    prefer_tw_json=prefer_tw,
                )
            else:
                result = self.soccer_fetcher.fetch_games(
                    league=league_key,
                    upcoming=upcoming,
                    use_demo=use_demo,
                    prefer_tw_json=prefer_tw,
                )
        except Exception as exc:
            logger.exception("背景抓取發生未預期錯誤: %s", exc)
            result = FetchResult(
                games=[],
                source="empty",
                message=f"抓取過程發生異常：{exc}",
                updated_at="",
                error=str(exc),
            )
        self._fetch_queue.put(result)

    def _poll_fetch_queue(self) -> None:
        try:
            result = self._fetch_queue.get_nowait()
        except queue.Empty:
            if self._is_fetching:
                self.after(80, self._poll_fetch_queue)
            return
        self._on_fetch_complete(result)

    def _on_fetch_complete(self, result: FetchResult) -> None:
        self._is_fetching = False
        self.progress_bar.stop()
        self.progress_bar.grid_remove()
        self._set_fetch_buttons_state("normal")
        self._apply_fetch_result(result)

    def _set_fetch_buttons_state(self, state: str) -> None:
        for btn in (self.btn_refresh_today, self.btn_refresh_tomorrow, self.btn_demo_mode, *self._league_buttons.values()):
            btn.configure(state=state)

    def _on_parlay_filter_changed(self, value: str) -> None:
        mp = {"全部": "all", "僅看單場": "single", "須過2關": "parlay2"}
        self.active_parlay_filter = mp.get(value, "all")
        self._apply_client_filters()

    def _on_sport_filter_clicked(self, sport_key: str) -> None:
        self.active_sport_filter = sport_key
        self._rebuild_sport_filter_bar()
        self._apply_client_filters()

    def _rebuild_sport_filter_bar(self) -> None:
        c = config.COLORS
        for child in self.sport_filter_frame.winfo_children():
            child.destroy()
        self._sport_filter_buttons.clear()

        # 依目前載入的賽事動態統計實際運動種類
        counts: dict[str, int] = {}
        for g in self._all_games:
            raw = g.get("raw") or {}
            canon = str(raw.get("canonical_sport") or g.get("sport") or "nba").lower()
            if canon == "nba":
                canon = "basketball"
            counts[canon] = counts.get(canon, 0) + 1

        if len(counts) <= 1:
            return

        items: list[tuple[str, str]] = [("all", f"全部({len(self._all_games)})")]
        for sk, cnt in counts.items():
            items.append((sk, f"{config.translate_sport_name(sk)}({cnt})"))

        for sk, label in items[:6]:
            is_act = sk == self.active_sport_filter
            btn = ctk.CTkButton(
                self.sport_filter_frame,
                text=label,
                font=ctk.CTkFont(family=FONT_FAMILY, size=10, weight="bold"),
                height=22,
                width=48,
                corner_radius=5,
                fg_color=c["accent_yellow"] if is_act else c["bg_input"],
                hover_color=c["accent_yellow_hover"] if is_act else c["button_secondary_hover"],
                text_color=c["text_on_yellow"] if is_act else c["text_secondary"],
                command=lambda k=sk: self._on_sport_filter_clicked(k),
            )
            btn.pack(side="left", padx=(0, 3), pady=2)
            self._sport_filter_buttons[sk] = btn

    def _apply_client_filters(self) -> None:
        prev_selected_id = str(self.selected_game.get("game_id", "")) if self.selected_game else ""
        filtered: list[dict[str, Any]] = []
        for g in self._all_games:
            raw = g.get("raw") or {}
            canon = str(raw.get("canonical_sport") or g.get("sport") or "nba").lower()
            if canon == "nba":
                canon = "basketball"
            if self.active_sport_filter != "all" and canon != self.active_sport_filter:
                continue
            is_single = bool(raw.get("is_single", False))
            if self.active_parlay_filter == "single" and not is_single:
                continue
            if self.active_parlay_filter == "parlay2" and is_single:
                continue
            filtered.append(g)

        self.games = filtered
        self._render_games_list()
        if self.games:
            match = next((g for g in self.games if str(g.get("game_id", "")) == prev_selected_id), None)
            self.select_game(match or self.games[0])
        else:
            self.selected_game = None
            self._clear_matchup_view()

    def _apply_fetch_result(self, result: FetchResult) -> None:
        self._all_games = list(result.games)
        self.active_sport_filter = "all"
        self._set_status(result.message, source=result.source)
        self._rebuild_sport_filter_bar()
        self._apply_client_filters()

    # 單場進階攻防數據背景抓取
    def _fetch_detail_async(self, game: dict[str, Any]) -> None:
        game_id = str(game.get("game_id", ""))
        if not game_id or game_id.startswith("DEMO_") or game_id in self._detail_cache:
            return
        raw = game.get("raw") or {}
        sport = str(game.get("sport") or raw.get("sport") or "nba").lower()
        slug = str(game.get("league_slug") or raw.get("league_slug") or "eng.1")

        def _worker() -> None:
            if sport == "soccer":
                detail = self.soccer_fetcher.fetch_game_detail(game_id, slug)
            else:
                detail = self.fetcher.fetch_game_detail(
                    game_id,
                    home_team_id=str(raw.get("home_team_id") or ""),
                    away_team_id=str(raw.get("away_team_id") or ""),
                    home_abbr=str(game.get("home_abbr") or ""),
                    away_abbr=str(game.get("away_abbr") or ""),
                )
            self._detail_queue.put((game_id, detail))

        threading.Thread(target=_worker, daemon=True).start()

    def _poll_detail_queue(self) -> None:
        try:
            while True:
                gid, detail = self._detail_queue.get_nowait()
                if detail:
                    self._detail_cache[gid] = detail
                    if self.selected_game and str(self.selected_game.get("game_id", "")) == gid:
                        self._render_advanced_detail(self.selected_game, detail)
        except queue.Empty:
            pass
        self.after(250, self._poll_detail_queue)

    # ------------------------------------------------------------------
    # 左側繁中即時賽程清單渲染與切換
    # ------------------------------------------------------------------
    def _render_games_list(self) -> None:
        c = config.COLORS
        for child in self.games_scroll.winfo_children():
            child.destroy()
        self._game_buttons.clear()

        self.lbl_game_count.configure(text=f"賽程與即時比分（共 {len(self.games)} 場）")

        if not self.games:
            ctk.CTkLabel(
                self.games_scroll,
                text="目前無可顯示賽程。\n可點擊「明日盤口賽程」或「模擬模式 (Demo)」。",
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                text_color=c["text_muted"],
                justify="center",
            ).grid(row=0, column=0, padx=10, pady=24)
            return

        for idx, game in enumerate(self.games):
            gid = str(game.get("game_id", idx))
            raw = game.get("raw") or {}
            away_short = str(raw.get("away_short") or game.get("away_team", ""))
            home_short = str(raw.get("home_short") or game.get("home_team", ""))
            state = str(raw.get("game_state", "pre"))
            away_sc = raw.get("away_score")
            home_sc = raw.get("home_score")
            status_zh = str(game.get("status", ""))

            # 第一行：即時／最終分數或未開賽盤口（足球顯示聯賽前綴與 主 vs 客）
            is_soccer = str(game.get("sport") or raw.get("sport") or "nba").lower() == "soccer"
            lg_tag = f"[{game.get('league_name') or raw.get('league_name') or '足球'}] " if is_soccer else ""
            if state in ("in", "post") and away_sc is not None and home_sc is not None:
                live_prefix = "● " if state == "in" else ""
                if is_soccer:
                    line1 = f"{live_prefix}{lg_tag}{home_short} {home_sc}-{away_sc} {away_short}  [{status_zh}]"
                else:
                    line1 = f"{live_prefix}{away_short} {away_sc} - {home_sc} {home_short}  [{status_zh}]"
            else:
                odds_hint = game.get("odds_details") or "盤口未開"
                if is_soccer:
                    line1 = f"{home_short} vs {away_short}   [{odds_hint}]"
                else:
                    line1 = f"{away_short} @ {home_short}   [{odds_hint}]"

            # 第二行：時間 + 主客場戰績對比
            time_short = str(game.get("start_time_tw", "")).replace(" (台灣時間)", "")
            if is_soccer:
                sub_line = f"{time_short} ｜ 積分 {game.get('home_home_record') or '-'} vs {game.get('away_away_record') or '-'}"
            else:
                sub_line = f"{time_short} ｜ 客{game.get('away_away_record') or '-'} vs 主{game.get('home_home_record') or '-'}"

            card = ctk.CTkFrame(
                self.games_scroll,
                fg_color=c["bg_card"],
                corner_radius=8,
                border_width=1,
                border_color=c["live_red"] if state == "in" else c["border"],
                cursor="hand2",
            )
            card.grid(row=idx, column=0, sticky="ew", padx=4, pady=4)
            card.grid_columnconfigure(0, weight=1)

            lbl1 = ctk.CTkLabel(
                card,
                text=line1,
                font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
                text_color=c["text_primary"],
                anchor="w",
            )
            lbl1.grid(row=0, column=0, sticky="ew", padx=9, pady=(6, 1))

            lbl2 = ctk.CTkLabel(
                card,
                text=sub_line,
                font=ctk.CTkFont(family=FONT_FAMILY, size=10),
                text_color=c["text_muted"],
                anchor="w",
            )
            lbl2.grid(row=1, column=0, sticky="ew", padx=9, pady=(0, 3))

            # 第三行：高對比黃／黑／白客觀狀態徽章（B2B / 7天場數 / 休息天數 / 偏差速覽）
            pill_row = ctk.CTkFrame(card, fg_color="transparent")
            pill_row.grid(row=2, column=0, sticky="ew", padx=8, pady=(0, 6))

            pills: list[tuple[str, str, str]] = []
            if raw.get("is_tw_lottery") or raw.get("tw_lottery_code"):
                is_single = bool(raw.get("is_single", False))
                tw_code = str(raw.get("tw_lottery_code") or "").strip()
                min_legs = int(raw.get("parlay_min_legs") or (1 if is_single else 2))
                if is_single:
                    pills.append(("★ 單場", c["positive_green"], "#121212"))
                else:
                    pills.append((f"過{min_legs}關", c["accent_yellow"], "#121212"))
                if tw_code:
                    pills.append((f"編號 {tw_code}", "#121212", c["accent_yellow"]))
                lg_short = str(game.get("league_name") or raw.get("sport_zh") or "")
                if lg_short and lg_short != "NBA":
                    pills.append((lg_short, "#2E2E2E", c["text_primary"]))
            if not self._is_pro_unlocked():
                if self._is_game_unlocked(game):
                    pills.append(("🔓 免費示範場", "#FFFFFF", "#121212"))
                else:
                    pills.append(("🔒 完整版解鎖", "#2E2E2E", c["accent_yellow"]))
            if game.get("away_b2b"):
                pills.append((f"{away_short} B2B", c["accent_yellow"], "#121212"))
            if game.get("home_b2b"):
                pills.append((f"{home_short} B2B", c["accent_yellow"], "#121212"))
            a_7d = raw.get("away_games_7d")
            h_7d = raw.get("home_games_7d")
            if isinstance(a_7d, int) and a_7d >= 4:
                pills.append((f"{away_short}7天{a_7d}戰", "#FFFFFF", "#121212"))
            if isinstance(h_7d, int) and h_7d >= 4:
                pills.append((f"{home_short}7天{h_7d}戰", "#FFFFFF", "#121212"))
            a_r = raw.get("away_rest_days")
            h_r = raw.get("home_rest_days")
            if not is_soccer and a_r is not None and h_r is not None:
                pills.append((f"休 {a_r}/{h_r}天", "#121212", "#FFFFFF"))
            if game.get("ref_over_under") is not None:
                pills.append((f"總 {game['ref_over_under']:g}", "#2E2E2E", c["text_secondary"]))

            if not pills:
                pills.append(("客觀情報", "#2E2E2E", c["text_secondary"]))

            for p_text, p_bg, p_fg in pills[:4]:
                pl = ctk.CTkLabel(
                    pill_row,
                    text=f" {p_text} ",
                    font=ctk.CTkFont(family=FONT_FAMILY, size=10, weight="bold"),
                    fg_color=p_bg,
                    text_color=p_fg,
                    corner_radius=4,
                    height=18,
                )
                pl.pack(side="left", padx=(0, 4))
                pl.bind("<Button-1>", lambda _e, g=game: self.select_game(g))

            for widget in (card, lbl1, lbl2, pill_row):
                widget.bind("<Button-1>", lambda _e, g=game: self.select_game(g))

            self._game_buttons[gid] = card

    @staticmethod
    def _quick_ev_badge(game: dict[str, Any]) -> str:
        """在不卡頓前提下，對已有莊家盤口的賽事快速標示最高 EV%。"""
        if game.get("ref_spread") is None:
            return ""
        evals = evaluate_bookmakers(game)
        if evals and evals[0].ev_percent is not None:
            ev = evals[0].ev_percent
            return f"EV {ev:+.1f}%"
        return ""

    def select_game(self, game: dict[str, Any]) -> None:
        """切換右側主畫面為指定場次、顯示繁中即時比分與自動算出莊家期望值。"""
        c = config.COLORS
        self.selected_game = game
        selected_id = str(game.get("game_id", ""))
        raw = game.get("raw") or {}

        for gid, btn in self._game_buttons.items():
            if gid == selected_id:
                btn.configure(border_color=c["accent_yellow"], border_width=2, fg_color="#2A2614")
            else:
                g_match = next((x for x in self.games if str(x.get("game_id", "")) == gid), None)
                is_live = bool(g_match and (g_match.get("raw") or {}).get("game_state") == "in")
                btn.configure(
                    border_color=c["live_red"] if is_live else c["border"],
                    border_width=1,
                    fg_color=c["bg_card"],
                )

        # 1. 繁中即時記分板與各節比分
        is_soccer = str(game.get("sport") or raw.get("sport") or "nba").lower() == "soccer"
        self._apply_sport_ui_labels(is_soccer=is_soccer)

        away_zh = str(game.get("away_team", "客隊"))
        home_zh = str(game.get("home_team", "主隊"))
        away_short = str(raw.get("away_short") or away_zh)
        home_short = str(raw.get("home_short") or home_zh)
        away_seed = f"第{raw['away_seed']}名 ｜ " if raw.get("away_seed") else ""
        home_seed = f"第{raw['home_seed']}名 ｜ " if raw.get("home_seed") else ""
        lg_prefix = f"[{game.get('league_name') or raw.get('league_name') or '足球'}] " if is_soccer else ""

        self.lbl_away_title.configure(text=f"客：{away_zh}")
        if is_soccer:
            self.lbl_away_sub.configure(
                text=f"{lg_prefix}{away_seed}戰績 {game.get('away_record') or '-'} ｜ 積分 {game.get('away_away_record') or '-'} ｜ 近5場 {game.get('away_last10') or '-'}"
            )
            self.lbl_home_title.configure(text=f"主：{home_zh}")
            self.lbl_home_sub.configure(
                text=f"{lg_prefix}{home_seed}戰績 {game.get('home_record') or '-'} ｜ 積分 {game.get('home_home_record') or '-'} ｜ 近5場 {game.get('home_last10') or '-'}"
            )
        else:
            self.lbl_away_sub.configure(
                text=f"{away_seed}總戰績 {game.get('away_record') or '-'} ｜ 客場 {game.get('away_away_record') or '-'} ｜ 近10場 {game.get('away_last10') or '-'}"
            )
            self.lbl_home_title.configure(text=f"主：{home_zh}")
            self.lbl_home_sub.configure(
                text=f"{home_seed}總戰績 {game.get('home_record') or '-'} ｜ 主場 {game.get('home_home_record') or '-'} ｜ 近10場 {game.get('home_last10') or '-'}"
            )

        state = str(raw.get("game_state", "pre"))
        away_sc = raw.get("away_score")
        home_sc = raw.get("home_score")
        status_zh = str(game.get("status", "尚未開賽"))

        if state in ("in", "post") and away_sc is not None and home_sc is not None:
            self.lbl_score_big.configure(
                text=f"{away_sc}  :  {home_sc}",
                text_color=c["accent_yellow"],
            )
            self.lbl_live_status.configure(
                text=f"● LIVE {status_zh}" if state == "in" else f"最終比分 ｜ {status_zh}",
                text_color=c["negative_red"] if state == "in" else c["positive_green"],
            )
        else:
            self.lbl_score_big.configure(text="VS", text_color=c["accent_yellow"])
            self.lbl_live_status.configure(text=status_zh, text_color=c["text_secondary"])

        self.lbl_start_time.configure(text=str(game.get("start_time_tw", "--")))

        # 各節得分表（Q1~Q4 / OT）
        a_ls = raw.get("away_linescores") or []
        h_ls = raw.get("home_linescores") or []
        if a_ls and h_ls:
            max_q = max(len(a_ls), len(h_ls))
            q_headers = [f"Q{i+1}" if i < 4 else f"OT{i-3}" for i in range(max_q)]
            header_line = "        " + "  ".join(f"{q:>4}" for q in q_headers) + "   總分"
            away_line = f"客隊    " + "  ".join(f"{a_ls[i] if i < len(a_ls) else '-':>4}" for i in range(max_q)) + f"   {away_sc:>3}"
            home_line = f"主隊    " + "  ".join(f"{h_ls[i] if i < len(h_ls) else '-':>4}" for i in range(max_q)) + f"   {home_sc:>3}"
            self.lbl_linescores.configure(text=f"{header_line}\n{away_line}\n{home_line}")
            self.lbl_linescores.grid()
        else:
            self.lbl_linescores.grid_remove()

        # 2. 影響因子警示標籤
        for child in self.badges_frame.winfo_children():
            child.destroy()

        if raw.get("is_tw_lottery") or raw.get("tw_lottery_code"):
            is_single = bool(raw.get("is_single", False))
            tw_code = str(raw.get("tw_lottery_code") or "").strip()
            min_legs = int(raw.get("parlay_min_legs") or (1 if is_single else 2))
            if is_single:
                self._add_badge(f"★ 台灣運彩【單場】" + (f" 編號 {tw_code}" if tw_code else ""), c["positive_green"], "#121212")
            else:
                self._add_badge(f"台灣運彩【過{min_legs}關】" + (f" 編號 {tw_code}" if tw_code else ""), c["accent_yellow"], c["text_on_yellow"])
            lg_lbl = str(game.get("league_name") or raw.get("sport_zh") or "")
            if lg_lbl:
                self._add_badge(f"分類：{lg_lbl}", c["button_secondary"], c["text_primary"])
        if game.get("home_b2b"):
            self._add_badge(f"主隊 {home_short} B2B ({config.B2B_PENALTY_HOME:+.1f})", c["negative_red"], "#FFFFFF")
        if game.get("away_b2b"):
            self._add_badge(f"客隊 {away_short} B2B ({config.B2B_PENALTY_AWAY:+.1f})", c["negative_red"], "#FFFFFF")
        if raw.get("home_3in4"):
            self._add_badge(f"{home_short} 4天3戰 (-1.0)", c["warning_amber"], "#121212")
        if raw.get("away_3in4"):
            self._add_badge(f"{away_short} 4天3戰 (-1.0)", c["warning_amber"], "#121212")
        if game.get("home_abbr") in config.HIGH_ALTITUDE_TEAM_ABBRS:
            self._add_badge(f"丹佛高海拔主場 (+{config.DENVER_ALTITUDE_BONUS:.1f})", c["accent_yellow"], c["text_on_yellow"])
        h_rest = raw.get("home_rest_days")
        a_rest = raw.get("away_rest_days")
        if h_rest is not None and a_rest is not None:
            self._add_badge(f"休兵天數：客 {a_rest} 天 / 主 {h_rest} 天", c["button_secondary"], c["text_primary"])
        h_7d = raw.get("home_games_7d")
        a_7d = raw.get("away_games_7d")
        if h_7d is not None and a_7d is not None:
            self._add_badge(f"近7天賽程：客 {a_7d} 場 / 主 {h_7d} 場", "#121212", c["accent_yellow"])
        open_sp = raw.get("open_spread")
        cur_sp = game.get("ref_spread")
        if open_sp is not None and cur_sp is not None and open_sp != cur_sp:
            self._add_badge(f"盤口異動：{open_sp:+.1f} → {cur_sp:+.1f}", "#1D4ED8", "#FFFFFF")
        if game.get("is_demo"):
            self._add_badge("模擬測試資料", c["warning_amber"], "#121212")

        # 3. 完整影響數據表
        def _fmt_num(val: Any, signed: bool = False) -> str:
            if isinstance(val, (int, float)):
                if is_soccer:
                    return f"{val:+.2f}" if signed else f"{val:.2f}"
                return f"{val:+.1f}" if signed else f"{val:.1f}"
            return "--"

        if is_soccer:
            lg_badge = str(game.get("league_name") or raw.get("league_name") or "足球")
            self._add_badge(f"⚽ {lg_badge} 泊松模型", "#1D4ED8", "#FFFFFF")
            if raw.get("home_ml_odds") and raw.get("draw_ml_odds") and raw.get("away_ml_odds"):
                self._add_badge(
                    f"1X2 賠率：主 {raw['home_ml_odds']:.2f} / 和 {raw['draw_ml_odds']:.2f} / 客 {raw['away_ml_odds']:.2f}",
                    c["button_secondary"],
                    c["accent_yellow"],
                )
            away_vals = [
                away_short,
                game.get("away_record") or "-",
                game.get("away_away_record") or "-",
                game.get("away_last10") or "-",
                _fmt_num(raw.get("away_ppg")),
                _fmt_num(raw.get("away_opp_ppg")),
                _fmt_num(raw.get("away_point_diff"), signed=True),
                f"第 {raw['away_seed']} 名" if raw.get("away_seed") else "-",
            ]
            home_vals = [
                home_short,
                game.get("home_record") or "-",
                game.get("home_home_record") or "-",
                game.get("home_last10") or "-",
                _fmt_num(raw.get("home_ppg")),
                _fmt_num(raw.get("home_opp_ppg")),
                _fmt_num(raw.get("home_point_diff"), signed=True),
                f"第 {raw['home_seed']} 名" if raw.get("home_seed") else "-",
            ]
        else:
            away_vals = [
                away_short,
                game.get("away_record") or "-",
                game.get("away_away_record") or "-",
                game.get("away_last10") or "-",
                _fmt_num(raw.get("away_ppg")),
                _fmt_num(raw.get("away_opp_ppg")),
                _fmt_num(raw.get("away_point_diff"), signed=True),
                f"{_format_streak_zh(raw.get('away_streak'))} / 休{a_rest if a_rest is not None else '?'}天",
            ]
            home_vals = [
                home_short,
                game.get("home_record") or "-",
                game.get("home_home_record") or "-",
                game.get("home_last10") or "-",
                _fmt_num(raw.get("home_ppg")),
                _fmt_num(raw.get("home_opp_ppg")),
                _fmt_num(raw.get("home_point_diff"), signed=True),
                f"{_format_streak_zh(raw.get('home_streak'))} / 休{h_rest if h_rest is not None else '?'}天",
            ]
        for lbl, val in zip(self.away_stat_labels, away_vals):
            lbl.configure(text=val)
        for lbl, val in zip(self.home_stat_labels, home_vals):
            lbl.configure(text=val)

        # 4. 依授權狀態決定是否解鎖詳細進階情報與精算機（體驗模式開放第 1 場免費示範）
        is_unlocked = self._is_game_unlocked(game)
        if not is_unlocked:
            self.intel_card.grid_remove()
            self.bookmakers_card.grid_remove()
            self.ev_card.grid_remove()
            self.locked_detail_card.grid()
            self.lbl_advanced_stats.configure(
                text="🔒 進階四要素（eFG%/TOV%/ORB%/FTr）、勝率與 EV% 計算為完整版專屬（點擊下方按鈕輸入開通碼解鎖）。"
            )
            injuries = game.get("injuries") or []
            self.lbl_inj_header.configure(
                text=f"傷病情報摘要（共 {len(injuries)} 筆 ｜ 傷兵影響權重需開通完整版檢視）"
            )
            self._set_textbox_readonly(
                self.txt_injuries,
                "🔒 此場詳細傷兵名單與影響權重為完整版專屬功能，請點擊下方「輸入開通碼立即解鎖完整版」。",
            )
            return

        self.locked_detail_card.grid_remove()
        self.intel_card.grid()
        self.bookmakers_card.grid()
        self.ev_card.grid()

        # 進階攻防數據與數據情報對比面板（若已快取直接顯示，否則背景抓取）
        self._render_trends_and_snapshots(game)
        self._render_tw_news_summary(game)
        if selected_id in self._detail_cache:
            self._render_advanced_detail(game, self._detail_cache[selected_id])
        elif selected_id.startswith("TW_"):
            self._render_intel_comparison(game, {})
            self.lbl_advanced_stats.configure(
                text="資料來源：本機台灣運彩過關情報 JSON（已直接套用台灣運彩真實賠率與對戰影響因子）。"
            )
        elif selected_id.startswith("DEMO_"):
            if is_soccer:
                self.lbl_advanced_stats.configure(
                    text="進階足球數據（模擬）：控球率 56% vs 44% ｜ 射門 15 vs 10 ｜ 射正 6 vs 4 ｜ 角球 7 vs 4 ｜ 犯規 9 vs 11"
                )
                self._render_intel_comparison(game, {})
            else:
                demo_detail = self.fetcher.get_demo_detail(selected_id)
                self._render_advanced_detail(game, demo_detail)
        else:
            self._render_intel_comparison(game, {})
            self.lbl_advanced_stats.configure(
                text=(
                    "正在背景載入足球進階數據（控球率 / 射門 / 射正 / 角球 / 黃紅牌）..."
                    if is_soccer
                    else "正在背景載入兩隊賽季四要素（eFG%/TOV%/ORB%/FTr）、近 5/10 場得失分與 BPI..."
                )
            )
            self._fetch_detail_async(game)

        # 5. 繁中傷病名單與參考扣分
        injuries = game.get("injuries") or []
        h_sug, a_sug = estimate_injury_suggestion(injuries)
        self.lbl_inj_header.configure(
            text=f"傷病情報摘要（共 {len(injuries)} 筆 ｜ 參考扣分建議：主 -{h_sug:.1f} / 客 -{a_sug:.1f} 分）"
        )
        if injuries:
            lines = []
            for item in injuries[:16]:
                team_zh = item.get("team") or config.translate_team_name(abbr=str(item.get("abbr", "")), short=True)[0]
                player = item.get("player", "")
                pos = f"({item['position']})" if item.get("position") else ""
                status = config.translate_injury_status(str(item.get("status", "")))
                lines.append(f"• [{team_zh}] {player}{pos} - {status}")
            if len(injuries) > 16:
                lines.append(f"... 共 {len(injuries)} 筆傷病紀錄")
            self._set_textbox_readonly(self.txt_injuries, "\n".join(lines))
        else:
            self._set_textbox_readonly(self.txt_injuries, "目前雙方無回報傷病名單。")

        # 6. 同步微調控制項
        self.home_b2b_var.set(bool(game.get("home_b2b")))
        self.away_b2b_var.set(bool(game.get("away_b2b")))
        self._set_entry_value(self.entry_home_injury, "0.0")
        self._set_entry_value(self.entry_away_injury, "0.0")
        self.lbl_calc_error.configure(text="")

        # 7. 渲染多莊家比價表並自動套用最佳莊家賠率算出 EV%
        self._refresh_bookmakers_and_auto_calc(apply_best_book=True)

    def _render_advanced_detail(self, game: dict[str, Any], detail: dict[str, Any]) -> None:
        raw = game.get("raw") or {}
        home_abbr = str(game.get("home_abbr", ""))
        away_abbr = str(game.get("away_abbr", ""))
        home_short = str(raw.get("home_short") or home_abbr)
        away_short = str(raw.get("away_short") or away_abbr)

        ts = detail.get("team_stats") or {}
        h_st = ts.get(home_abbr) or {}
        a_st = ts.get(away_abbr) or {}

        parts: list[str] = []
        if detail.get("sport") == "soccer":
            if h_st or a_st:
                parts.append(f"控球率：{home_short} {h_st.get('possessionPct', '-')}% vs {away_short} {a_st.get('possessionPct', '-')}%")
                parts.append(f"射門：{h_st.get('totalShots', '-')} vs {a_st.get('totalShots', '-')}")
                parts.append(f"射正：{h_st.get('shotsOnTarget', '-')} vs {a_st.get('shotsOnTarget', '-')}")
                parts.append(f"角球：{h_st.get('wonCorners', '-')} vs {a_st.get('wonCorners', '-')}")
                parts.append(f"犯規：{h_st.get('foulsCommitted', '-')} vs {a_st.get('foulsCommitted', '-')}")
                parts.append(f"黃牌：{h_st.get('yellowCards', '-')} vs {a_st.get('yellowCards', '-')}")
        elif h_st or a_st:
            parts.append(
                f"投籃%：{away_short} {a_st.get('fieldGoalPct', '-')}% vs {home_short} {h_st.get('fieldGoalPct', '-')}%"
            )
            parts.append(
                f"三分%：{a_st.get('threePointFieldGoalPct', '-')}% vs {h_st.get('threePointFieldGoalPct', '-')}%"
            )
            parts.append(f"籃板：{a_st.get('avgRebounds', '-')} vs {h_st.get('avgRebounds', '-')}")
            parts.append(f"助攻：{a_st.get('avgAssists', '-')} vs {h_st.get('avgAssists', '-')}")
            parts.append(f"失誤：{a_st.get('avgTotalTurnovers', '-')} vs {h_st.get('avgTotalTurnovers', '-')}")

        bpi = detail.get("bpi_home_win_prob")
        if bpi is not None:
            parts.append(f"ESPN BPI 主隊勝率：{bpi:.1f}%")
        series = detail.get("season_series")
        if series:
            parts.append(f"本季交手：{series}")
        officials = detail.get("officials") or []
        if officials:
            parts.append(f"執法裁判：{', '.join(officials[:3])}")

        if parts:
            self.lbl_advanced_stats.configure(text="進階攻防：" + " ｜ ".join(parts))
        else:
            self.lbl_advanced_stats.configure(text="進階攻防數據：已整合於下方「數據情報對比面板」（部分未開賽單場統計待開打後更新）。")

        self._render_intel_comparison(game, detail)

        # 將 18 因素進階情報回填至 game['raw'] 並觸發重算（不強制覆寫使用者手動輸入）
        updated_18f = False
        if officials and not raw.get("officials"):
            raw["officials"] = list(officials)
            updated_18f = True
        if series and not raw.get("season_series"):
            raw["season_series"] = str(series)
            updated_18f = True
        if isinstance(detail.get("intel"), dict) and not raw.get("intel"):
            raw["intel"] = detail["intel"]
            updated_18f = True

        # 若該場原先沒有莊家賠率，但 summary.pickcenter 有補充，則自動補入並重算
        summary_books = detail.get("summary_bookmakers") or []
        if summary_books and not (raw.get("bookmakers") or []):
            raw["bookmakers"] = summary_books
            first = summary_books[0]
            if game.get("ref_spread") is None and first.get("home_spread") is not None:
                game["ref_spread"] = first["home_spread"]
            if game.get("ref_over_under") is None and first.get("over_under") is not None:
                game["ref_over_under"] = first["over_under"]
            self._refresh_bookmakers_and_auto_calc(apply_best_book=True)
        elif updated_18f and not is_soccer:
            self._refresh_bookmakers_and_auto_calc(apply_best_book=False)

    def _render_intel_comparison(self, game: dict[str, Any], detail: dict[str, Any]) -> None:
        """更新「數據情報對比面板（球隊 vs 球隊）」之整季、近 5/10 場與四要素指標。"""
        raw = game.get("raw") or {}
        away_s = str(raw.get("away_short") or game.get("away_team") or "客隊")
        home_s = str(raw.get("home_short") or game.get("home_team") or "主隊")
        self.lbl_intel_col_away.configure(text=f"客隊：{away_s}")
        self.lbl_intel_col_home.configure(text=f"主隊：{home_s}")

        intel = detail.get("intel") or {}
        a_in = intel.get("away") or {}
        h_in = intel.get("home") or {}

        def _f(v: Any, suffix: str = "", signed: bool = False, fb: str = "待串接") -> str:
            if isinstance(v, (int, float)):
                return (f"{v:+.1f}" if signed else f"{v:.1f}") + suffix
            return fb

        a_drtg = round((raw["away_opp_ppg"] / a_in["pace_est"]) * 100.0, 1) if (raw.get("away_opp_ppg") and a_in.get("pace_est")) else None
        h_drtg = round((raw["home_opp_ppg"] / h_in["pace_est"]) * 100.0, 1) if (raw.get("home_opp_ppg") and h_in.get("pace_est")) else None

        rows_data = {
            "season_ppg": (
                f"{_f(raw.get('away_ppg'))} / {_f(raw.get('away_opp_ppg'))}",
                f"{_f(raw.get('home_ppg'))} / {_f(raw.get('home_opp_ppg'))}",
            ),
            "l5_ppg": (
                f"{_f(a_in.get('l5_ppg'))} / {_f(a_in.get('l5_opp_ppg'))}（總 {_f(a_in.get('l5_total'))}）",
                f"{_f(h_in.get('l5_ppg'))} / {_f(h_in.get('l5_opp_ppg'))}（總 {_f(h_in.get('l5_total'))}）",
            ),
            "l10_ppg": (
                f"{_f(a_in.get('l10_ppg'))} / {_f(a_in.get('l10_opp_ppg'))}（總 {_f(a_in.get('l10_total'))}）",
                f"{_f(h_in.get('l10_ppg'))} / {_f(h_in.get('l10_opp_ppg'))}（總 {_f(h_in.get('l10_total'))}）",
            ),
            "pace_rtg": (
                f"Pace {_f(a_in.get('pace_est'))} ｜ {_f(a_in.get('ortg_est'))} / {_f(a_drtg)}",
                f"Pace {_f(h_in.get('pace_est'))} ｜ {_f(h_in.get('ortg_est'))} / {_f(h_drtg)}",
            ),
            "four_efg_tov": (
                f"{_f(a_in.get('efg_pct'), '%')} / {_f(a_in.get('tov_pct'), '%')}",
                f"{_f(h_in.get('efg_pct'), '%')} / {_f(h_in.get('tov_pct'), '%')}",
            ),
            "four_orb_ftr": (
                f"{_f(a_in.get('orb_pct'), '%')} / {_f(a_in.get('ftr'), '%')}",
                f"{_f(h_in.get('orb_pct'), '%')} / {_f(h_in.get('ftr'), '%')}",
            ),
            "shoot_splits": (
                f"{_f(a_in.get('fg_pct'), '%')} / {_f(a_in.get('three_pct'), '%')} / {_f(a_in.get('ft_pct'), '%')}",
                f"{_f(h_in.get('fg_pct'), '%')} / {_f(h_in.get('three_pct'), '%')} / {_f(h_in.get('ft_pct'), '%')}",
            ),
        }
        for key, (a_txt, h_txt) in rows_data.items():
            if key in self._intel_rows:
                a_lbl, h_lbl = self._intel_rows[key]
                a_lbl.configure(text=a_txt)
                h_lbl.configure(text=h_txt)

    def _render_tw_news_summary(self, game: dict[str, Any]) -> None:
        """於已解鎖場次顯示台灣運彩過關提醒、外部情報摘要（news_summary）與補充指標（key_metrics）。"""
        raw = game.get("raw") or {}
        is_tw = bool(raw.get("is_tw_lottery") or raw.get("tw_lottery_code"))
        news = str(raw.get("news_summary") or "").strip()
        km = raw.get("key_metrics") if isinstance(raw.get("key_metrics"), dict) else {}
        if not is_tw and not news and not km:
            self.news_summary_box.grid_remove()
            return

        lines: list[str] = []
        if is_tw:
            code = str(raw.get("tw_lottery_code") or "").strip()
            is_single = bool(raw.get("is_single", False))
            legs = int(raw.get("parlay_min_legs") or (1 if is_single else 2))
            code_part = f"（運彩編號 {code}）" if code else ""
            if is_single:
                lines.append(f"★ 本場為台灣運彩【單場】標的{code_part}，可獨立評估分析。")
            else:
                lines.append(f"★ 本場為台灣運彩【過 {legs} 關】標的{code_part}，需搭配另一場高可信度標的組成 {legs} 串 1。")
        if news:
            lines.append(f"【外部情報摘要】{news}")
        if km:
            km_txt = " ｜ ".join(f"{k}：{v}" for k, v in km.items() if v not in (None, ""))
            if km_txt:
                lines.append(f"【補充情報指標】{km_txt}")

        self.lbl_news_summary.configure(text="\n".join(lines))
        self.news_summary_box.grid()

    def _render_trends_and_snapshots(self, game: dict[str, Any]) -> None:
        """顯示兩隊於本機 SQLite 累積的近期得失分分布、歷史過盤／大小分趨勢與盤口快照。"""
        raw = game.get("raw") or {}
        sport = str(game.get("sport") or raw.get("sport") or "nba").lower()
        away_s = str(raw.get("away_short") or game.get("away_abbr") or "客隊")
        home_s = str(raw.get("home_short") or game.get("home_abbr") or "主隊")
        gid = str(game.get("game_id", ""))

        a_tr = self.db.get_team_recent_trends(str(game.get("away_abbr", "")), sport=sport, limit=10)
        h_tr = self.db.get_team_recent_trends(str(game.get("home_abbr", "")), sport=sport, limit=10)
        snaps = self.db.get_game_odds_snapshots(gid, limit=6)

        def _fmt_tr(tr: dict[str, Any], name: str) -> str:
            if not tr.get("sample_size"):
                return f"• {name}：本機尚無完賽歷史快照（每日更新賽程後將自動累計得失分與大小分趨勢）"
            n = tr["sample_size"]
            ats = f"{tr['ats_wins']}過-{tr['ats_losses']}未" + (f"-{tr['ats_pushes']}走" if tr["ats_pushes"] else "")
            ou = f"{tr['ou_overs']}大-{tr['ou_unders']}小" + (f"-{tr['ou_pushes']}走" if tr["ou_pushes"] else "")
            return (
                f"• {name}（近 {n} 場）：場均得 {tr['avg_pts_for']} / 失 {tr['avg_pts_against']} / 總分 {tr['avg_total']}"
                f" ｜ 歷史讓分過盤 {ats} ｜ 大小分 {ou}"
            )

        lines = [_fmt_tr(a_tr, f"客隊 {away_s}"), _fmt_tr(h_tr, f"主隊 {home_s}")]
        if snaps:
            snap_str = " → ".join(
                f"{str(s.get('captured_at', ''))[5:16]} (讓{s['home_spread']:+.1f}/總{s['over_under']:.1f})"
                if (s.get("home_spread") is not None and s.get("over_under") is not None)
                else f"{str(s.get('captured_at', ''))[5:16]} (讓{s.get('home_spread')})"
                for s in snaps[-4:]
            )
            lines.append(f"• 本場盤口快照軌跡（共 {len(snaps)} 筆）：{snap_str}")
        else:
            lines.append("• 本場盤口快照：將於每次即時更新時自動記錄至本機 SQLite。")

        self.lbl_trends_summary.configure(text="\n".join(lines))

    # ------------------------------------------------------------------
    # 多莊家即時盤口比價與自動 EV 試算
    # ------------------------------------------------------------------
    def _on_variable_changed(self) -> None:
        if self.selected_game is None:
            return
        self._refresh_bookmakers_and_auto_calc(apply_best_book=False)

    def _apply_suggested_injuries(self) -> None:
        if self.selected_game is None:
            return
        h_sug, a_sug = estimate_injury_suggestion(self.selected_game.get("injuries") or [])
        self._set_entry_value(self.entry_home_injury, f"{h_sug:.1f}")
        self._set_entry_value(self.entry_away_injury, f"{a_sug:.1f}")
        self._refresh_bookmakers_and_auto_calc(apply_best_book=False)

    def _refresh_bookmakers_and_auto_calc(self, *, apply_best_book: bool) -> None:
        c = config.COLORS
        for child in self.bookmakers_frame.winfo_children():
            child.destroy()

        if self.selected_game is None:
            return

        has_key = bool(self.db.get_setting("the_odds_api_key", "").strip())
        self.lbl_odds_hint.configure(
            text="已啟用多莊家 API (Bet365 等)" if has_key else "目前為 ESPN/DraftKings 免費盤口（可點左側啟用 Bet365 等）"
        )

        try:
            home_inj = self._parse_float_field(self.entry_home_injury.get(), "主隊傷兵扣分", default=0.0) or 0.0
            away_inj = self._parse_float_field(self.entry_away_injury.get(), "客隊傷兵扣分", default=0.0) or 0.0
        except ValueError:
            home_inj, away_inj = 0.0, 0.0

        side_map = {
            "自動檢視偏差方": "auto",
            "檢視主隊盤口": "home",
            "檢視客隊盤口": "away",
            "自動找價值方": "auto",
            "押主隊盤口": "home",
            "押客隊盤口": "away",
        }
        bet_side = side_map.get(self.bet_side_var.get(), "auto")

        evals = evaluate_bookmakers(
            self.selected_game,
            home_b2b=self.home_b2b_var.get(),
            away_b2b=self.away_b2b_var.get(),
            home_injury_penalty=home_inj,
            away_injury_penalty=away_inj,
            bet_side=bet_side,
        )

        if not evals:
            ctk.CTkLabel(
                self.bookmakers_frame,
                text="目前此場無國際莊家開出讓分盤口（已結束比賽或尚未開盤），可於下方手動輸入讓分與賠率試算。",
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                text_color=c["text_muted"],
            ).grid(row=0, column=0, padx=12, pady=10, sticky="w")

            if apply_best_book:
                self._active_bookmaker_name = "手動輸入"
                self._active_bookmaker_raw = None
                ref_sp = self.selected_game.get("ref_spread")
                ref_ou = self.selected_game.get("ref_over_under")
                self._set_entry_value(self.entry_spread, f"{ref_sp:+.1f}" if ref_sp is not None else "")
                self._set_entry_value(self.entry_total, f"{ref_ou:.1f}" if ref_ou is not None else "")
                self._set_entry_value(self.entry_odds, f"{config.DEFAULT_DECIMAL_ODDS:.2f}")
                if ref_sp is not None:
                    self.calculate_and_display(save_log=False, use_manual_odds=True)
                else:
                    self._reset_result_cards("此場尚無開盤資訊，請手動填入「主隊讓分盤」與「賠率」後按即時計算。")
            return

        # 繪製莊家比價表
        hdr = ctk.CTkFrame(self.bookmakers_frame, fg_color="transparent")
        hdr.grid(row=0, column=0, sticky="ew", padx=10, pady=(6, 2))
        col_weights = [2, 1, 2, 2, 1, 1, 1]
        for idx, w in enumerate(col_weights):
            hdr.grid_columnconfigure(idx, weight=w)
        for idx, text in enumerate(["盤口來源", "主隊讓分", "主/客讓分賠率", "模型偏差方向", "盤口偏差", "統計 EV%", "操作"]):
            ctk.CTkLabel(
                hdr,
                text=text,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
                text_color=c["accent_yellow"],
            ).grid(row=0, column=idx, padx=4)

        for row_idx, ev_item in enumerate(evals[:6], start=1):
            row = ctk.CTkFrame(
                self.bookmakers_frame,
                fg_color="#1E2920" if (row_idx == 1 and (ev_item.ev_percent or -1) > 0) else "#1E1E1E",
                corner_radius=6,
            )
            row.grid(row=row_idx, column=0, sticky="ew", padx=8, pady=2)
            for idx, w in enumerate(col_weights):
                row.grid_columnconfigure(idx, weight=w)

            sp_txt = f"{ev_item.home_spread:+.1f}" if ev_item.home_spread is not None else "--"
            odds_pair = (
                f"{ev_item.home_spread_odds:.2f} / {ev_item.away_spread_odds:.2f}"
                if (ev_item.home_spread_odds and ev_item.away_spread_odds)
                else (f"{ev_item.best_odds:.2f}" if ev_item.best_odds else "--")
            )
            edge_txt = f"{ev_item.edge:+.2f}" if ev_item.edge is not None else "--"
            ev_txt = f"{ev_item.ev_percent:+.2f}%" if ev_item.ev_percent is not None else "--"
            ev_color = c["positive_green"] if (ev_item.ev_percent or -1) > 0 else c["negative_red"]

            ctk.CTkLabel(row, text=ev_item.bookmaker, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=c["text_primary"]).grid(row=0, column=0, padx=4, pady=5)
            ctk.CTkLabel(row, text=sp_txt, font=ctk.CTkFont(family=FONT_FAMILY, size=11), text_color=c["text_primary"]).grid(row=0, column=1, padx=4)
            ctk.CTkLabel(row, text=odds_pair, font=ctk.CTkFont(family=FONT_FAMILY, size=11), text_color=c["text_secondary"]).grid(row=0, column=2, padx=4)
            ctk.CTkLabel(row, text=ev_item.best_side_label, font=ctk.CTkFont(family=FONT_FAMILY, size=11), text_color=c["accent_yellow"]).grid(row=0, column=3, padx=4)
            ctk.CTkLabel(row, text=edge_txt, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=c["text_primary"]).grid(row=0, column=4, padx=4)
            ctk.CTkLabel(row, text=ev_txt, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=ev_color).grid(row=0, column=5, padx=4)
            ctk.CTkButton(
                row,
                text="套用",
                width=52,
                height=24,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
                fg_color=c["accent_yellow"],
                hover_color=c["accent_yellow_hover"],
                text_color=c["text_on_yellow"],
                command=lambda item=ev_item: self._apply_bookmaker_item(item),
            ).grid(row=0, column=6, padx=4, pady=3)

        if apply_best_book:
            self._apply_bookmaker_item(evals[0])
        elif self.entry_spread.get().strip():
            # 保留使用者當前讓分，重算最新 EV
            self.calculate_and_display(save_log=False, use_manual_odds=False)

    def _apply_bookmaker_item(self, item: BookmakerEvaluation) -> None:
        self._active_bookmaker_name = item.bookmaker
        self._active_bookmaker_raw = item.raw_book
        if item.home_spread is not None:
            self._set_entry_value(self.entry_spread, f"{item.home_spread:+.1f}")
        if item.over_under is not None:
            self._set_entry_value(self.entry_total, f"{item.over_under:.1f}")
        if item.best_odds is not None:
            self._set_entry_value(self.entry_odds, f"{item.best_odds:.2f}")
        self.calculate_and_display(save_log=False, use_manual_odds=False)

    def _add_badge(self, text: str, bg: str, fg: str) -> None:
        ctk.CTkLabel(
            self.badges_frame,
            text=f"  {text}  ",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=bg,
            text_color=fg,
            corner_radius=6,
            height=24,
        ).pack(side="left", padx=(0, 6), pady=2)

    # ------------------------------------------------------------------
    # EV 與凱利即時計算
    # ------------------------------------------------------------------
    def calculate_and_display(
        self,
        *,
        save_log: bool = True,
        use_manual_odds: bool = True,
    ) -> PredictionResult | None:
        if self.selected_game is None:
            self.lbl_calc_error.configure(text="請先從左側清單選擇一場比賽。")
            return None

        try:
            home_inj = self._parse_float_field(self.entry_home_injury.get(), "主隊傷兵扣分", default=0.0)
            away_inj = self._parse_float_field(self.entry_away_injury.get(), "客隊傷兵扣分", default=0.0)
            spread = self._parse_float_field(self.entry_spread.get(), "主隊讓分盤", required=True)
            total = self._parse_float_field(self.entry_total.get(), "盤口大小分", default=None)
            odds_val = self._parse_float_field(self.entry_odds.get(), "小數賠率", required=True)
            assert spread is not None and odds_val is not None
            if odds_val <= 1.0:
                raise ValueError("小數賠率必須大於 1.00（例如 1.90）")

            side_map = {
                "自動檢視偏差方": "auto",
                "檢視主隊盤口": "home",
                "檢視客隊盤口": "away",
                "自動找價值方": "auto",
                "押主隊盤口": "home",
                "押客隊盤口": "away",
            }
            bet_side = side_map.get(self.bet_side_var.get(), "auto")

            bm = self._active_bookmaker_raw or {}
            result = evaluate_from_game_dict(
                self.selected_game,
                home_b2b=self.home_b2b_var.get(),
                away_b2b=self.away_b2b_var.get(),
                home_injury_penalty=home_inj or 0.0,
                away_injury_penalty=away_inj or 0.0,
                market_spread=spread,
                market_total=total,
                decimal_odds=odds_val if use_manual_odds else None,
                home_spread_odds=bm.get("home_spread_odds"),
                away_spread_odds=bm.get("away_spread_odds"),
                over_odds=bm.get("over_odds"),
                under_odds=bm.get("under_odds"),
                bet_side=bet_side,
                odds_source=("手動輸入" if use_manual_odds else (self._active_bookmaker_name or "莊家即時賠率")),
            )

            # 若自動依方向切換了莊家雙邊賠率，同步更新輸入框讓使用者一眼看見實際採用賠率
            if not use_manual_odds:
                self._set_entry_value(self.entry_odds, f"{result.decimal_odds:.2f}")
        except ValueError as exc:
            self.lbl_calc_error.configure(text=f"輸入錯誤：{exc}")
            return None
        except Exception as exc:
            logger.exception("計算過程發生例外: %s", exc)
            self.lbl_calc_error.configure(text=f"計算失敗：{exc}")
            return None

        self.lbl_calc_error.configure(text="")
        self._render_prediction_result(result)

        if save_log:
            g = self.selected_game
            raw = g.get("raw") or {}
            is_soccer = result.sport == "soccer"
            h_short = str(raw.get("home_short") or g.get("home_team"))
            a_short = str(raw.get("away_short") or g.get("away_team"))
            matchup_zh = f"{h_short} vs {a_short}" if is_soccer else f"{a_short} @ {h_short}"
            is_final = str(raw.get("game_state", "")) == "post"
            copy_text = format_betting_copy_text(g, result)
            self.db.save_analysis_log(
                {
                    "game_id": g.get("game_id", ""),
                    "sport": result.sport,
                    "league_slug": g.get("league_slug") or raw.get("league_slug") or ("eng.1" if is_soccer else "nba"),
                    "league_name": result.league_name,
                    "game_date": g.get("game_date", ""),
                    "home_team": g.get("home_team", ""),
                    "away_team": g.get("away_team", ""),
                    "matchup": matchup_zh,
                    "home_b2b": self.home_b2b_var.get(),
                    "away_b2b": self.away_b2b_var.get(),
                    "home_injury_penalty": abs(home_inj or 0.0),
                    "away_injury_penalty": abs(away_inj or 0.0),
                    "market_spread": result.market_spread,
                    "market_total": result.market_total,
                    "decimal_odds": result.decimal_odds,
                    "predicted_margin": result.predicted_margin,
                    "edge": result.edge,
                    "win_probability": result.win_probability,
                    "ev_percent": result.ev_percent,
                    "kelly_fraction_pct": result.kelly_fraction_pct,
                    "evaluated_side": result.evaluated_side,
                    "evaluated_side_label": result.evaluated_side_label,
                    "odds_source": result.odds_source,
                    "predicted_total": result.predicted_total,
                    "total_side_label": result.total_side_label,
                    "total_ev_percent": result.total_ev_percent,
                    "recommendation": result.recommendation,
                    "actual_home_score": raw.get("home_score") if is_final else None,
                    "actual_away_score": raw.get("away_score") if is_final else None,
                    "actual_status": g.get("status", "") if is_final else "未完賽",
                    "is_final": is_final,
                    "copy_summary": copy_text,
                }
            )
            self._set_status(
                f"已完成試算並寫入歷史紀錄：{matchup_zh}（{result.evaluated_side_label}，EV {result.ev_percent:+.2f}%）— 可點左側「歷史紀錄與對獎」追蹤賽果！",
                source=None,
            )

        return result

    def _render_prediction_result(self, res: PredictionResult) -> None:
        c = config.COLORS
        g = self.selected_game or {}
        raw = g.get("raw") or {}
        home_short = str(raw.get("home_short") or g.get("home_team", "主隊"))
        is_soccer = res.sport == "soccer"
        unit = "球" if is_soccer else "分"
        edge_thresh_txt = "0.25 球" if is_soccer else "2.0 分"

        # 1. 預測分差 / 預期進球
        margin_val, margin_sub = self.metric_margin
        if is_soccer and res.expected_home_goals is not None and res.expected_away_goals is not None:
            margin_val.configure(
                text=f"主 {res.expected_home_goals:.2f} : 客 {res.expected_away_goals:.2f}",
                text_color=c["accent_yellow"],
            )
            margin_sub.configure(
                text=(
                    f"1X2 主{res.home_ml_win_probability*100:.0f}% / "
                    f"和{(res.draw_probability or 0)*100:.0f}% / "
                    f"客{(res.away_ml_win_probability or 0)*100:.0f}%"
                )
            )
        else:
            margin_val.configure(text=f"{home_short} {res.predicted_margin:+.2f}", text_color=c["accent_yellow"])
            margin_sub.configure(text=f"公平盤 {home_short} {res.predicted_spread:+.1f} ｜ 獨贏勝率 {res.home_ml_win_probability * 100:.1f}%")

        # 2. Edge
        edge_val, edge_sub = self.metric_edge
        if res.is_notable_edge:
            edge_color = c["positive_green"] if res.ev_percent > 0 else c["accent_yellow"]
            edge_tag = f"★ 值得關注 (> {edge_thresh_txt})"
        elif res.edge > 0:
            edge_color = c["text_primary"]
            edge_tag = f"優勢未達 {edge_thresh_txt}門檻"
        else:
            edge_color = c["negative_red"]
            edge_tag = "劣於盤口（無價值）"
        edge_val.configure(text=f"{res.edge:+.2f} {unit}", text_color=edge_color)
        edge_sub.configure(text=f"{res.evaluated_side_label} ｜ {edge_tag}")

        # 3. EV%
        ev_val, ev_sub = self.metric_ev
        ev_color = c["positive_green"] if res.ev_percent > 0 else c["negative_red"]
        ev_val.configure(text=f"{res.ev_percent:+.2f}%", text_color=ev_color)
        push_txt = f"/走{res.push_probability*100:.0f}%" if res.push_probability > 0.005 else ""
        ev_sub.configure(text=f"勝率 {res.win_probability * 100:.1f}%{push_txt} ｜ 賠率 {res.decimal_odds:.2f} ({res.odds_source})")

        # 4. 1/4 凱利風險比例（客觀統計參考）
        kelly_val, kelly_sub = self.metric_kelly
        if res.kelly_fraction_pct > 0:
            kelly_val.configure(text=f"{res.kelly_fraction_pct:.2f}%", text_color=c["accent_yellow"])
            kelly_sub.configure(text="1/4 凱利風險模型比例（僅供研究）")
        else:
            kelly_val.configure(text="0.00%", text_color=c["negative_red"])
            kelly_sub.configure(text="EV ≤ 0，模型無正向統計偏差")

        # 綜合統計指標橫幅
        if res.signal_level == "positive":
            banner_border, rec_color = c["positive_green"], c["positive_green"]
        elif res.signal_level == "warning":
            banner_border, rec_color = c["accent_yellow"], c["accent_yellow"]
        else:
            banner_border, rec_color = c["negative_red"], c["negative_red"]

        self.banner_frame.configure(border_color=banner_border)
        kind_lbl = "亞洲讓球統計指標" if is_soccer else "讓分盤客觀統計指標"
        self.lbl_recommendation.configure(
            text=f"{kind_lbl}：{res.recommendation}  →  {res.evaluated_side_label}（參考 {res.odds_source} 賠率 {res.decimal_odds:.2f}）",
            text_color=rec_color,
        )

        # 大小分 / 大小球模型預測
        tot_name = "大小球模型" if is_soccer else "大小分模型"
        tot_prec = 2 if is_soccer else 1
        if res.predicted_total is not None and res.total_edge is not None and res.total_ev_percent is not None:
            t_color = c["positive_green"] if res.total_ev_percent > 0 else c["text_secondary"]
            self.lbl_total_summary.configure(
                text=(
                    f"{tot_name}：預測總{unit} {res.predicted_total:.{tot_prec}f} vs 盤口 {res.market_total:g}  →  "
                    f"傾向 {res.total_side_label} ｜ 盤差 {res.total_edge:+.2f} {unit} ｜ "
                    f"勝率 {(res.total_win_probability or 0.5) * 100:.1f}% ｜ "
                    f"EV {res.total_ev_percent:+.2f}% ｜ 1/4 凱利 {(res.total_kelly_pct or 0.0):.2f}%"
                ),
                text_color=t_color,
            )
        elif res.predicted_total is not None:
            self.lbl_total_summary.configure(
                text=f"{tot_name}：模型推估總{unit} {res.predicted_total:.{tot_prec}f} {unit}（填入盤口大小可計算大小 EV%）",
                text_color=c["text_secondary"],
            )
        else:
            self.lbl_total_summary.configure(text=f"{tot_name}：缺少場均攻防數據，無法估算。", text_color=c["text_muted"])

        # 全因子拆解 / 1X2 資訊
        if is_soccer:
            self.lbl_breakdown.configure(
                text=(
                    f"{res.strength_method} ｜ {res.soccer_1x2_note}\n"
                    f"近況動能{res.momentum_adj:+.2f}球 ｜ 密集賽程(主{res.home_b2b_adj:+.2f}/客{res.away_b2b_adj:+.2f}) ｜ "
                    f"傷停(主{res.home_injury_adj:+.2f}/客{res.away_injury_adj:+.2f})"
                )
            )
        else:
            alt_note = f"+海拔{res.altitude_adj:+.1f}" if res.altitude_adj else ""
            conf_line = f"{res.confidence_summary}\n" if res.confidence_summary else ""
            travel_note = f"旅行{res.travel_adj:+.2f}({res.travel_km:,.0f}km)" if res.travel_km > 0 else "旅行+0.00"
            self.lbl_breakdown.configure(
                text=(
                    f"{conf_line}"
                    f"18因素全模型（{res.strength_method}）："
                    f"攻防效率(主{res.home_strength:+.1f}/客{res.away_strength:+.1f}) ｜ "
                    f"主客{res.home_court_adj + res.split_adj:+.2f}{alt_note} ｜ 近10場動能{res.momentum_adj:+.2f} ｜ "
                    f"B2B(主{res.home_b2b_adj:+.1f}/客{res.away_b2b_adj:+.1f}) ｜ 休兵{res.rest_adj:+.2f} ｜ {travel_note}\n"
                    f"傷兵(主{res.home_injury_adj:+.1f}/客{res.away_injury_adj:+.1f}) ｜ 輪替{res.rotation_adj:+.2f} ｜ "
                    f"裁判{res.referee_adj:+.2f}(總{res.referee_total_adj:+.1f}) ｜ 盤口移動{res.line_move_adj:+.2f} ｜ "
                    f"節奏{res.pace_adj:+.2f} ｜ FG{res.shooting_fg_adj:+.2f}/3P{res.shooting_3p_adj:+.2f}/FT{res.ft_adj:+.2f} ｜ "
                    f"失誤{res.turnover_adj:+.2f}/籃板{res.rebound_adj:+.2f} ｜ 對戰{res.h2h_adj:+.2f}"
                )
            )

        # 更新可直接複製的建議投注摘要框
        self._last_prediction = res
        self._last_copy_text = format_betting_copy_text(g, res)
        self._set_textbox_selectable_readonly(self.txt_copy_summary, self._last_copy_text)

    def _reset_result_cards(self, message: str) -> None:
        c = config.COLORS
        for val_lbl, sub_lbl in (self.metric_margin, self.metric_edge, self.metric_ev, self.metric_kelly):
            val_lbl.configure(text="--", text_color=c["text_primary"])
            sub_lbl.configure(text="--")
        self.banner_frame.configure(border_color=c["border"])
        self.lbl_recommendation.configure(text=message, text_color=c["text_secondary"])
        self.lbl_total_summary.configure(text="大小分模型預測：--", text_color=c["text_muted"])
        self.lbl_breakdown.configure(text="全因子模型拆解：--")
        self._last_copy_text = ""
        self._last_prediction = None
        self._set_textbox_selectable_readonly(self.txt_copy_summary, message)

    def _clear_matchup_view(self) -> None:
        self.lbl_away_title.configure(text="客隊：--")
        self.lbl_home_title.configure(text="主隊：--")
        self.lbl_away_sub.configure(text="--")
        self.lbl_home_sub.configure(text="--")
        self.lbl_score_big.configure(text="VS")
        self.lbl_live_status.configure(text="目前無賽程資料")
        self.lbl_start_time.configure(text="--")
        self.lbl_linescores.grid_remove()
        for child in self.badges_frame.winfo_children():
            child.destroy()
        for child in self.bookmakers_frame.winfo_children():
            child.destroy()
        for lbl in self.away_stat_labels + self.home_stat_labels:
            lbl.configure(text="--")
        for a_lbl, h_lbl in self._intel_rows.values():
            a_lbl.configure(text="--")
            h_lbl.configure(text="--")
        self.lbl_trends_summary.configure(text="尚無賽事資料。")
        self._set_textbox_readonly(self.txt_injuries, "無資料。")
        self._reset_result_cards("請點擊左側「更新今日即時比分」、「明日盤口賽程」或「模擬模式 (Demo)」。")

    # ------------------------------------------------------------------
    # 工具函式與狀態列
    # ------------------------------------------------------------------
    def _set_status(self, message: str, *, source: str | None) -> None:
        c = config.COLORS
        self.lbl_status.configure(text=message)
        if source is None:
            return

        badge_styles = {
            "tw_parlay_json": (" 台灣運彩 JSON ", c["accent_yellow"], "#121212"),
            "espn_live": (" ESPN 即時 ", c["positive_green"], "#121212"),
            "sqlite_cache": (" SQLite 快取 ", c["warning_amber"], "#121212"),
            "demo": (" 模擬模式 ", c["accent_yellow"], "#121212"),
            "loading": (" 更新中... ", c["accent_yellow"], "#121212"),
            "empty": (" 離線無資料 ", c["negative_red"], "#FFFFFF"),
            "init": (" 初始化 ", c["button_secondary"], c["accent_yellow"]),
        }
        text, bg, fg = badge_styles.get(source, (" 狀態 ", c["button_secondary"], c["text_primary"]))
        self.lbl_source_badge.configure(text=text, fg_color=bg, text_color=fg)

    @staticmethod
    def _set_entry_value(entry: ctk.CTkEntry, value: str) -> None:
        entry.delete(0, "end")
        if value:
            entry.insert(0, value)

    @staticmethod
    def _set_textbox_readonly(textbox: ctk.CTkTextbox, content: str) -> None:
        textbox.configure(state="normal")
        textbox.delete("1.0", "end")
        textbox.insert("1.0", content)
        textbox.configure(state="disabled")

    @staticmethod
    def _set_textbox_selectable_readonly(textbox: ctk.CTkTextbox, content: str) -> None:
        """讓文字框內容保持不可亂改，但允許滑鼠反白選取與 Ctrl+C / Ctrl+A 複製。"""
        textbox.configure(state="normal")
        textbox.delete("1.0", "end")
        textbox.insert("1.0", content)
        # 攔截一般打字鍵，但放行 Ctrl+C / Ctrl+A / 方向鍵
        def _block_edit(event: Any) -> str | None:
            ctrl = bool(event.state & 0x4)
            if ctrl and str(event.keysym).lower() in ("c", "a"):
                return None
            if str(event.keysym) in ("Left", "Right", "Up", "Down", "Home", "End", "Prior", "Next"):
                return None
            return "break"

        textbox._textbox.bind("<Key>", _block_edit)

    @staticmethod
    def _parse_float_field(
        raw_text: str,
        field_name: str,
        *,
        required: bool = False,
        default: float | None = None,
    ) -> float | None:
        cleaned = raw_text.strip()
        if not cleaned:
            if required:
                raise ValueError(f"「{field_name}」不可為空")
            return default
        try:
            return float(cleaned)
        except ValueError as exc:
            raise ValueError(f"「{field_name}」必須為數字（目前輸入：{cleaned}）") from exc

    def _handle_tk_exception(self, exc_type: type[BaseException], exc_val: BaseException, exc_tb: Any) -> None:
        logger.error("Tkinter UI 例外已被攔截", exc_info=(exc_type, exc_val, exc_tb))
        try:
            messagebox.showerror(
                "操作異常提醒",
                f"發生未預期錯誤（程式已保護不閃退）：\n{exc_val}",
            )
        except Exception:
            pass


def _format_streak_zh(streak_str: Any) -> str:
    s = str(streak_str or "").strip().upper()
    if len(s) >= 2 and s[0] == "W" and s[1:].isdigit():
        return f"{s[1:]}連勝"
    if len(s) >= 2 and s[0] == "L" and s[1:].isdigit():
        return f"{s[1:]}連敗"
    return "-"
