"""桌面版【策略回測與資金曲線】視窗（第 26 號工作單）。

功能亮點：
1. 支援 ESPN 近 7 / 14 / 30 天真實歷史完賽比分與收盤賠率回測，以及本機已存檔歷史分析紀錄回測。
2. 零外部繪圖套件依賴：使用原生 Tkinter Canvas 繪製高對比互動式資金曲線（實際資金 vs 理論 EV 線），
   支援滑鼠游標懸停檢視每一筆賽果、損益、資金水位與當下回撤%。
3. 完整顯示勝率、損益兩平勝率、平均理論 EV%、總報酬率 ROI%、最大回撤（MDD）、最長連敗與智慧風險警示（紅／黃／綠）。
4. 一鍵匯出單頁 HTML 回測報告（內嵌向量 SVG 資金曲線）與 CSV 逐場明細。
"""

from __future__ import annotations

import csv
import queue
import threading
import tkinter as tk
import webbrowser
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tkinter import filedialog, messagebox
from typing import Any

import customtkinter as ctk

import config
from database import DatabaseManager
from engine.backtester import (
    BacktestConfig,
    BacktestSummary,
    build_backtest_html_report,
    run_backtest_from_db,
    sync_nba_historical_games,
)

FONT_FAMILY = "Microsoft JhengHei UI"
TW_TZ = timezone(timedelta(hours=config.TAIWAN_UTC_OFFSET_HOURS))


class BacktestDialog(ctk.CTkToplevel):
    """NBA 歷史賽果賠率回測、ROI 資金曲線與風險警示視窗。"""

    def __init__(self, master: Any, *, db: DatabaseManager) -> None:
        super().__init__(master)
        c = config.COLORS
        self.db = db
        self._summary: BacktestSummary | None = None
        self._point_coords: list[tuple[float, float, dict[str, Any]]] = []
        self._is_syncing: bool = False
        self._msg_queue: queue.Queue[tuple[str, Any]] = queue.Queue()

        self.source_var = tk.StringVar(value="ESPN 近14天")
        self.staking_var = tk.StringVar(value="固定均注")

        self.title("策略回測中心 — 歷史賽果賠率・勝率・EV・ROI・最大回撤・資金曲線")
        self.geometry("1200x800")
        self.minsize(1020, 680)
        self.configure(fg_color=c["bg_main"])
        self.transient(master)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(4, weight=1)

        self._build_header()
        self._build_controls()
        self._build_kpi_bar()
        self._build_chart_and_alerts()
        self._build_trade_table()

        self.after(150, self._run_backtest_now)

    # ------------------------------------------------------------------
    # 介面建構
    # ------------------------------------------------------------------
    def _build_header(self) -> None:
        c = config.COLORS
        hdr = ctk.CTkFrame(self, fg_color=c["bg_panel"], corner_radius=0, border_width=1, border_color=c["border"])
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            hdr,
            text="📈 NBA 18 因素策略回測中心（歷史賽果賠率 ｜ 勝率 ｜ EV ｜ ROI ｜ 最大回撤 ｜ 資金曲線 ｜ 風險警示）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=17, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=16, pady=(10, 2))

        self.lbl_status = ctk.CTkLabel(
            hdr,
            text="18因素模型（傷兵/休息/主客/裁判/盤口移動/輪替/節奏/命中率/三分/失誤/籃板/罰球/對戰/攻防效率/近10場/B2B/旅行距離/海拔）｜點擊「同步歷史賽果並回測」自動擷取 ESPN 真實收盤賠率。",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_muted"],
            anchor="w",
        )
        self.lbl_status.grid(row=1, column=0, sticky="w", padx=16, pady=(0, 8))

    def _build_controls(self) -> None:
        c = config.COLORS
        bar = ctk.CTkFrame(self, fg_color=c["bg_card"], corner_radius=10, border_width=1, border_color=c["border"])
        bar.grid(row=1, column=0, sticky="ew", padx=14, pady=(10, 6))

        # 第一列：資料來源 + 注碼模式 + 執行／匯出按鈕
        row1 = ctk.CTkFrame(bar, fg_color="transparent")
        row1.pack(fill="x", padx=12, pady=(10, 6))

        ctk.CTkLabel(
            row1, text="資料來源：", font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"), text_color=c["text_secondary"]
        ).pack(side="left")

        ctk.CTkSegmentedButton(
            row1,
            values=["ESPN 近7天", "ESPN 近14天", "ESPN 近30天", "本機分析紀錄"],
            variable=self.source_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            selected_color="#A16207",
            selected_hover_color="#854D0E",
            unselected_color=c["bg_input"],
            text_color=c["text_primary"],
            command=lambda _v: self._run_backtest_now(),
        ).pack(side="left", padx=(4, 14))

        ctk.CTkLabel(
            row1, text="注碼模式：", font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"), text_color=c["text_secondary"]
        ).pack(side="left")

        ctk.CTkSegmentedButton(
            row1,
            values=["固定均注", "1/4 凱利"],
            variable=self.staking_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            selected_color="#A16207",
            selected_hover_color="#854D0E",
            unselected_color=c["bg_input"],
            text_color=c["text_primary"],
            command=lambda _v: self._run_backtest_now(),
        ).pack(side="left", padx=(4, 10))

        ctk.CTkButton(
            row1,
            text="📤 匯出 CSV",
            width=96,
            height=30,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            command=self._export_csv,
        ).pack(side="right", padx=(6, 0))

        ctk.CTkButton(
            row1,
            text="📄 匯出 HTML 報表",
            width=126,
            height=30,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color="#1E3A5F",
            hover_color="#254B7A",
            text_color="#E0F2FE",
            command=self._export_html,
        ).pack(side="right", padx=(6, 0))

        # 第二列：數值參數與執行按鈕
        row2 = ctk.CTkFrame(bar, fg_color="transparent")
        row2.pack(fill="x", padx=12, pady=(0, 10))

        self.entry_min_ev = self._make_param_entry(row2, "最小 EV%：", "0.0", width=66)
        self.entry_min_edge = self._make_param_entry(row2, "最小 Edge(分)：", "0.0", width=66)
        self.entry_bankroll = self._make_param_entry(row2, "起始資金($)：", "10000", width=86)
        self.entry_stake = self._make_param_entry(row2, "均注單注($)：", "200", width=76)

        self.btn_sync_and_run = ctk.CTkButton(
            row2,
            text="🔄 同步歷史賽果賠率並回測",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            height=32,
            width=210,
            command=self._start_sync_and_backtest,
        )
        self.btn_sync_and_run.pack(side="right")

        ctk.CTkButton(
            row2,
            text="▶ 依快取重跑回測",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["accent_yellow"],
            height=32,
            width=136,
            command=self._run_backtest_now,
        ).pack(side="right", padx=(0, 8))

    def _make_param_entry(self, parent: ctk.CTkFrame, label: str, default: str, *, width: int = 72) -> ctk.CTkEntry:
        c = config.COLORS
        ctk.CTkLabel(
            parent, text=label, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=c["text_secondary"]
        ).pack(side="left", padx=(0, 4))
        ent = ctk.CTkEntry(
            parent,
            width=width,
            height=28,
            fg_color=c["bg_input"],
            border_color=c["border"],
            text_color=c["text_primary"],
            font=ctk.CTkFont(family="Consolas", size=12, weight="bold"),
        )
        ent.pack(side="left", padx=(0, 12))
        ent.insert(0, default)
        ent.bind("<Return>", lambda _e: self._run_backtest_now())
        return ent

    def _build_kpi_bar(self) -> None:
        kpi = ctk.CTkFrame(self, fg_color="transparent")
        kpi.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 6))
        kpi.grid_columnconfigure((0, 1, 2, 3, 4, 5), weight=1)

        self.kpi_bets = self._make_kpi_box(kpi, 0, "進場 / 掃描場次")
        self.kpi_wr = self._make_kpi_box(kpi, 1, "過盤勝率 (W-L-P)")
        self.kpi_ev = self._make_kpi_box(kpi, 2, "平均理論 EV%")
        self.kpi_roi = self._make_kpi_box(kpi, 3, "總報酬率 ROI%")
        self.kpi_mdd = self._make_kpi_box(kpi, 4, "最大回撤 MDD")
        self.kpi_equity = self._make_kpi_box(kpi, 5, "期末資金 / 連敗")

    def _make_kpi_box(self, parent: ctk.CTkFrame, col: int, title: str) -> tuple[ctk.CTkLabel, ctk.CTkLabel]:
        c = config.COLORS
        box = ctk.CTkFrame(parent, fg_color=c["bg_card"], corner_radius=8, border_width=1, border_color=c["border"])
        box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 4, 0 if col == 5 else 4))
        ctk.CTkLabel(
            box, text=title, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=c["text_muted"]
        ).pack(anchor="w", padx=10, pady=(8, 1))
        val = ctk.CTkLabel(
            box, text="--", font=ctk.CTkFont(family=FONT_FAMILY, size=17, weight="bold"), text_color=c["accent_yellow"]
        )
        val.pack(anchor="w", padx=10)
        sub = ctk.CTkLabel(
            box, text="--", font=ctk.CTkFont(family=FONT_FAMILY, size=10), text_color=c["text_secondary"]
        )
        sub.pack(anchor="w", padx=10, pady=(0, 8))
        return val, sub

    def _build_chart_and_alerts(self) -> None:
        c = config.COLORS
        mid = ctk.CTkFrame(self, fg_color="transparent")
        mid.grid(row=3, column=0, sticky="ew", padx=14, pady=(0, 6))
        mid.grid_columnconfigure(0, weight=3)
        mid.grid_columnconfigure(1, weight=2)

        # 左側：互動式資金曲線 Canvas
        chart_card = ctk.CTkFrame(mid, fg_color=c["bg_card"], corner_radius=10, border_width=1, border_color=c["border"])
        chart_card.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        chart_card.grid_columnconfigure(0, weight=1)

        ch_top = ctk.CTkFrame(chart_card, fg_color="transparent")
        ch_top.grid(row=0, column=0, sticky="ew", padx=12, pady=(8, 2))
        ctk.CTkLabel(
            ch_top,
            text="資金曲線（綠/紅實線＝實際資金 ｜ 藍虛線＝理論 EV 期望線 ｜ 移動滑鼠看明細）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            text_color=c["accent_yellow"],
        ).pack(side="left")

        self.lbl_hover = ctk.CTkLabel(
            ch_top,
            text="",
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            text_color=c["text_primary"],
        )
        self.lbl_hover.pack(side="right")

        self.canvas = tk.Canvas(
            chart_card,
            height=210,
            bg="#141414",
            highlightthickness=1,
            highlightbackground=c["border"],
        )
        self.canvas.grid(row=1, column=0, sticky="ew", padx=12, pady=(2, 10))
        self.canvas.bind("<Configure>", lambda _e: self._draw_equity_curve())
        self.canvas.bind("<Motion>", self._on_canvas_hover)

        # 右側：智慧風險警示區
        alert_card = ctk.CTkFrame(mid, fg_color=c["bg_card"], corner_radius=10, border_width=1, border_color=c["border"])
        alert_card.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        alert_card.grid_columnconfigure(0, weight=1)
        alert_card.grid_rowconfigure(1, weight=1)

        ctk.CTkLabel(
            alert_card,
            text="⚠️ 風險警示與模型健康診斷",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
        ).grid(row=0, column=0, sticky="w", padx=12, pady=(8, 4))

        self.alerts_scroll = ctk.CTkScrollableFrame(alert_card, height=195, fg_color=c["bg_panel"], corner_radius=8)
        self.alerts_scroll.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.alerts_scroll.grid_columnconfigure(0, weight=1)

    def _build_trade_table(self) -> None:
        c = config.COLORS
        tbl_card = ctk.CTkFrame(self, fg_color=c["bg_card"], corner_radius=10, border_width=1, border_color=c["border"])
        tbl_card.grid(row=4, column=0, sticky="nsew", padx=14, pady=(0, 12))
        tbl_card.grid_columnconfigure(0, weight=1)
        tbl_card.grid_rowconfigure(1, weight=1)

        self.lbl_table_title = ctk.CTkLabel(
            tbl_card,
            text="歷史賽果與收盤賠率逐場明細（0 筆）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["accent_yellow"],
        )
        self.lbl_table_title.grid(row=0, column=0, sticky="w", padx=12, pady=(8, 4))

        self.trades_scroll = ctk.CTkScrollableFrame(tbl_card, fg_color=c["bg_panel"], corner_radius=8)
        self.trades_scroll.grid(row=1, column=0, sticky="nsew", padx=10, pady=(0, 10))
        self.trades_scroll.grid_columnconfigure(0, weight=1)

    # ------------------------------------------------------------------
    # 參數解析、背景同步與回測運算
    # ------------------------------------------------------------------
    def _build_config(self) -> BacktestConfig:
        src_val = self.source_var.get()
        if src_val == "本機分析紀錄":
            source, days = "analysis_logs", 30
        elif src_val == "ESPN 近7天":
            source, days = "espn_history", 7
        elif src_val == "ESPN 近30天":
            source, days = "espn_history", 30
        else:
            source, days = "espn_history", 14

        min_ev = float(self.entry_min_ev.get().strip() or "0")
        min_edge = float(self.entry_min_edge.get().strip() or "0")
        bankroll = float(self.entry_bankroll.get().strip() or "10000")
        stake = float(self.entry_stake.get().strip() or "200")
        if bankroll < 100:
            raise ValueError("起始資金需至少 100")
        if stake < 10:
            raise ValueError("單筆均注金額需至少 10")

        staking_mode = "kelly_quarter" if self.staking_var.get() == "1/4 凱利" else "flat"
        return BacktestConfig(
            source=source,
            days=days,
            min_ev_pct=min_ev,
            min_edge=min_edge,
            staking_mode=staking_mode,
            initial_bankroll=bankroll,
            flat_stake=stake,
        )

    def _start_sync_and_backtest(self) -> None:
        if self._is_syncing:
            return
        try:
            cfg = self._build_config()
        except ValueError as exc:
            messagebox.showerror("參數錯誤", str(exc), parent=self)
            return

        if cfg.source == "analysis_logs":
            self._run_backtest_now()
            return

        self._is_syncing = True
        self.btn_sync_and_run.configure(state="disabled", text="正在同步歷史賽果與賠率...")
        self.lbl_status.configure(
            text=f"正在向 ESPN 抓取近 {cfg.days} 天完賽比分與真實收盤賠率（約 3~8 秒）...",
            text_color=config.COLORS["accent_yellow"],
        )

        def _worker() -> None:
            try:
                stats = sync_nba_historical_games(
                    self.db,
                    days=cfg.days,
                    progress_cb=lambda msg: self._msg_queue.put(("progress", msg)),
                )
                summary = run_backtest_from_db(self.db, cfg)
                self._msg_queue.put(("done", (stats, summary)))
            except Exception as exc:
                self._msg_queue.put(("error", str(exc)))

        threading.Thread(target=_worker, daemon=True).start()
        self.after(100, self._poll_queue)

    def _poll_queue(self) -> None:
        try:
            while True:
                kind, payload = self._msg_queue.get_nowait()
                if not self.winfo_exists():
                    return
                if kind == "progress":
                    self.lbl_status.configure(text=str(payload), text_color=config.COLORS["accent_yellow"])
                elif kind == "done":
                    self._is_syncing = False
                    self.btn_sync_and_run.configure(state="normal", text="🔄 同步歷史賽果賠率並回測")
                    stats, summary = payload
                    self.lbl_status.configure(
                        text=(
                            f"同步完成：新抓 {stats['fetched_new']} 場（含收盤賠率 {stats['with_closing_odds']} 場、"
                            f"沿用快取 {stats['skipped_cached']} 場）｜ {summary.data_note}"
                        ),
                        text_color=config.COLORS["positive_green"],
                    )
                    self._render_summary(summary)
                    return
                elif kind == "error":
                    self._is_syncing = False
                    self.btn_sync_and_run.configure(state="normal", text="🔄 同步歷史賽果賠率並回測")
                    self.lbl_status.configure(text=f"同步失敗：{payload}", text_color=config.COLORS["negative_red"])
                    return
        except queue.Empty:
            pass

        if self._is_syncing and self.winfo_exists():
            self.after(100, self._poll_queue)

    def _run_backtest_now(self) -> None:
        try:
            cfg = self._build_config()
        except ValueError as exc:
            messagebox.showerror("參數錯誤", str(exc), parent=self)
            return

        summary = run_backtest_from_db(self.db, cfg)
        if summary.total_scanned == 0 and cfg.source == "espn_history":
            self.lbl_status.configure(
                text=f"本機尚無近 {cfg.days} 天 NBA 歷史快取，請點擊「🔄 同步歷史賽果賠率並回測」抓一次資料即可離線反覆回測！",
                text_color=config.COLORS["warning_amber"],
            )
        else:
            self.lbl_status.configure(text=summary.data_note, text_color=config.COLORS["text_secondary"])
        self._render_summary(summary)

    # ------------------------------------------------------------------
    # 畫面渲染（KPI / Canvas 資金曲線 / 警示卡片 / 明細列表）
    # ------------------------------------------------------------------
    def _render_summary(self, s: BacktestSummary) -> None:
        c = config.COLORS
        self._summary = s

        # 1. KPI 看板
        self.kpi_bets[0].configure(text=f"{s.total_bets} 場", text_color=c["accent_yellow"])
        self.kpi_bets[1].configure(text=f"共掃描 {s.total_scanned} 場 ｜ 正EV佔 {s.positive_ev_ratio_pct or 0:.0f}%")

        wr_txt = f"{s.win_rate_pct:.1f}%" if s.win_rate_pct is not None else "--"
        be_txt = f"兩平需 {s.breakeven_win_rate_pct:.1f}%" if s.breakeven_win_rate_pct is not None else "--"
        wr_col = (
            c["positive_green"]
            if (s.win_rate_pct is not None and s.breakeven_win_rate_pct is not None and s.win_rate_pct >= s.breakeven_win_rate_pct)
            else (c["negative_red"] if s.win_rate_pct is not None else c["text_primary"])
        )
        self.kpi_wr[0].configure(text=wr_txt, text_color=wr_col)
        self.kpi_wr[1].configure(text=f"{s.wins}勝 {s.losses}負 {s.pushes}走 ｜ {be_txt}")

        ev_txt = f"{s.avg_ev_pct:+.2f}%" if s.avg_ev_pct is not None else "--"
        self.kpi_ev[0].configure(
            text=ev_txt,
            text_color=c["positive_green"] if (s.avg_ev_pct or 0) > 0 else c["text_primary"],
        )
        self.kpi_ev[1].configure(text=f"平均賠率 {s.avg_odds or '--'} ｜ 期望損益 {s.expected_total_profit:+,.0f}")

        roi_txt = f"{s.roi_pct:+.2f}%" if s.roi_pct is not None else "--"
        roi_col = c["positive_green"] if (s.roi_pct or 0) > 0 else (c["negative_red"] if (s.roi_pct or 0) < 0 else c["text_primary"])
        self.kpi_roi[0].configure(text=roi_txt, text_color=roi_col)
        self.kpi_roi[1].configure(text=f"實際損益 {s.net_profit:+,.0f} ｜ 總投入 ${s.total_staked:,.0f}")

        mdd_col = c["negative_red"] if s.max_drawdown_pct >= 20 else (c["warning_amber"] if s.max_drawdown_pct >= 10 else c["positive_green"])
        self.kpi_mdd[0].configure(text=f"-{s.max_drawdown_pct:.1f}%", text_color=mdd_col)
        self.kpi_mdd[1].configure(text=f"-${s.max_drawdown_amount:,.0f} ({s.mdd_peak_date}→{s.mdd_trough_date})")

        eq_col = c["positive_green"] if s.final_bankroll >= s.initial_bankroll else c["negative_red"]
        self.kpi_equity[0].configure(text=f"${s.final_bankroll:,.0f}", text_color=eq_col)
        self.kpi_equity[1].configure(text=f"本金報酬 {s.bankroll_return_pct:+.1f}% ｜ 最長連敗 {s.max_losing_streak} 場")

        # 2. 資金曲線
        self._draw_equity_curve()

        # 3. 風險警示卡片
        for ch in self.alerts_scroll.winfo_children():
            ch.destroy()

        level_styles = {
            "danger": ("#3B1616", c["negative_red"], "#FECACA"),
            "warning": ("#352912", c["warning_amber"], "#FDE68A"),
            "ok": ("#132C1D", c["positive_green"], "#BBF7D0"),
        }
        for idx, alert in enumerate(s.alerts):
            bg, bd, fg = level_styles.get(alert.level, (c["bg_card"], c["border"], c["text_primary"]))
            box = ctk.CTkFrame(self.alerts_scroll, fg_color=bg, corner_radius=8, border_width=1, border_color=bd)
            box.grid(row=idx, column=0, sticky="ew", padx=4, pady=4)
            ctk.CTkLabel(
                box,
                text=alert.title,
                font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
                text_color=fg,
                anchor="w",
                wraplength=390,
                justify="left",
            ).pack(anchor="w", padx=10, pady=(7, 2))
            ctk.CTkLabel(
                box,
                text=alert.message,
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                text_color=c["text_secondary"],
                anchor="w",
                wraplength=390,
                justify="left",
            ).pack(anchor="w", padx=10, pady=(0, 7))

        # 4. 逐場明細表
        for ch in self.trades_scroll.winfo_children():
            ch.destroy()

        self.lbl_table_title.configure(text=f"歷史賽果與收盤賠率逐場明細（共 {len(s.trades)} 筆，最新顯示於上方）")
        if not s.trades:
            ctk.CTkLabel(
                self.trades_scroll,
                text="目前無符合門檻的回測場次。請按「同步歷史賽果賠率並回測」或調整 EV%／Edge 門檻。",
                font=ctk.CTkFont(family=FONT_FAMILY, size=12),
                text_color=c["text_muted"],
            ).grid(row=0, column=0, pady=24)
            return

        hdr = ctk.CTkFrame(self.trades_scroll, fg_color="#222222", corner_radius=6)
        hdr.grid(row=0, column=0, sticky="ew", padx=4, pady=(2, 4))
        weights = [1, 2, 3, 3, 1, 1, 1, 2, 1, 2, 2, 1]
        for ci, w in enumerate(weights):
            hdr.grid_columnconfigure(ci, weight=w)
        col_names = ["#", "日期", "對戰", "方向與收盤盤口", "賠率", "Edge", "理論EV", "實際比分", "判定", "單場損益", "累計資金", "回撤"]
        for ci, name in enumerate(col_names):
            ctk.CTkLabel(
                hdr, text=name, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=c["accent_yellow"]
            ).grid(row=0, column=ci, padx=3, pady=5)

        for r_idx, t in enumerate(reversed(s.trades), start=1):
            row_bg = "#1D1D1D" if r_idx % 2 == 1 else "#171717"
            rf = ctk.CTkFrame(self.trades_scroll, fg_color=row_bg, corner_radius=4)
            rf.grid(row=r_idx, column=0, sticky="ew", padx=4, pady=1)
            for ci, w in enumerate(weights):
                rf.grid_columnconfigure(ci, weight=w)

            out_txt, out_col = {
                "win": ("✓ 過盤", c["positive_green"]),
                "loss": ("✗ 未過", c["negative_red"]),
                "push": ("— 走水", c["warning_amber"]),
            }.get(t.outcome, ("--", c["text_muted"]))

            prof_col = c["positive_green"] if t.profit > 0 else (c["negative_red"] if t.profit < 0 else c["text_secondary"])
            dd_col = c["negative_red"] if t.drawdown_pct >= 15 else c["text_muted"]

            vals = [
                (str(t.step), c["text_muted"]),
                (t.game_date, c["text_secondary"]),
                (t.matchup, c["text_primary"]),
                (t.side_label, c["accent_yellow"]),
                (f"{t.decimal_odds:.2f}", c["text_primary"]),
                (f"{t.edge:+.1f}", c["text_primary"]),
                (f"{t.ev_percent:+.1f}%", c["positive_green"] if t.ev_percent > 0 else c["text_secondary"]),
                (f"主{t.actual_home_score}:客{t.actual_away_score}", c["text_primary"]),
                (out_txt, out_col),
                (f"{t.profit:+,.0f}", prof_col),
                (f"${t.equity_after:,.0f}", c["text_primary"]),
                (f"-{t.drawdown_pct:.1f}%", dd_col),
            ]
            for ci, (txt, col) in enumerate(vals):
                ctk.CTkLabel(
                    rf, text=txt, font=ctk.CTkFont(family=FONT_FAMILY, size=11), text_color=col
                ).grid(row=0, column=ci, padx=3, pady=4)

    def _draw_equity_curve(self) -> None:
        cv = self.canvas
        cv.delete("all")
        self._point_coords.clear()

        w = max(cv.winfo_width(), 520)
        h = max(cv.winfo_height(), 200)

        if self._summary is None or len(self._summary.equity_curve) < 2:
            cv.create_text(
                w / 2, h / 2,
                text="尚無足夠回測場次繪製資金曲線（請點「同步歷史賽果賠率並回測」）",
                fill="#9CA3AF", font=(FONT_FAMILY, 11),
            )
            return

        s = self._summary
        pts = s.equity_curve
        pad_l, pad_r, pad_t, pad_b = 64, 18, 20, 26
        pw = w - pad_l - pad_r
        ph = h - pad_t - pad_b

        all_y = [p["equity"] for p in pts] + [p["expected_equity"] for p in pts] + [s.initial_bankroll]
        y_min, y_max = min(all_y), max(all_y)
        span = max(y_max - y_min, s.initial_bankroll * 0.05, 100.0)
        y_min -= span * 0.08
        y_max += span * 0.08
        n = len(pts) - 1

        def sx(step: int) -> float:
            return pad_l + (step / max(1, n)) * pw

        def sy(val: float) -> float:
            return pad_t + (1.0 - (val - y_min) / max(1e-6, (y_max - y_min))) * ph

        # 網格與 Y 軸刻度
        for i in range(5):
            gv = y_min + (i / 4.0) * (y_max - y_min)
            gy = sy(gv)
            cv.create_line(pad_l, gy, w - pad_r, gy, fill="#262626", width=1)
            cv.create_text(pad_l - 6, gy, text=f"${gv:,.0f}", fill="#9CA3AF", anchor="e", font=("Consolas", 9))

        # 起始本金基準線
        by = sy(s.initial_bankroll)
        cv.create_line(pad_l, by, w - pad_r, by, fill="#6B7280", dash=(4, 4), width=1)

        # 理論期望曲線（藍虛線）
        exp_flat: list[float] = []
        for p in pts:
            exp_flat.extend([sx(p["step"]), sy(p["expected_equity"])])
        cv.create_line(*exp_flat, fill="#60A5FA", width=1.8, dash=(5, 3))

        # 實際資金曲線
        line_col = "#22C55E" if s.final_bankroll >= s.initial_bankroll else "#EF4444"
        act_flat: list[float] = []
        for p in pts:
            px, py = sx(p["step"]), sy(p["equity"])
            act_flat.extend([px, py])
            self._point_coords.append((px, py, p))
        cv.create_line(*act_flat, fill=line_col, width=2.4)

        # 畫節點（勝綠 / 負紅 / 走黃）
        dot_r = 3.2 if n <= 60 else 2.2
        for px, py, p in self._point_coords[1:]:
            dc = "#22C55E" if p["outcome"] == "win" else ("#EF4444" if p["outcome"] == "loss" else "#F59E0B")
            cv.create_oval(px - dot_r, py - dot_r, px + dot_r, py + dot_r, fill=dc, outline="#121212")

        # X 軸起迄標示
        cv.create_text(pad_l, h - 10, text=f"起點 ({pts[1]['date']})", fill="#9CA3AF", anchor="w", font=("Consolas", 9))
        cv.create_text(w - pad_r, h - 10, text=f"共 {n} 場 ({pts[-1]['date']})", fill="#9CA3AF", anchor="e", font=("Consolas", 9))

    def _on_canvas_hover(self, event: Any) -> None:
        if not self._point_coords:
            return
        nearest = min(self._point_coords, key=lambda item: abs(item[0] - event.x))
        if abs(nearest[0] - event.x) <= 24:
            p = nearest[2]
            if p["step"] == 0:
                self.lbl_hover.configure(text=f"起始本金：${p['equity']:,.0f}")
            else:
                self.lbl_hover.configure(
                    text=f"#{p['step']} {p['label']} ｜ 損益 {p['profit']:+,.0f} ｜ 資金 ${p['equity']:,.0f} ｜ 回撤 -{p['drawdown_pct']:.1f}%"
                )

    # ------------------------------------------------------------------
    # 報表匯出
    # ------------------------------------------------------------------
    def _export_html(self) -> None:
        if self._summary is None or not self._summary.trades:
            messagebox.showinfo("匯出 HTML 報表", "目前沒有回測結果可匯出。", parent=self)
            return
        html_str = build_backtest_html_report(self._summary)
        out_dir = config.APP_DIR / "reports"
        out_dir.mkdir(parents=True, exist_ok=True)
        ts = datetime.now(TW_TZ).strftime("%Y%m%d_%H%M%S")
        out_path = out_dir / f"NBA_Backtest_ROI_{ts}.html"
        out_path.write_text(html_str, encoding="utf-8")
        webbrowser.open(out_path.as_uri())
        self.lbl_status.configure(text=f"✓ 已匯出並開啟回測報表：{out_path}", text_color=config.COLORS["positive_green"])

    def _export_csv(self) -> None:
        if self._summary is None or not self._summary.trades:
            messagebox.showinfo("匯出 CSV", "目前沒有回測結果可匯出。", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="匯出回測逐場明細 CSV",
            defaultextension=".csv",
            filetypes=[("CSV 檔案", "*.csv")],
            initialfile="nba_backtest_roi.csv",
        )
        if not path:
            return
        headers = [
            "序號", "日期", "對戰", "盤口來源", "收盤讓分", "小數賠率",
            "模型預測差", "Edge", "模型勝率%", "理論EV%", "建議方向",
            "實際主分", "實際客分", "結果", "投入金額", "單場損益", "累計資金", "回撤%",
        ]
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                w = csv.writer(f)
                w.writerow(headers)
                for t in self._summary.trades:
                    w.writerow([
                        t.step, t.game_date, t.matchup, t.odds_provider, t.market_spread, t.decimal_odds,
                        t.predicted_margin, t.edge, round(t.win_probability * 100, 1), t.ev_percent, t.side_label,
                        t.actual_home_score, t.actual_away_score, t.outcome, t.stake, t.profit, t.equity_after, t.drawdown_pct,
                    ])
            self.lbl_status.configure(text=f"✓ 已匯出 {len(self._summary.trades)} 筆回測明細至：{path}", text_color=config.COLORS["positive_green"])
        except OSError as exc:
            messagebox.showerror("匯出失敗", str(exc), parent=self)
