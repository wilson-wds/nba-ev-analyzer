"""桌面版輔助視窗：
1. UserGuideDialog：完整使用說明（NBA + 足球四大聯賽操作、指標判讀、複製與自動對獎教學）。
2. HistoryDialog：歷史分析紀錄與實際結果對照表（支援自動抓取 ESPN 賽果對獎、勝率/ROI 統計、手動補賽果、複製與匯出 CSV）。
"""

from __future__ import annotations

import csv
import queue
import threading
import tkinter as tk
from tkinter import filedialog, messagebox
from typing import Any, Callable

import customtkinter as ctk

import config
from database import DatabaseManager
from scrapers.soccer_fetcher import SoccerFetcher

FONT_FAMILY = "Microsoft JhengHei UI"


# ---------------------------------------------------------------------------
# 1. 使用說明彈窗
# ---------------------------------------------------------------------------
GUIDE_SECTIONS: list[tuple[str, str]] = [
    (
        "快速上手 4 步驟",
        """1. 切換球種／聯賽
   • 左側頂部可一鍵切換「NBA」、「足球全部」、「英超」、「西甲」、「德甲」、「義甲」。
   • 點擊「更新今日即時比分」可同步今日／本輪賽事與即時比分；點「明日/近期盤口」可查看下一輪未開賽盤口；離線時可切「模擬模式 (Demo)」預覽。

2. 選擇比賽檢視盤口與情報
   • 點擊左側任一場賽事，右側立即顯示即時比分、積分／戰績對比表、進階攻防數據、傷病情報與各大莊家自動 EV% 排行。
   • 程式會自動套用期望值最高的莊家盤口與雙邊賠率。

3. 微調場外變數（選用）
   • 可勾選「背靠背 B2B（NBA）」或「一週雙賽／歐戰疲勞（足球）」，並依傷停名單填入傷兵扣分／扣球。
   • 也可手動改寫讓分／讓球盤口、大小分與小數賠率，系統會即時重算。

4. 存檔紀錄、複製摘要 ＆ 匯出 A4 情報表
   • 點擊「即時計算並存檔」會將本次統計結果寫入本機 SQLite 歷史紀錄。
   • 點擊「📋 複製客觀情報摘要」可一鍵複製文字貼到 LINE／Discord／筆記。
   • 點擊「📄 匯出單場 A4 情報」或「📑 匯出當日 A4 總覽」可產出單頁 A4 列印版 HTML，直接於瀏覽器列印或轉存 PDF 分享。""",
    ),
    (
        "核心數據指標怎麼看",
        """• 預測分差 / 預期進球（Predicted Margin / xG）
  - NBA：模型推估「主隊得分 − 客隊得分」，正數代表看好主隊贏球。
  - 足球：泊松模型推估雙方進球期望（如 主 1.85 : 客 1.12）與 1X2 勝／平／負機率。

• 盤口偏差值（Edge）
  - 衡量「模型估算」與「市場基準盤口」之間的客觀統計落差。
  - NBA 門檻：Edge > +2.0 分標記為顯著偏差參考。
  - 足球門檻：Edge > +0.25 球標記為顯著偏差參考。

• 統計期望值 EV%（Expected Value）
  - 公式：EV = 勝率 × (小數賠率 − 1) − 敗率（足球整數盤／四分之一盤皆已納入走水機率）。
  - EV > 0%（綠色）：統計模型顯示正向偏差指標。
  - EV ≤ 0%（紅色）：模型無正向統計偏差（僅供歷史統計參考）。

• 1/4 凱利風險比例（Fractional Kelly）
  - 採保守的 1/4 凱利公式換算統計風險比例（上限鎖定 25%），EV ≤ 0 時自動顯示 0.00%，僅供數學模型研究參考。""",
    ),
    (
        "NBA vs 足球四大聯賽模型說明",
        """【NBA 全因子預測模型】
• 整合場均淨勝分（DIFF）、近 10 場狀態、主客場戰績分化、連勝／連敗動能、主場優勢（+2.0 分）、丹佛高海拔主場（+0.8 分）、背靠背 B2B（主 -1.5 / 客 -2.5）、4 天 3 戰密集賽程（-1.0）、休兵天數差與傷兵扣分。
• 同步計算讓分盤與大小分預測總分、勝率與 EV%。

【足球四大聯賽（英超／西甲／德甲／義甲）泊松進球模型】
• 依各聯賽場均進球基準與球隊進攻／防守效率，建構雙變量泊松（Poisson）＋ Dixon-Coles 低比分相關性修正矩陣（0~8 球）。
• 自動納入主客場進球係數、近 5 場狀態（W/D/L）、一週雙賽／歐戰疲勞與傷停扣球微調。
• 同時輸出：
  1) 亞洲讓球盤（含 0、±0.25、±0.5、±0.75、±1.0、±1.5 等走水／半贏計算）與 EV%
  2) 大小球（Over / Under）進球機率與 EV%
  3) 1X2 勝／平／負機率、雙方進球（BTTS）機率與 1X2 最佳價值選項。""",
    ),
    (
        "歷史紀錄、自動對獎與多莊家設定",
        """【歷史紀錄與實際結果對照】
• 每次點擊「即時計算並存檔」都會記錄當下預測（建議方向、盤口、賠率、預測分差、Edge、EV% 與大小分傾向）。
• 開啟左側「📊 歷史紀錄與對獎」可一次對照「分析結果 vs 實際賽果」，並自動統計總命中率、過盤戰績與 1 單位均注 ROI%。
• 點擊「🔄 同步最新賽果（自動對獎）」會自動向 ESPN 查詢所有待開獎場次的最終比分，自動判定「過盤 / 未過盤 / 走水」。
• 若為模擬場次或自訂賽事，也可點擊單筆「補賽果」手動輸入實際比分立即結算，或按「匯出 CSV」用 Excel 分析。

【多莊家即時比價（Bet365 / Pinnacle 等）】
• 免金鑰預設即自動串接 ESPN / DraftKings 即時盤口與雙邊賠率。
• 若想同時比價 Bet365、Pinnacle、FanDuel、BetMGM，可至 the-odds-api.com 申請免費 API Key（每月 500 次免費額度），點左側「多莊家賠率設定」貼上即可啟用。

【免責聲明】
本工具所提供之即時數據、四要素效率、賽程疲勞標籤、盤口快照與歷史統計指標，僅供運動賽事客觀研究與數據統計參考，絕不涉及任何報牌、穩贏保證或投注建議。""",
    ),
]


class UserGuideDialog(ctk.CTkToplevel):
    """分頁式完整使用說明彈窗。"""

    def __init__(self, master: Any) -> None:
        super().__init__(master)
        c = config.COLORS
        self.title("使用說明 — NBA & 足球賽前數據情報與統計分析儀")
        self.geometry("760x600")
        self.minsize(640, 480)
        self.configure(fg_color=c["bg_main"])
        self.transient(master)
        self.grab_set()

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(1, weight=1)

        # 頂部標題
        hdr = ctk.CTkFrame(self, fg_color=c["bg_panel"], corner_radius=0)
        hdr.grid(row=0, column=0, sticky="ew")
        ctk.CTkLabel(
            hdr,
            text=f"使用說明與指標指南（v{config.APP_VERSION}）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold"),
            text_color=c["accent_yellow"],
        ).pack(anchor="w", padx=18, pady=(12, 2))
        ctk.CTkLabel(
            hdr,
            text="涵蓋 NBA 全因子模型、足球四大聯賽（英超／西甲／德甲／義甲）泊松模型、一鍵複製與歷史對獎功能",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_muted"],
        ).pack(anchor="w", padx=18, pady=(0, 10))

        # 分頁內容區
        tabview = ctk.CTkTabview(
            self,
            fg_color=c["bg_card"],
            segmented_button_fg_color=c["bg_panel"],
            segmented_button_selected_color=c["accent_yellow"],
            segmented_button_selected_hover_color=c["accent_yellow_hover"],
            segmented_button_unselected_color=c["bg_input"],
            segmented_button_unselected_hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            text_color_disabled=c["text_muted"],
        )
        tabview.grid(row=1, column=0, sticky="nsew", padx=14, pady=(10, 10))

        for title, body in GUIDE_SECTIONS:
            tab = tabview.add(title)
            tab.grid_columnconfigure(0, weight=1)
            tab.grid_rowconfigure(0, weight=1)
            tb = ctk.CTkTextbox(
                tab,
                fg_color=c["bg_panel"],
                text_color=c["text_primary"],
                font=ctk.CTkFont(family=FONT_FAMILY, size=13),
                wrap="word",
                border_width=1,
                border_color=c["border"],
            )
            tb.grid(row=0, column=0, sticky="nsew", padx=6, pady=6)
            tb.insert("1.0", body.strip())
            tb.configure(state="disabled")

        # 讓選中分頁按鈕文字為深黑以保持高對比
        try:
            tabview._segmented_button.configure(
                font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
                text_color=c["text_primary"],
            )
        except Exception:
            pass

        # 底部關閉按鈕
        foot = ctk.CTkFrame(self, fg_color="transparent")
        foot.grid(row=2, column=0, sticky="ew", padx=14, pady=(0, 12))
        ctk.CTkButton(
            foot,
            text="我知道了，關閉說明",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            width=180,
            height=34,
            command=self.destroy,
        ).pack(side="right")


# ---------------------------------------------------------------------------
# 2. 歷史紀錄（分析結果 vs 實際結果）彈窗
# ---------------------------------------------------------------------------
class HistoryDialog(ctk.CTkToplevel):
    """歷史分析紀錄與實際結果對照視窗（自動向 ESPN 查詢賽果對獎 + 勝率/ROI 統計）。"""

    def __init__(
        self,
        master: Any,
        *,
        db: DatabaseManager,
        soccer_fetcher: SoccerFetcher,
        on_copy_text: Callable[[str], None] | None = None,
    ) -> None:
        super().__init__(master)
        c = config.COLORS
        self.db = db
        self.soccer_fetcher = soccer_fetcher
        self.on_copy_text = on_copy_text
        self._sync_queue: queue.Queue[tuple[int, int, str]] = queue.Queue()
        self._is_syncing = False

        self.sport_filter_var = tk.StringVar(value="全部球種")
        self.outcome_filter_var = tk.StringVar(value="全部狀態")

        self.title("歷史紀錄 — 分析結果 vs 實際賽果對照")
        self.geometry("1120x700")
        self.minsize(920, 560)
        self.configure(fg_color=c["bg_main"])
        self.transient(master)

        self.grid_columnconfigure(0, weight=1)
        self.grid_rowconfigure(3, weight=1)

        self._build_header()
        self._build_kpi_bar()
        self._build_toolbar()
        self._build_list_area()
        self._refresh_view()

    def _build_header(self) -> None:
        c = config.COLORS
        hdr = ctk.CTkFrame(self, fg_color=c["bg_panel"], corner_radius=0)
        hdr.grid(row=0, column=0, sticky="ew")
        hdr.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            hdr,
            text="歷史分析紀錄與實際結果對獎",
            font=ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).grid(row=0, column=0, sticky="w", padx=18, pady=(12, 2))

        self.lbl_sync_status = ctk.CTkLabel(
            hdr,
            text="提示：點擊「即時計算並存檔」即可建立紀錄；點「同步最新賽果」可自動抓取 ESPN 最終比分判定過盤／未過盤。",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_muted"],
            anchor="w",
        )
        self.lbl_sync_status.grid(row=1, column=0, sticky="w", padx=18, pady=(0, 10))

    def _build_kpi_bar(self) -> None:
        c = config.COLORS
        kpi = ctk.CTkFrame(self, fg_color="transparent")
        kpi.grid(row=1, column=0, sticky="ew", padx=14, pady=(10, 6))
        kpi.grid_columnconfigure((0, 1, 2, 3), weight=1)

        self.kpi_total = self._make_kpi_box(kpi, 0, "紀錄總數（已結算 / 待開獎）")
        self.kpi_spread = self._make_kpi_box(kpi, 1, "讓分／讓球盤戰績（勝率）")
        self.kpi_roi = self._make_kpi_box(kpi, 2, "模擬 1 單位均注損益 / ROI")
        self.kpi_total_ou = self._make_kpi_box(kpi, 3, "大小分／大小球戰績（勝率）")

    def _make_kpi_box(self, parent: ctk.CTkFrame, col: int, title: str) -> tuple[ctk.CTkLabel, ctk.CTkLabel]:
        c = config.COLORS
        box = ctk.CTkFrame(parent, fg_color=c["bg_card"], corner_radius=8, border_width=1, border_color=c["border"])
        box.grid(row=0, column=col, sticky="nsew", padx=(0 if col == 0 else 5, 0 if col == 3 else 5))
        ctk.CTkLabel(
            box, text=title, font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"), text_color=c["text_muted"]
        ).pack(anchor="w", padx=12, pady=(8, 2))
        val = ctk.CTkLabel(
            box, text="--", font=ctk.CTkFont(family=FONT_FAMILY, size=18, weight="bold"), text_color=c["accent_yellow"]
        )
        val.pack(anchor="w", padx=12)
        sub = ctk.CTkLabel(
            box, text="--", font=ctk.CTkFont(family=FONT_FAMILY, size=11), text_color=c["text_secondary"]
        )
        sub.pack(anchor="w", padx=12, pady=(0, 8))
        return val, sub

    def _build_toolbar(self) -> None:
        c = config.COLORS
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.grid(row=2, column=0, sticky="ew", padx=14, pady=(4, 6))

        ctk.CTkSegmentedButton(
            bar,
            values=["全部球種", "NBA", "足球四大聯賽"],
            variable=self.sport_filter_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            selected_color="#A16207",
            selected_hover_color="#854D0E",
            unselected_color=c["bg_card"],
            text_color=c["text_primary"],
            command=lambda _v: self._refresh_view(),
        ).pack(side="left")

        ctk.CTkSegmentedButton(
            bar,
            values=["全部狀態", "已結算", "待開獎"],
            variable=self.outcome_filter_var,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            selected_color="#A16207",
            selected_hover_color="#854D0E",
            unselected_color=c["bg_card"],
            text_color=c["text_primary"],
            command=lambda _v: self._refresh_view(),
        ).pack(side="left", padx=(10, 0))

        ctk.CTkButton(
            bar,
            text="📤 匯出 CSV",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            width=105,
            height=32,
            command=self._export_csv,
        ).pack(side="right")

        self.btn_sync = ctk.CTkButton(
            bar,
            text="🔄 同步最新賽果（自動對獎）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            width=200,
            height=32,
            command=self._start_sync_results,
        )
        self.btn_sync.pack(side="right", padx=(0, 8))

    def _build_list_area(self) -> None:
        c = config.COLORS
        self.scroll = ctk.CTkScrollableFrame(
            self,
            fg_color=c["bg_panel"],
            corner_radius=10,
            border_width=1,
            border_color=c["border"],
        )
        self.scroll.grid(row=3, column=0, sticky="nsew", padx=14, pady=(0, 14))
        self.scroll.grid_columnconfigure(0, weight=1)

    def _current_sport_key(self) -> str | None:
        val = self.sport_filter_var.get()
        if val == "NBA":
            return "nba"
        if val == "足球四大聯賽":
            return "soccer"
        return None

    def _current_outcome_key(self) -> str | None:
        val = self.outcome_filter_var.get()
        if val == "已結算":
            return "settled"
        if val == "待開獎":
            return "pending"
        return None

    def _refresh_view(self) -> None:
        c = config.COLORS
        sport_key = self._current_sport_key()
        outcome_key = self._current_outcome_key()

        stats = self.db.get_analysis_stats(sport=sport_key)
        self.kpi_total[0].configure(text=f"{stats['total']} 筆")
        self.kpi_total[1].configure(text=f"已結算 {stats['settled']} 筆 ｜ 待開獎 {stats['pending']} 筆")

        wr_txt = f"{stats['spread_win_rate']:.1f}%" if stats["spread_win_rate"] is not None else "--"
        self.kpi_spread[0].configure(
            text=f"{stats['spread_wins']}勝 {stats['spread_losses']}負 {stats['spread_pushes']}走",
            text_color=c["positive_green"] if (stats["spread_win_rate"] or 0) >= 52 else c["accent_yellow"],
        )
        self.kpi_spread[1].configure(text=f"過盤勝率：{wr_txt}")

        prof = stats["profit_units"]
        roi_txt = f"{stats['roi_pct']:+.1f}%" if stats["roi_pct"] is not None else "--"
        self.kpi_roi[0].configure(
            text=f"{prof:+.2f} U",
            text_color=c["positive_green"] if prof > 0 else (c["negative_red"] if prof < 0 else c["text_primary"]),
        )
        self.kpi_roi[1].configure(text=f"均注報酬率 ROI：{roi_txt}")

        twr_txt = f"{stats['total_win_rate']:.1f}%" if stats["total_win_rate"] is not None else "--"
        self.kpi_total_ou[0].configure(
            text=f"{stats['total_wins']}勝 {stats['total_losses']}負 {stats['total_pushes']}走",
            text_color=c["positive_green"] if (stats["total_win_rate"] or 0) >= 52 else c["text_primary"],
        )
        self.kpi_total_ou[1].configure(text=f"大小命中率：{twr_txt}")

        for child in self.scroll.winfo_children():
            child.destroy()

        logs = self.db.get_analysis_logs(sport=sport_key, outcome_filter=outcome_key, limit=150)
        if not logs:
            ctk.CTkLabel(
                self.scroll,
                text="目前尚無符合條件的歷史分析紀錄。\n在主畫面選擇比賽並點擊「即時計算並存檔」即可建立紀錄！",
                font=ctk.CTkFont(family=FONT_FAMILY, size=13),
                text_color=c["text_muted"],
                justify="center",
            ).grid(row=0, column=0, pady=40)
            return

        for idx, item in enumerate(logs):
            self._render_log_card(idx, item)

    def _render_log_card(self, idx: int, item: dict[str, Any]) -> None:
        c = config.COLORS
        out = str(item.get("spread_outcome") or "pending").lower()
        border_col = {
            "win": c["positive_green"],
            "loss": c["negative_red"],
            "push": c["warning_amber"],
        }.get(out, c["border"])

        card = ctk.CTkFrame(
            self.scroll,
            fg_color=c["bg_card"],
            corner_radius=8,
            border_width=1,
            border_color=border_col,
        )
        card.grid(row=idx, column=0, sticky="ew", padx=6, pady=5)
        card.grid_columnconfigure(0, weight=3)
        card.grid_columnconfigure(1, weight=2)
        card.grid_columnconfigure(2, weight=0)

        # 左欄：分析結果
        left = ctk.CTkFrame(card, fg_color="transparent")
        left.grid(row=0, column=0, sticky="nsew", padx=12, pady=8)

        league_name = str(item.get("league_name") or ("足球" if item.get("sport") == "soccer" else "NBA"))
        created = str(item.get("created_at") or "")
        matchup = str(item.get("matchup") or "")
        side_label = str(item.get("evaluated_side_label") or f"讓分 {float(item.get('market_spread') or 0):+.1f}")
        odds = float(item.get("decimal_odds") or config.DEFAULT_DECIMAL_ODDS)
        ev = float(item.get("ev_percent") or 0.0)
        edge = float(item.get("edge") or 0.0)
        pred_m = float(item.get("predicted_margin") or 0.0)
        unit = "球" if item.get("sport") == "soccer" else "分"

        ctk.CTkLabel(
            left,
            text=f"[{league_name}] {matchup}   ｜   分析時間：{created}",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["accent_yellow"],
            anchor="w",
        ).pack(anchor="w")

        ctk.CTkLabel(
            left,
            text=f"分析建議：{side_label}  ｜  賠率 {odds:.2f}  ｜  預測差 {pred_m:+.2f}{unit}  ｜  Edge {edge:+.2f}{unit}  ｜  EV {ev:+.2f}%",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_primary"],
            anchor="w",
        ).pack(anchor="w", pady=(3, 0))

        tot_lbl = str(item.get("total_side_label") or "")
        if tot_lbl and item.get("market_total") is not None:
            pt = item.get("predicted_total")
            pt_txt = f"預測 {pt:.1f} vs " if pt is not None else ""
            ctk.CTkLabel(
                left,
                text=f"大小預測：{pt_txt}盤口 {float(item['market_total']):g} → {tot_lbl}",
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                text_color=c["text_secondary"],
                anchor="w",
            ).pack(anchor="w", pady=(2, 0))

        # 中欄：實際結果與判定
        mid = ctk.CTkFrame(card, fg_color=c["bg_panel"], corner_radius=6)
        mid.grid(row=0, column=1, sticky="nsew", padx=8, pady=8)

        badge_map = {
            "win": ("✓ 過盤 (WIN)", c["positive_green"], "#121212"),
            "loss": ("✗ 未過盤 (LOSS)", c["negative_red"], "#FFFFFF"),
            "push": ("— 走水 (PUSH)", c["warning_amber"], "#121212"),
            "pending": ("⏳ 待開獎 / 未完賽", c["button_secondary"], c["text_secondary"]),
        }
        b_text, b_bg, b_fg = badge_map.get(out, badge_map["pending"])

        ctk.CTkLabel(
            mid,
            text=f"  {b_text}  ",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=b_bg,
            text_color=b_fg,
            corner_radius=5,
        ).pack(anchor="w", padx=10, pady=(8, 4))

        ah = item.get("actual_home_score")
        aa = item.get("actual_away_score")
        if ah is not None and aa is not None:
            actual_diff = int(ah) - int(aa)
            actual_tot = int(ah) + int(aa)
            score_txt = f"實際比分：主 {ah} : 客 {aa}（主勝差 {actual_diff:+d}｜總分 {actual_tot}）"
            tot_out = str(item.get("total_outcome") or "").lower()
            tot_badge = {"win": "大小✓過", "loss": "大小✗倒", "push": "大小—走"}.get(tot_out, "")
            if tot_badge:
                score_txt += f"  [{tot_badge}]"
            ctk.CTkLabel(
                mid,
                text=score_txt,
                font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
                text_color=c["text_primary"],
                anchor="w",
            ).pack(anchor="w", padx=10, pady=(0, 8))
        else:
            ctk.CTkLabel(
                mid,
                text="實際比分：尚未完賽或尚未同步（可按上方「同步最新賽果」）",
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                text_color=c["text_muted"],
                anchor="w",
            ).pack(anchor="w", padx=10, pady=(0, 8))

        # 右欄：操作按鈕
        right = ctk.CTkFrame(card, fg_color="transparent")
        right.grid(row=0, column=2, sticky="ns", padx=(4, 10), pady=8)

        ctk.CTkButton(
            right,
            text="複製",
            width=66,
            height=26,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            command=lambda rec=item: self._copy_record(rec),
        ).pack(pady=(0, 4))

        ctk.CTkButton(
            right,
            text="補賽果",
            width=66,
            height=26,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            command=lambda rec=item: self._open_manual_settle(rec),
        ).pack(pady=(0, 4))

        ctk.CTkButton(
            right,
            text="刪除",
            width=66,
            height=24,
            font=ctk.CTkFont(family=FONT_FAMILY, size=11),
            fg_color="#3B1D1D",
            hover_color="#5C2525",
            text_color="#FCA5A5",
            command=lambda lid=int(item["id"]): self._delete_record(lid),
        ).pack()

    # ------------------------------------------------------------------
    # 自動對獎 / 手動補賽果 / 複製 / 匯出
    # ------------------------------------------------------------------
    def _start_sync_results(self) -> None:
        if self._is_syncing:
            return
        pending = self.db.get_analysis_logs(outcome_filter="pending", limit=100)
        if not pending:
            self.lbl_sync_status.configure(text="所有歷史紀錄皆已結算，無待開獎場次。", text_color=config.COLORS["positive_green"])
            return

        self._is_syncing = True
        self.btn_sync.configure(state="disabled", text="正在向 ESPN 查詢賽果...")
        self.lbl_sync_status.configure(
            text=f"正在向 ESPN 查詢 {len(pending)} 筆待開獎紀錄的最新比分...",
            text_color=config.COLORS["accent_yellow"],
        )

        def _worker() -> None:
            settled = 0
            checked = 0
            # 同 game_id 只查一次 ESPN
            cache: dict[tuple[str, str, str], tuple[int, int, str] | None] = {}
            for rec in pending:
                gid = str(rec.get("game_id") or "")
                sport = str(rec.get("sport") or "nba")
                slug = str(rec.get("league_slug") or "nba")
                if not gid or gid.startswith("DEMO_"):
                    continue
                checked += 1
                key = (sport, slug, gid)
                if key not in cache:
                    cache[key] = self.soccer_fetcher.fetch_event_final_score(
                        sport=sport,
                        league_slug=slug,
                        game_id=gid,
                    )
                res = cache[key]
                if res is not None:
                    h_sc, a_sc, st_zh = res
                    if self.db.settle_analysis_log(
                        int(rec["id"]),
                        actual_home_score=h_sc,
                        actual_away_score=a_sc,
                        actual_status=st_zh,
                    ):
                        settled += 1
            self._sync_queue.put((checked, settled, "完成"))

        threading.Thread(target=_worker, daemon=True).start()
        self.after(120, self._poll_sync_queue)

    def _poll_sync_queue(self) -> None:
        try:
            checked, settled, _ = self._sync_queue.get_nowait()
        except queue.Empty:
            if self._is_syncing and self.winfo_exists():
                self.after(120, self._poll_sync_queue)
            return

        self._is_syncing = False
        if not self.winfo_exists():
            return
        self.btn_sync.configure(state="normal", text="🔄 同步最新賽果（自動對獎）")
        self.lbl_sync_status.configure(
            text=f"自動對獎完成：共查詢 {checked} 筆，本次新結算 {settled} 筆！（未完賽場次將保留待開獎）",
            text_color=config.COLORS["positive_green"] if settled > 0 else config.COLORS["text_secondary"],
        )
        self._refresh_view()

    def _open_manual_settle(self, rec: dict[str, Any]) -> None:
        c = config.COLORS
        dlg = ctk.CTkToplevel(self)
        dlg.title("手動輸入實際賽果")
        dlg.geometry("380x240")
        dlg.configure(fg_color=c["bg_main"])
        dlg.transient(self)
        dlg.grab_set()

        ctk.CTkLabel(
            dlg,
            text=f"補登賽果：{rec.get('matchup', '')}",
            font=ctk.CTkFont(family=FONT_FAMILY, size=14, weight="bold"),
            text_color=c["accent_yellow"],
        ).pack(anchor="w", padx=18, pady=(14, 6))

        grid = ctk.CTkFrame(dlg, fg_color="transparent")
        grid.pack(fill="x", padx=18, pady=8)
        grid.grid_columnconfigure((0, 1), weight=1)

        ctk.CTkLabel(grid, text="主隊最終得分：", font=ctk.CTkFont(family=FONT_FAMILY, size=12)).grid(row=0, column=0, sticky="w")
        ent_h = ctk.CTkEntry(grid, fg_color=c["bg_input"], border_color=c["border"])
        ent_h.grid(row=1, column=0, sticky="ew", padx=(0, 6), pady=4)
        if rec.get("actual_home_score") is not None:
            ent_h.insert(0, str(rec["actual_home_score"]))

        ctk.CTkLabel(grid, text="客隊最終得分：", font=ctk.CTkFont(family=FONT_FAMILY, size=12)).grid(row=0, column=1, sticky="w")
        ent_a = ctk.CTkEntry(grid, fg_color=c["bg_input"], border_color=c["border"])
        ent_a.grid(row=1, column=1, sticky="ew", padx=(6, 0), pady=4)
        if rec.get("actual_away_score") is not None:
            ent_a.insert(0, str(rec["actual_away_score"]))

        err_lbl = ctk.CTkLabel(dlg, text="", font=ctk.CTkFont(family=FONT_FAMILY, size=11), text_color=c["negative_red"])
        err_lbl.pack(anchor="w", padx=18)

        def _save() -> None:
            try:
                h_sc = int(ent_h.get().strip())
                a_sc = int(ent_a.get().strip())
                if h_sc < 0 or a_sc < 0:
                    raise ValueError("分數不可為負數")
            except ValueError:
                err_lbl.configure(text="請輸入有效非負整數比分（例如主 118、客 109）")
                return
            self.db.settle_analysis_log(
                int(rec["id"]),
                actual_home_score=h_sc,
                actual_away_score=a_sc,
                actual_status="手動結算",
            )
            dlg.destroy()
            self._refresh_view()

        btn_row = ctk.CTkFrame(dlg, fg_color="transparent")
        btn_row.pack(fill="x", padx=18, pady=(8, 12))
        ctk.CTkButton(
            btn_row,
            text="儲存並結算",
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            command=_save,
        ).pack(side="left")
        ctk.CTkButton(
            btn_row,
            text="取消",
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            command=dlg.destroy,
        ).pack(side="left", padx=(8, 0))

    def _copy_record(self, rec: dict[str, Any]) -> None:
        base = str(rec.get("copy_summary") or "").strip()
        if not base:
            league = rec.get("league_name") or "NBA"
            base = (
                f"【{league} 歷史紀錄】{rec.get('matchup', '')}（{rec.get('created_at', '')}）\n"
                f"分析建議：{rec.get('evaluated_side_label') or rec.get('recommendation')} ｜ "
                f"賠率 {float(rec.get('decimal_odds') or 0):.2f} ｜ EV {float(rec.get('ev_percent') or 0):+.2f}%"
            )
        ah = rec.get("actual_home_score")
        aa = rec.get("actual_away_score")
        out_map = {"win": "過盤 ✓", "loss": "未過盤 ✗", "push": "走水 —", "pending": "待開獎"}
        out_zh = out_map.get(str(rec.get("spread_outcome") or "pending").lower(), "待開獎")
        if ah is not None and aa is not None:
            base += f"\n▶ 實際賽果：主 {ah} : 客 {aa}（判定：{out_zh}）"
        else:
            base += f"\n▶ 實際賽果：{out_zh}"

        if self.on_copy_text:
            self.on_copy_text(base)
        else:
            self.clipboard_clear()
            self.clipboard_append(base)
            self.update()
        self.lbl_sync_status.configure(
            text=f"✓ 已複製紀錄「{rec.get('matchup', '')}」到剪貼簿！",
            text_color=config.COLORS["positive_green"],
        )

    def _delete_record(self, log_id: int) -> None:
        if messagebox.askyesno("刪除確認", "確定要刪除此筆歷史分析紀錄嗎？", parent=self):
            self.db.delete_analysis_log(log_id)
            self._refresh_view()

    def _export_csv(self) -> None:
        logs = self.db.get_analysis_logs(
            sport=self._current_sport_key(),
            outcome_filter=self._current_outcome_key(),
            limit=1000,
        )
        if not logs:
            messagebox.showinfo("匯出 CSV", "目前沒有可匯出的歷史紀錄。", parent=self)
            return
        path = filedialog.asksaveasfilename(
            parent=self,
            title="匯出歷史紀錄 CSV",
            defaultextension=".csv",
            filetypes=[("CSV 檔案", "*.csv")],
            initialfile="sports_analysis_history.csv",
        )
        if not path:
            return
        cols = [
            "created_at", "league_name", "matchup", "evaluated_side_label",
            "market_spread", "decimal_odds", "predicted_margin", "edge", "ev_percent",
            "kelly_fraction_pct", "market_total", "predicted_total", "total_side_label",
            "actual_home_score", "actual_away_score", "spread_outcome", "total_outcome",
            "recommendation",
        ]
        headers = [
            "分析時間", "聯賽", "對戰", "建議方向",
            "盤口讓分", "小數賠率", "模型預測差", "Edge", "EV%",
            "1/4凱利%", "盤口大小", "預測總分", "大小建議",
            "實際主隊得分", "實際客隊得分", "讓分結果", "大小結果",
            "綜合結論",
        ]
        try:
            with open(path, "w", newline="", encoding="utf-8-sig") as f:
                writer = csv.writer(f)
                writer.writerow(headers)
                for row in logs:
                    writer.writerow([row.get(k, "") for k in cols])
            self.lbl_sync_status.configure(
                text=f"✓ 已成功匯出 {len(logs)} 筆歷史紀錄至：{path}",
                text_color=config.COLORS["positive_green"],
            )
        except OSError as exc:
            messagebox.showerror("匯出失敗", f"無法寫入檔案：\n{exc}", parent=self)
