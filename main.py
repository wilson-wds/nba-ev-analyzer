"""NBA 賽前情報抓取與運彩分析桌面版進入點（含一機一碼授權閘門）。"""

from __future__ import annotations

import logging
import sys
from tkinter import messagebox

import config
from database import DatabaseManager
from license_manager import load_saved_license_status
from scrapers.nba_fetcher import NBAFetcher
from ui.app_window import NBAAnalyzerApp
from ui.license_dialog import LicenseActivationWindow


def setup_logging() -> None:
    """設定檔案與終端機日誌，方便打包成 .exe 後排查問題。"""
    handlers: list[logging.Handler] = []
    try:
        config.LOG_PATH.parent.mkdir(parents=True, exist_ok=True)
        handlers.append(logging.FileHandler(config.LOG_PATH, encoding="utf-8"))
    except OSError:
        pass

    if sys.stderr is not None:
        handlers.append(logging.StreamHandler(sys.stderr))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        handlers=handlers or None,
    )


def _install_global_excepthook() -> None:
    """攔截未處理例外，寫入 log 並提示使用者，避免靜默閃退。"""
    def _hook(exc_type, exc_value, exc_tb):  # type: ignore[no-untyped-def]
        logging.critical("未處理的全域例外", exc_info=(exc_type, exc_value, exc_tb))
        try:
            messagebox.showerror(
                config.APP_TITLE,
                f"程式發生未預期錯誤，詳細記錄已寫入：\n{config.LOG_PATH}\n\n錯誤訊息：{exc_value}",
            )
        except Exception:
            pass

    sys.excepthook = _hook


def main() -> None:
    setup_logging()
    _install_global_excepthook()

    db = DatabaseManager()

    # 啟動時讀取本機授權狀態，但不再阻擋進入主介面：
    # 未開通者直接進入「體驗模式」（可免費瀏覽賽事列表＋1場示範，點擊詳細資料再彈出開通視窗）
    lic_status = load_saved_license_status(db, check_network_time=True)

    fetcher = NBAFetcher(db=db)
    app = NBAAnalyzerApp(
        db=db,
        fetcher=fetcher,
        auto_fetch_on_start=True,
        license_status=lic_status,
    )
    app.mainloop()


if __name__ == "__main__":
    main()
