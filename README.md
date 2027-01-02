# AIUsageWidget — Windows Floating AI Usage Monitor & Prompt Scheduler

[English](#english) | [繁體中文](#繁體中文)

---

<a name="english"></a>
## English

A free, lightweight, always-on-top Windows desktop floating widget for monitoring AI rate limits, quota usage, and reset countdowns — with built-in **warmup short-prompt triggers** and **scheduled prompt delivery** to automatically resume half-finished coding projects.

### Screenshots

| Usage Panel + Floating Orb (English) | Schedule Tab (English) | Settings |
|---|---|---|
| ![Usage Panel EN](docs/screenshots/usage_en.png) | ![Schedule Tab EN](docs/screenshots/schedule_en.png) | ![Settings EN](docs/screenshots/settings_en.png) |

### Key Features
- **Floating Mascot Orb (Collapsed State)**: Draggable, always-on-top mini orb with a live progress ring colored by health (`<70%` used green, `70–89%` amber, `>=90%` red). Supports **custom Pin Orb checkboxes** (`📌 Pin to Orb`) per provider so you choose which AI services drive the orb ring & percentage. Click to expand, drag to move; click again, click `×`, or click outside to collapse.
- **Semi-Transparent Usage Panel**: Shows per-provider progress bars, percentages, and live `hh:mm` / `Xd hh:mm` reset countdowns, with **Remaining % / Used %** one-click toggle, Compact / Detailed mode toggle, and system tray controls.
- **Antigravity Cockpit / Gemini Multi-Account Monitor & Switcher**: Reads local Antigravity Cockpit (`~/.antigravity_cockpit`) or IDE (`state.vscdb`) OAuth credentials, queries real-time Gemini quota & cooldown countdowns across all accounts in parallel, supports switching accounts directly from the panel, and includes **➕ Add Account** (local Google OAuth flow) to add or repair accounts.
- **Bilingual UI (`繁體中文` / `English`)**: Switch languages at runtime in **Settings → Appearance & System** (default: Traditional Chinese).
- **⚡ Early Cooldown Warmup Button**: Send a tiny configurable prompt (default `"hi"`) in the background (no console window flash) via official CLI or API key to start a rolling cooldown window early, then auto-refresh the countdown. Optional per-provider daily auto-warmup (`HH:MM`, off by default).
  > ⚠️ **Quota Caveat**: Sending a warmup prompt (manual or daily auto-warmup) makes a real minimal request and consumes a tiny amount of quota/tokens.
- **⏰ Scheduled Prompts (Resume Half-Finished Projects)**:
  - **Two send modes**:
    1. **Background CLI Resume** (hidden, zero console flash): runs in your chosen project working directory (`claude -c -p`, `codex exec resume --last`, `gemini -p`, API providers, or custom). Captures stdout/stderr to per-job log files viewable from the panel.
    2. **Desktop Window UIA** (adapted from `AgentPromptTimer`): uses Windows UI Automation to paste & send prompts directly into **ChatGPT**, **Claude**, **Antigravity**, **Cursor**, or custom `.exe`/`.lnk` windows — supports "continue current chat" vs "new chat", draft protection, and clipboard preservation.
  - **Four triggers**: **After Cooldown Reset** (fires automatically when the linked provider's countdown hits 0), Specific Date & Time, Delay N minutes, or Daily at `HH:MM`.
  - **Lock-screen protection**: Automatically prevents idle sleep/screen lock via Windows `SetThreadExecutionState` while Desktop UIA jobs are pending (auto-restores when done); if manually locked (`Win+L`), UIA jobs switch to **Waiting Unlock** and auto-run after unlock instead of failing. Background CLI jobs continue running even while locked.
  - **Missed jobs policy**: Configurable on next startup — Ask (default), Run once, or Skip.
- **Multi-Monitor Safe (No Screen Flicker)**: Never polls or re-detects displays. Passively relocates the orb to the primary monitor if a previously used secondary monitor is powered off.

### Supported Providers & Data Sources

Enable/disable any provider with checkboxes in **Settings → Providers** (first launch auto-enables locally detected providers):

| Provider | Data Source | Auto-Detect | ⚡ Warmup |
|---|---|---|---|
| **ChatGPT / Codex** | `~/.codex/auth.json` OAuth usage API; offline fallback to `~/.codex/sessions/**/*.jsonl` `rate_limits` | Yes | Yes (`codex` CLI) |
| **Claude / Claude Code** | `~/.claude/.credentials.json` OAuth usage API (5h & weekly); opt-in manual `sessionKey` or `~/.claude/projects/**/*.jsonl` | Yes | Yes (`claude -p`) |
| **Cursor** | Local plan detection (`state.vscdb`); opt-in manual `WorkosCursorSessionToken` for exact fast-request counts | Yes | No |
| **Gemini / Google AI** | Local Antigravity Cockpit (`~/.antigravity_cockpit`) / IDE (`state.vscdb`) real-time multi-account quota & cooldown API, built-in Google OAuth add/repair, or optional Gemini API key | Yes | Yes (`gemini` CLI / API) |
| **GitHub Copilot** | Local `gh` CLI (`/copilot_internal/user`) or optional GitHub PAT | Yes | No |
| **Grok / xAI** | Optional xAI API key check + manual quota/cooldown countdown | No | Yes (xAI API key) |
| **OpenRouter API** | Official `/api/v1/key` spend & key limit | No | Yes (API key) |
| **OpenAI API** | Official `/v1/organization/costs` monthly spend vs budget cap (requires `sk-admin-...`) | No | Yes (API key) |
| **Anthropic API** | Official `/v1/organizations/cost_report` monthly spend vs budget cap (requires `sk-ant-admin...`) | No | Yes (API key) |
| **Custom / Manual** | Custom name, quota, and cooldown hours (for Perplexity, DeepSeek, Poe, etc.) | No | Yes (resets timer) |

### Install & Run
- **Prebuilt Release (Windows 64-bit)**: Download `AIUsageWidget-v1.1.0-win64.zip` from [Releases](../../releases), extract, and run `AIUsageWidget.exe`.
- **From Source**:
  ```powershell
  pip install -r requirements.txt
  python main.py
  ```
- **Build Standalone Executable**:
  ```powershell
  .\build.ps1
  # Output: dist\AIUsageWidget\AIUsageWidget.exe
  ```

### Privacy & Security
- All user-entered API keys and opt-in session tokens are encrypted locally using **Windows DPAPI** (`%LOCALAPPDATA%\AIUsageWidget\secrets.dpapi.json`, current-user scope).
- Secrets are never logged, printed, or uploaded to any third-party server.
- The app **never** reads browser cookies on its own; session-token fields for web-only quotas are strictly manual opt-in.

---

<a name="繁體中文"></a>
## 繁體中文

一款專為 Windows 桌面設計的免費、輕量、常駐最上層 **AI 用量與冷卻時間監控懸浮小工具**，內建 **⚡ 短訊提前啟動計時** 與 **⏰ 定時／冷卻後自動送出 Prompt 排程**，讓做一半的專案能在時間到或冷卻結束後自動續跑。

### 介面預覽

| 用量監控面板 + 懸浮圖騰小圓點（繁體中文） | 排程送出分頁（繁體中文） |
|---|---|
| ![用量監控面板](docs/screenshots/usage_zh.png) | ![排程送出分頁](docs/screenshots/schedule_zh.png) |

### 主要功能
- **收合為可愛懸浮圖騰小圓點**：可自由拖曳（自動區分點擊與拖曳），外圈進度環會依額度健康度自動變色（綠 `<70%` 已用／黃 `70~89%`／紅 `>=90%`）。每個 AI 服務皆支援 **`置頂監控`（`📌 顯示置頂監控`）勾選框**，可自訂要由哪些 AI 的用量驅動懸浮圓球。點擊展開半透明面板；再點圓點、按 `×` 或點面板外部即收合。
- **半透明用量監控面板**：清楚顯示各 AI 的用量進度條、百分比與即時重置倒數（`hh:mm` 或 `Xd hh:mm`），支援 **剩餘 % / 已用 %** 一鍵切換、精簡／詳細切換、透明度調整與系統匣右鍵選單。
- **Antigravity Cockpit / Gemini 多帳號即時監控與切換**：自動讀取本機 Antigravity Cockpit（`~/.antigravity_cockpit`）與 IDE（`state.vscdb`）憑證，並行查詢多帳號即時 Gemini 配額與冷卻倒數，支援於面板直接切換帳號／設為 Cockpit 當前帳號，並內建 **`➕ 新增帳號`**（Google OAuth 登入，可新增或修復損毀憑證）。
- **雙語介面（繁體中文 / English）**：可在「設定 → 外觀與系統」即時切換語言（預設繁體中文）。
- **⚡ 送出短訊提前啟動重置計時**：每個支援的 AI 旁皆有 `⚡` 按鈕，可於背景無黑窗送出極短 prompt（預設 `"hi"`，可自訂）提前啟動冷卻視窗並自動刷新倒數；亦支援每服務「每日定時自動送出 HH:MM」（預設關閉）。
  > ⚠️ **額度提醒**：手動或定時送出短訊皆會發送一次真實的極短請求，將消耗極少量額度／token。
- **⏰ 定時／冷卻後自動送出 Prompt（讓半成品專案自動續跑）**：
  - **兩種送出模式**：
    1. **背景 CLI 續跑（無黑窗）**：在指定專案目錄執行（如 `claude -c -p`、`codex exec resume --last`、`gemini -p` 或 API／自訂排程），並將輸出寫入各排程專屬紀錄檔，可直接於面板按 📄 檢視。
    2. **桌面視窗 UIA 送出（整合自 AgentPromptTimer）**：透過 Windows UI Automation 自動找到 **ChatGPT**、**Claude**、**Antigravity**、**Cursor** 或自訂 `.exe`/`.lnk` 視窗貼上送出，支援「目前對話」與「開新對話」、防覆蓋草稿與送出後還原剪貼簿。
  - **四種觸發條件**：**冷卻結束後自動送出**（重置倒數歸零自動觸發）、指定日期與時間（單次）、延遲 N 分鐘（單次）、每日固定時間。
  - **鎖定畫面與防鎖屏保護**：有待執行桌面視窗 UIA 排程時，自動透過 Windows `SetThreadExecutionState` 防止閒置休眠與自動鎖屏（結束後自動恢復）；若手動 `Win+L` 鎖定，UIA 任務會自動改為 **`等待解鎖`** 並於解鎖後補送，不會直接報錯。背景 CLI 續跑模式在鎖定畫面下仍可準時執行。
  - **錯過排程處理**：可設定程式關閉期間錯過排程的處理方式（預設「下次啟動時詢問」，亦可改為自動補送一次或略過）。
- **多螢幕安全（絕不閃屏）**：絕不輪詢顯示器；副螢幕關閉時自動將懸浮圖示移回主螢幕右上角。

### 安裝與執行
- **直接下載執行檔**：至 [Releases](../../releases) 下載 `AIUsageWidget-v1.1.0-win64.zip`，解壓後雙擊 `AIUsageWidget.exe` 即可使用。
- **從原始碼執行**：
  ```powershell
  pip install -r requirements.txt
  python main.py
  ```
- **自行打包成單機版 `.exe`**：
  ```powershell
  .\build.ps1
  ```

### 隱私與安全
- 所有 API 金鑰與選填 Session Token 僅使用 **Windows DPAPI** 加密儲存於本機 `%LOCALAPPDATA%\AIUsageWidget\secrets.dpapi.json`，絕不寫入 log 或上傳。
- 程式不會自行讀取任何瀏覽器 Cookie；網頁版額度欄位僅在您主動手動貼入時才會使用。

## License
[MIT License](LICENSE)
