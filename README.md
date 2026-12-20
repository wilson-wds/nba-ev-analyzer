# NBA & 足球四大聯賽 運彩多莊家期望值（EV）分析儀 v2.5

整合 **Windows 桌面版（CustomTkinter `.exe`）** 與 **手機版 PWA（GitHub Pages / FastAPI）** 的 NBA ＋ 歐洲足球四大聯賽（英超／西甲／德甲／義甲）賽前情報與運彩期望值分析工具。

## 核心功能
- **NBA ＋ 足球四大聯賽即時比分與盤口**：支援 NBA 與歐洲足球四大聯賽（英超、西甲、德甲、義甲）即時比分、積分／戰績對比、各節分數與 60 秒背景自動刷新。
- **NBA 全因子 ＋ 足球泊松進球模型**：
  - NBA：納入場均淨勝分、近 10 場、主客分化、連勝動能、B2B、4 天 3 戰、休兵差、丹佛高海拔、傷兵扣分與多莊家比價。
  - 足球四大聯賽：採雙變量泊松（Poisson）＋ Dixon-Coles 低比分修正，輸出預期進球、1X2 勝平負機率、雙方進球（BTTS）、亞洲讓球盤（含走水／四分之一盤）與大小球 EV%。
- **一鍵複製建議投注文字**：分析結果區提供「複製建議投注文字」按鈕與可滑鼠反白選取的摘要框，一鍵貼到 LINE / Discord / 筆記。
- **歷史紀錄與自動對獎**：完整記錄每次分析結果與實際賽果對照，支援自動向 ESPN 查詢完賽比分結算「過盤／未過盤／走水」、統計過盤勝率與模擬 1 單位均注 ROI%，並支援手動補登與 CSV 匯出。
- **內建完整使用說明**：桌面版與手機版皆內建「使用說明」視窗，涵蓋 4 步驟上手、指標判讀、模型說明與自動對獎教學。

## 一鍵免費雲端部署（Render）
[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/wilson-wds/nba-ev-analyzer)

## 本機啟動
- **手機版 PWA**：執行 `start_mobile_web.bat`（區網）或 `start_public_tunnel.bat`（公開 HTTPS）。
- **Windows 桌面版**：執行 `python main.py`，或雙擊 `build_exe.bat` 打包獨立 `.exe`。

> 免責聲明：本工具與數學模型僅供數據統計與機率分析研究參考。
