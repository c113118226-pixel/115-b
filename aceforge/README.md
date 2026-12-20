# AceForge · 線上德州撲克多人對戰與策略分析平台（期末完整版）

本專案整合期中前端 Demo 與原始系統分析與設計架構（`team-hw1`～`team-hw4` UML 類別圖與使用案例），將後端補齊為可本機執行的 **Python FastAPI + SQLite + WebSocket** 全端系統。

## 系統架構對應（`team-hw4` UML）

| 檔案 | 對應類別 / 模組 | 主要功能 |
| :--- | :--- | :--- |
| `backend/database.py` | `Player`、`HandHistory`、`Room`（SQLite 持久化） | 帳號註冊登入、PBKDF2 密碼雜湊、籌碼餘額同步、每日獎勵、對局紀錄儲存與管理員異常偵測 |
| `backend/game_engine.py` | `Room`、`PokerGame` | 密碼學安全 **SHA-256 Commit-Reveal** 洗牌、7 張選 5 張精準比牌、平手分池、AI 補位機器人與多人即時回合制狀態機 |
| `backend/analyzer.py` | `StrategyAnalyzer` | 直接從 SQLite `hand_histories` 即時運算勝率、BB/100、VPIP、PFR、C-Bet、Steal、五維雷達圖、盈虧趨勢曲線與動態漏洞（Leaks）建議 |
| `backend/main.py` | FastAPI REST + WebSocket Server | 託管前端 UI、提供所有 REST API、Swagger 文件（`/docs`）與 `/ws/rooms/{room_id}` 即時狀態廣播 |
| `frontend/index.html` | UI 介面 | 沿用期中深色電競風格，完整串接真實登入、私人房建立、即時牌桌、SHA-256 驗證、動態回放播放器、策略分析儀表板與管理員後台 |

## 快速啟動（2 步驟）

### Windows
可以直接雙擊 `run.bat`，或在終端機執行：
```bash
pip install -r requirements.txt
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000 --reload
```

### macOS / Linux
```bash
chmod +x start.sh
./start.sh
```
啟動後用瀏覽器開啟：
- **主畫面**：`http://127.0.0.1:8000`
- **後端 Swagger API 文件**：`http://127.0.0.1:8000/docs`

## 內建展示帳號（一鍵切換）

| 帳號 | 密碼 | 說明 |
| :--- | :--- | :--- |
| `demo` | `demo1234` | 一般玩家（初始 `$15,000`，**預先建立 60 局真實結構範例手牌**，一打開 UC3 就有完整計算圖表） |
| `alice` | `alice1234` | 一般玩家（初始 `$12,000`，**可開第二個無痕分頁同時登入**，實測雙人 WebSocket 即時對戰） |
| `admin` | `admin1234` | 管理員（初始 `$50,000`，可進入「管理員後台」查看異常警示、調整籌碼與異動紀錄） |

## 現場 Demo 展示建議流程（約 3–5 分鐘）

1. **房間大廳與後端連線**：登入 `demo` → 展示延遲指標（`<500ms`）與「領取每日獎勵 (+$1,000)」寫入 SQLite → 建立一間**私人密碼房**（對應 `team-hw1`）。
2. **UC1 即時對戰與公平性驗證**：進入牌桌打完一手牌（支援拉桿加註、All-in；若開兩個分頁分別登入 `demo` 與 `alice` 進同一房可展示真人即時對戰）→ 攤牌後點選 **「驗證 RNG 公平性」**，現場驗證 `SHA-256` Commit-Reveal 雜湊值相符。
3. **UC2 歷史牌局動態回放**：切到「UC2 歷史回放」→ 點選剛打完的手牌 → 按下 **「自動播放」** 展示公牌與底池逐步重現。
4. **UC3 策略分析報告**：切到「UC3 策略分析」→ 展示剛才多打的一手已讓局數從 60 變成 61，且所有指標（VPIP/PFR/BB/100/雷達圖/盈虧曲線/Leak 建議）皆由後端 SQLite 即時重算。
5. **管理員後台與 Swagger**：切換帳號 `admin` 展示異常偵測與籌碼異動 `chip_logs`，最後可開 `/docs` 展示完整 REST API 規格。
