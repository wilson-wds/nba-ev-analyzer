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
    """主畫面內開啟的授權狀態檢視與續約更換憑證視窗。"""

    def __init__(
        self,
        parent: ctk.CTk,
        *,
        db: DatabaseManager,
        current_status: LicenseStatus,
        on_updated: Callable[[LicenseStatus], None],
    ) -> None:
        super().__init__(parent)
        c = config.COLORS
        self.db = db
        self.current_status = current_status
        self.on_updated = on_updated

        self.title("授權狀態與續約管理")
        self.geometry("560x420")
        self.resizable(False, False)
        self.configure(fg_color=c["bg_main"])
        self.transient(parent)
        self.grab_set()

        ctk.CTkLabel(
            self,
            text="一機一碼授權狀態與續約",
            font=ctk.CTkFont(family=FONT_FAMILY, size=17, weight="bold"),
            text_color=c["accent_yellow"],
        ).pack(anchor="w", padx=20, pady=(16, 8))

        info_card = ctk.CTkFrame(self, fg_color=c["bg_card"], corner_radius=8, border_width=1, border_color=c["border"])
        info_card.pack(fill="x", padx=20, pady=(0, 12))

        note_line = f"買家備註：{current_status.note}\n" if current_status.note else ""
        info_text = (
            f"本機裝置識別碼：{current_status.machine_code}\n"
            f"目前授權狀態：{current_status.summary_badge()}（{current_status.time_source or '已驗證'}）\n"
            f"有效期限：{current_status.expires_at_tw or '--'}\n"
            f"{note_line}".strip()
        )
        ctk.CTkLabel(
            info_card,
            text=info_text,
            font=ctk.CTkFont(family=FONT_FAMILY, size=12),
            text_color=c["text_primary"],
            justify="left",
            anchor="w",
        ).pack(fill="x", padx=14, pady=10)

        ctk.CTkButton(
            info_card,
            text="複製本機裝置碼（續約時提供給賣家）",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            fg_color=c["button_secondary"],
            hover_color=c["button_secondary_hover"],
            text_color=c["accent_yellow"],
            height=30,
            command=self._copy_code,
        ).pack(anchor="w", padx=14, pady=(0, 10))

        ctk.CTkLabel(
            self,
            text="更換／輸入續約新憑證（NBA1.開頭）：",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
        ).pack(anchor="w", padx=20, pady=(0, 4))

        self.txt_new = ctk.CTkTextbox(
            self,
            height=74,
            fg_color=c["bg_input"],
            text_color=c["text_primary"],
            border_width=1,
            border_color=c["border"],
            font=ctk.CTkFont(family="Consolas", size=11),
            wrap="char",
        )
        self.txt_new.pack(fill="x", padx=20, pady=(0, 8))

        self.lbl_feedback = ctk.CTkLabel(
            self,
            text="",
            font=ctk.CTkFont(family=FONT_FAMILY, size=12, weight="bold"),
            text_color=c["text_secondary"],
            anchor="w",
        )
        self.lbl_feedback.pack(fill="x", padx=20, pady=(0, 10))

        btn_row = ctk.CTkFrame(self, fg_color="transparent")
        btn_row.pack(fill="x", padx=20)
        ctk.CTkButton(
            btn_row,
            text="驗證並更新授權",
            font=ctk.CTkFont(family=FONT_FAMILY, size=13, weight="bold"),
            fg_color=c["accent_yellow"],
            hover_color=c["accent_yellow_hover"],
            text_color=c["text_on_yellow"],
            command=self._apply_new_token,
        ).pack(side="left")

        ctk.CTkButton(
            btn_row,
            text="關閉",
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
