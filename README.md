# NBA 即時比分與運彩多莊家期望值（EV）分析儀 v2.0

整合 **Windows 桌面版（CustomTkinter `.exe`）** 與 **手機版 PWA（FastAPI）** 的 NBA 賽前情報與運彩期望值分析工具。

## 核心功能
- **全繁體中文即時比分與各節得分**：自動同步 ESPN 即時／最終比分、Q1～Q4／延長賽各節得分與 60 秒背景自動刷新。
- **國際莊家盤口與自動 EV%**：免金鑰自動抓取 DraftKings 讓分盤與雙邊小數賠率；選填免費 The Odds API Key 即可同步比價 Bet365、Pinnacle、FanDuel、BetMGM。
- **全因子預測模型**：納入場均淨勝分、近 10 場、主客分化、連勝連敗動能、背靠背（B2B）、4 天 3 戰、休兵天數差、丹佛高海拔主場、FG%／3P%／籃板／助攻／失誤／BPI 勝率與傷兵扣分，輸出讓分＋大小分預測、Edge、EV% 與 1/4 凱利注碼。

## 一鍵免費雲端部署（Render）
[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/wilson-wds/nba-ev-analyzer)

## 本機啟動
- **手機版 PWA**：執行 `start_mobile_web.bat`（區網）或 `start_public_tunnel.bat`（公開 HTTPS）。
- **Windows 桌面版**：執行 `python main.py`，或雙擊 `build_exe.bat` 打包獨立 `.exe`。

> 免責聲明：本工具與數學模型僅供數據統計與機率分析研究參考。
