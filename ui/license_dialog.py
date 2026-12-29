"""桌面版【一機一碼】軟體授權啟用與續約視窗（高對比深黑亮黃風格）。"""

from __future__ import annotations

import tkinter as tk
from typing import Callable

import customtkinter as ctk

import config
from database import DatabaseManager
from license_manager import LicenseStatus, activate_and_save_license

FONT_FAMILY = "Microsoft JhengHei UI"


class LicenseActivationWindow(ctk.CTk):
    """啟動前授權閘門視窗：未通過一機一碼驗章前，主程式不予開啟。"""

    def __init__(
        self,
        *,
        db: DatabaseManager,
        initial_status: LicenseStatus,
    ) -> None:
        super().__init__()
        ctk.set_appearance_mode("dark")
        ctk.set_default_color_theme("dark-blue")

        self.db = db
        self.initial_status = initial_status
        self.activated_status: LicenseStatus | None = None

        self.title(f"{config.APP_TITLE} — 軟體授權啟用")
        self.geometry("620x500")
        self.resizable(False, False)
        self.configure(fg_color=config.COLORS["bg_main"])

        self._build_ui()

    def _build_ui(self) -> None:
        c = config.COLORS

        hdr = ctk.CTkFrame(self, fg_color=c["bg_panel"], corner_radius=0, border_width=1, border_color=c["border"])
        hdr.pack(fill="x")
        ctk.CTkLabel(
            hdr,
            text="NBA 運彩分析儀 — 一機一碼授權啟用",
            font=ctk.CTkFont(family=FONT_FAMILY, size=20, weight="bold"),
            text_color=c["accent_yellow"],
        ).pack(anchor="w", padx=22, pady=(16, 4))
        ctk.CTkLabel(
            hdr,
            text="本軟體採一機一碼防偽憑證保護，請先複製下方裝置碼傳給賣家取得授權憑證。",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
        ).pack(anchor="w", padx=22, pady=(0, 14))

        body = ctk.CTkFrame(self, fg_color="transparent")
        body.pack(fill="both", expand=True, padx=22, pady=16)

        # 步驟 1：本機裝置識別碼
        ctk.CTkLabel(
            body,
            text="步驟 1：複製你的專屬裝置識別碼（傳給賣家開通期限）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["text_primary"],
        ).pack(anchor="w", pady=(0, 6))

        code_box = ctk.CTkFrame(body, fg_color=c["bg_card"], corner_radius=10, border_width=1, border_color=c["accent_yellow"])
        code_box.pack(fill="x", pady=(0, 14))
        code_box.grid_columnconfigure(0, weight=1)

        ctk.CTkLabel(
            code_box,
            text=self.initial_status.machine_code,
            font=ctk.CTkFont(family="Consolas", size=22, weight="bold"),
            text_color=c["accent_yellow"],
        ).grid(row=0, column=0, sticky="w", padx=16, pady=12)

        ctk.CTkButton(
            code_box,
            text="一鍵複製裝置碼",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            height=36,
            width=140,
            command=self._copy_machine_code,
        ).grid(row=0, column=1, padx=14, pady=10)

        # 步驟 2：輸入授權憑證
        ctk.CTkLabel(
            body,
            text="步驟 2：貼上賣家簽發的授權憑證（NBA1.開頭）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            text_color=c["text_primary"],
        ).pack(anchor="w", pady=(0, 6))

        self.txt_token = ctk.CTkTextbox(
            body,
            height=96,
            fg_color=c["bg_input"],
            text_color=c["text_primary"],
            border_width=1,
            border_color=c["border"],
            font=ctk.CTkFont(family="Consolas", size=12),
            wrap="char",
        )
        self.txt_token.pack(fill="x", pady=(0, 10))

        # 狀態訊息提示
        self.lbl_msg = ctk.CTkLabel(
            body,
            text=self.initial_status.reason,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["warning_amber"] if "尚未輸入" in self.initial_status.reason else c["negative_red"],
            wraplength=560,
            justify="left",
            anchor="w",
        )
        self.lbl_msg.pack(fill="x", pady=(0, 12))

        # 底部操作按鈕
        btn_row = ctk.CTkFrame(body, fg_color="transparent")
        btn_row.pack(fill="x")

        ctk.CTkButton(
            btn_row,
            text="立即啟用授權",
            font=ctk.CTkFont(family=FONT_FAMILY, size=15, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            height=42,
            width=190,
            command=self._handle_activate,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="貼上剪貼簿憑證",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            height=42,
            width=145,
            command=self._paste_token,
        ).pack(side="left", padx=(10, 0))

        ctk.CTkButton(
            btn_row,
            text="離開",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            fg_color="#262626",
            hover_color="#3A3A3A",
            text_color=c["text_muted"],
            height=42,
            width=80,
            command=self.destroy,
        ).pack(side="right")

    def _copy_machine_code(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.initial_status.machine_code)
        self.update()
        self.lbl_msg.configure(
            text=f"✓ 已複製裝置識別碼 {self.initial_status.machine_code}，請貼給賣家索取授權憑證！",
            text_color=config.COLORS["positive_green"],
        )

    def _paste_token(self) -> None:
        try:
            clip = self.clipboard_get().strip()
            self.txt_token.delete("1.0", "end")
            self.txt_token.insert("1.0", clip)
        except tk.TclError:
            pass

    def _handle_activate(self) -> None:
        raw_token = self.txt_token.get("1.0", "end").strip()
        status = activate_and_save_license(self.db, raw_token)
        if status.valid:
            self.activated_status = status
            self.destroy()
        else:
            self.lbl_msg.configure(text=f"✗ {status.reason}", text_color=config.COLORS["negative_red"])


class LicenseInfoDialog(ctk.CTkToplevel):
    """主畫面內隨時可呼出的「開通完整版 / 輸入授權碼」彈窗。"""

    def __init__(
        self,
        parent: ctk.CTk,
        *,
        db: DatabaseManager,
        current_status: LicenseStatus,
        on_updated: Callable[[LicenseStatus], None],
        prompt_reason: str = "",
    ) -> None:
        super().__init__(parent)
        c = config.COLORS
        self.db = db
        self.current_status = current_status
        self.on_updated = on_updated

        is_pro = bool(current_status.valid)
        self.title("授權狀態與續約管理" if is_pro else "開通完整版 — 輸入授權碼解鎖")
        self.geometry("580x540")
        self.resizable(False, False)
        self.configure(fg_color=c["bg_main"])
        self.transient(parent)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text="已開通完整版 — 授權狀態與續約" if is_pro else "🔒 開通完整版（輸入授權碼立即解鎖）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=17, weight="bold"),
            text_color=c["positive_green"] if is_pro else c["accent_yellow"],
        ).pack(anchor="w", padx=20, pady=(16, 4))

        sub_msg = prompt_reason or (
            "目前為完整版授權，所有進階數據與功能皆已解鎖。"
            if is_pro
            else "體驗模式可免費瀏覽當日賽程與 1 場完整示範；輸入開通碼即可立即解鎖全場次進階分析！"
        )
        ctk.CTkLabel(
            self,
            text=sub_msg,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_secondary"],
            wraplength=535,
            justify="left",
            anchor="w",
        ).pack(anchor="w", padx=20, pady=(0, 10))

        # 完整版解鎖功能說明卡片
        if not is_pro:
            perk_card = ctk.CTkFrame(self, fg_color="#1B1910", corner_radius=8, border_width=1, border_color=c["accent_yellow"])
            perk_card.pack(fill="x", padx=20, pady=(0, 10))
            ctk.CTkLabel(
                perk_card,
                text=(
                    "★ 完整版解鎖內容：\n"
                    "• 當日 NBA ＋ 歐洲足球四大聯賽全場次模型分差、勝率與統計 EV%\n"
                    "• 球隊 vs 球隊四要素（eFG% / TOV% / ORB% / FTr）、近 5/10 場效率與傷兵權重\n"
                    "• 多莊家盤口對照、歷史過盤／大小分趨勢追蹤與一鍵匯出 A4 單頁情報表"
                ),
                font=ctk.CTkFont(family=FONT_FAMILY, size=11),
                text_color=c["text_primary"],
                justify="left",
                anchor="w",
            ).pack(fill="x", padx=12, pady=8)

        info_card = ctk.CTkFrame(self, fg_color=c["bg_card"], corner_radius=8, border_width=1, border_color=c["border"])
        info_card.pack(fill="x", padx=20, pady=(0, 10))

        note_line = f"授權備註：{current_status.note}\n" if current_status.note else ""
        status_label = current_status.summary_badge() if is_pro else "體驗模式（尚未開通）"
        info_text = (
            f"本機裝置識別碼：{current_status.machine_code}\n"
            f"目前狀態：{status_label}" + (f"（{current_status.time_source}）" if current_status.time_source else "") + "\n"
            + (f"有效期限：{current_status.expires_at_tw or '--'}\n" if is_pro else "聯絡作者取得開通碼：請複製上方裝置識別碼私訊作者（Threads / LINE）開通。\n")
            + note_line
        ).strip()
        ctk.CTkLabel(
            info_card,
            text=info_text,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_primary"],
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=14, pady=(10, 6))

        ctk.CTkButton(
            info_card,
            text="一鍵複製本機裝置碼（提供給作者開通）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["accent_yellow"],
            height=30,
            command=self._copy_code,
        ).pack(anchor="w", padx=14, pady=(0, 10))

        ctk.CTkLabel(
            self,
            text="輸入授權碼 / 開通碼（NBA1.開頭）：",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
        ).pack(anchor="w", padx=20, pady=(0, 4))

        self.txt_new = ctk.CTkTextbox(
            self,
            height=68,
            fg_color=c["bg_input"],
            text_color=c["text_primary"],
            border_width=1,
            border_color=c["border"],
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="char",
        )
        self.txt_new.pack(fill="x", padx=20, pady=(0, 6))

        self.lbl_feedback = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_feedback.pack(fill="x", padx=20, pady=(0, 8))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=20)
        ctk.CTkButton(
            btn_row,
            text="驗證開通" if not is_pro else "驗證並更新授權",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            command=self._apply_new_token,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="稍後再說" if not is_pro else "關閉",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["text_primary"],
            command=self.destroy,
        ).pack(side="right")

    def _copy_code(self) -> None:
        self.clipboard_clear()
        self.clipboard_append(self.current_status.machine_code)
        self.update()
        self.lbl_feedback.configure(text="✓ 已複製裝置識別碼！", text_color=config.COLORS["positive_green"])

    def _apply_new_token(self) -> None:
        token = self.txt_new.get("1.0", "end").strip()
        new_status = activate_and_save_license(self.db, token)
        if new_status.valid:
            self.on_updated(new_status)
            self.destroy()
        else:
            self.lbl_feedback.configure(text=f"✗ {new_status.reason}", text_color=config.COLORS["negative_red"])
