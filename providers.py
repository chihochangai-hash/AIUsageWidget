from __future__ import annotations

import json
import os
import shutil
import sqlite3
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from models import ProviderMeta, ProviderStatus, UsageWindow

HTTP_TIMEOUT = 10
USER_AGENT = "AIUsageWidget/1.0"
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)

PROVIDERS: list[ProviderMeta] = [
    ProviderMeta(
        provider_id="codex",
        name="ChatGPT / Codex",
        short_name="Codex",
        color="#10a37f",
        source_summary="自動讀取 ~/.codex (OAuth API 與本機 session 紀錄)",
        default_cooldown_hours=5.0,
    ),
    ProviderMeta(
        provider_id="claude",
        name="Claude / Claude Code",
        short_name="Claude",
        color="#d97757",
        source_summary="自動讀取 ~/.claude (OAuth API / 本機紀錄)，或手動貼入 sessionKey",
        supports_session_token=True,
        session_token_label="Claude.ai sessionKey（選填，手動貼入自用瀏覽器 Cookie）",
        default_cooldown_hours=5.0,
    ),
    ProviderMeta(
        provider_id="cursor",
        name="Cursor",
        short_name="Cursor",
        color="#38bdf8",
        source_summary="自動偵測本機方案；貼入 WorkosCursorSessionToken 可查即時額度",
        supports_session_token=True,
        session_token_label="WorkosCursorSessionToken（選填，手動貼入自用瀏覽器 Cookie）",
        default_cooldown_hours=720.0,
    ),
    ProviderMeta(
        provider_id="gemini",
        name="Gemini / Google AI",
        short_name="Gemini",
        color="#4285f4",
        source_summary="偵測 ~/.gemini 本機環境、Gemini API 金鑰或每日重置計時",
        supports_api_key=True,
        api_key_label="Gemini API Key（選填，用於金鑰驗證與短訊啟動）",
        default_cooldown_hours=24.0,
    ),
    ProviderMeta(
        provider_id="copilot",
        name="GitHub Copilot",
        short_name="Copilot",
        color="#8b5cf6",
        source_summary="使用本機 gh CLI 或 GitHub Token 查詢 Copilot 配額與重置日",
        supports_api_key=True,
        api_key_label="GitHub PAT Token（選填，留空則優先用本機 gh CLI）",
        default_cooldown_hours=720.0,
    ),
    ProviderMeta(
        provider_id="grok",
        name="Grok / xAI",
        short_name="Grok",
        color="#e2e8f0",
        source_summary="xAI API 金鑰驗證與手動額度/冷卻倒數（網頁版無公開用量 API）",
        supports_api_key=True,
        api_key_label="xAI API Key（選填，用於金鑰驗證與短訊啟動）",
        supports_budget=True,
        default_budget_usd=20.0,
        default_cooldown_hours=2.0,
    ),
    ProviderMeta(
        provider_id="openrouter",
        name="OpenRouter API",
        short_name="OpenRouter",
        color="#f472b6",
        source_summary="官方 /api/v1/key 與 /api/v1/credits 查詢餘額與上限",
        supports_api_key=True,
        api_key_label="OpenRouter API Key",
        supports_budget=True,
        default_budget_usd=20.0,
        default_cooldown_hours=24.0,
    ),
    ProviderMeta(
        provider_id="openai_api",
        name="OpenAI API",
        short_name="OpenAI API",
        color="#34d399",
        source_summary="官方 /v1/organization/costs 查詢本月花費（需 Admin Key）",
        supports_api_key=True,
        api_key_label="OpenAI Admin API Key (sk-admin-...)",
        supports_budget=True,
        default_budget_usd=20.0,
        default_cooldown_hours=720.0,
    ),
    ProviderMeta(
        provider_id="anthropic_api",
        name="Anthropic API",
        short_name="Anthropic",
        color="#fb923c",
        source_summary="官方 /v1/organizations/cost_report 查詢本月花費（需 Admin Key）",
        supports_api_key=True,
        api_key_label="Anthropic Admin API Key (sk-ant-admin...)",
        supports_budget=True,
        default_budget_usd=20.0,
        default_cooldown_hours=720.0,
    ),
    ProviderMeta(
        provider_id="custom",
        name="自訂 / 手動計時",
        short_name="自訂",
        color="#94a3b8",
        source_summary="自訂名稱、額度上限與冷卻時間（適用 Perplexity / DeepSeek 等）",
        default_cooldown_hours=5.0,
    ),
]

PROVIDER_MAP: dict[str, ProviderMeta] = {p.provider_id: p for p in PROVIDERS}


def _http_json(
    url: str,
    headers: Optional[dict[str, str]] = None,
    method: str = "GET",
    body: Optional[bytes] = None,
    timeout: int = HTTP_TIMEOUT,
) -> Any:
    req_headers = {"User-Agent": USER_AGENT, "Accept": "application/json"}
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, data=body, headers=req_headers, method=method)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _parse_dt(value: Any) -> Optional[datetime]:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        if value <= 0:
            return None
        if value > 1e12:
            value = value / 1000.0
        return datetime.fromtimestamp(float(value), tz=timezone.utc)
    if isinstance(value, str):
        s = value.strip()
        if not s:
            return None
        try:
            if s.endswith("Z"):
                s = s[:-1] + "+00:00"
            dt = datetime.fromisoformat(s)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt.astimezone(timezone.utc)
        except Exception:
            return None
    return None


def _next_month_start_utc() -> datetime:
    now = datetime.now(timezone.utc)
    if now.month == 12:
        return datetime(now.year + 1, 1, 1, tzinfo=timezone.utc)
    return datetime(now.year, now.month + 1, 1, tzinfo=timezone.utc)


def _next_utc_midnight() -> datetime:
    now = datetime.now(timezone.utc)
    nxt = (now + timedelta(days=1)).replace(hour=0, minute=0, second=0, microsecond=0)
    return nxt


def _window_label_from_seconds(seconds: Optional[int], fallback: str) -> str:
    if not seconds or seconds <= 0:
        return fallback
    hours = seconds / 3600.0
    if 4.5 <= hours <= 5.5:
        return "5 小時視窗"
    if 23 <= hours <= 25:
        return "每日額度"
    days = seconds / 86400.0
    if 6.5 <= days <= 7.5:
        return "每週額度"
    if 27 <= days <= 32:
        return "每月額度"
    if days >= 1:
        return f"{days:g} 天額度"
    return f"{hours:g} 小時"


def detect_local_providers() -> dict[str, bool]:
    home = Path.home()
    appdata = Path(os.environ.get("APPDATA", ""))
    detected: dict[str, bool] = {}

    detected["codex"] = (
        (home / ".codex" / "auth.json").exists()
        or (home / ".codex" / "sessions").exists()
        or shutil.which("codex") is not None
    )
    detected["claude"] = (
        (home / ".claude" / ".credentials.json").exists()
        or (home / ".claude" / "projects").exists()
        or (home / ".claude.json").exists()
        or shutil.which("claude") is not None
    )
    detected["cursor"] = (
        (appdata / "Cursor" / "User" / "globalStorage" / "state.vscdb").exists()
        or (home / ".cursor").exists()
    )
    detected["gemini"] = (
        (home / ".gemini" / "oauth_creds.json").exists()
        or (home / ".gemini" / "antigravity").exists()
        or shutil.which("gemini") is not None
    )
    detected["copilot"] = (
        shutil.which("copilot") is not None
        or (home / ".config" / "github-copilot").exists()
    )
    detected["grok"] = False
    detected["openrouter"] = False
    detected["openai_api"] = False
    detected["anthropic_api"] = False
    detected["custom"] = False
    return detected


def _build_manual_window(cfg: dict[str, Any], provider_id: str, default_label: str = "手動額度") -> Optional[UsageWindow]:
    entry = (cfg.get("manual_entries") or {}).get(provider_id)
    if not isinstance(entry, dict):
        return None
    limit = float(entry.get("limit") or 0)
    used = float(entry.get("used") or 0)
    unit = str(entry.get("unit") or "次")
    reset_ts = float(entry.get("reset_at_ts") or 0)
    resets_at = datetime.fromtimestamp(reset_ts, tz=timezone.utc) if reset_ts > 0 else None
    pct = (used / limit * 100.0) if limit > 0 else None
    detail = f"{used:g} / {limit:g} {unit}" if limit > 0 else ""
    if pct is None and resets_at is None:
        return None
    return UsageWindow(label=default_label, used_percent=pct, resets_at=resets_at, detail=detail)


# ---------- 1. ChatGPT / Codex ----------
def _fetch_codex_from_jsonl() -> Optional[ProviderStatus]:
    meta = PROVIDER_MAP["codex"]
    sessions_dir = Path.home() / ".codex" / "sessions"
    if not sessions_dir.exists():
        return None
    jsonl_files = sorted(
        sessions_dir.rglob("*.jsonl"),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    for fpath in jsonl_files[:8]:
        last_rl = None
        last_ts = None
        try:
            text = fpath.read_text(encoding="utf-8", errors="ignore")
            for line in text.splitlines():
                if '"rate_limits"' not in line:
                    continue
                obj = json.loads(line)
                rl = (obj.get("payload") or {}).get("rate_limits")
                if isinstance(rl, dict) and (rl.get("primary") or rl.get("secondary")):
                    last_rl = rl
                    last_ts = obj.get("timestamp")
        except Exception:
            continue
        if last_rl:
            windows: list[UsageWindow] = []
            for key, fallback in (("primary", "主要額度"), ("secondary", "次要額度")):
                w = last_rl.get(key)
                if isinstance(w, dict) and w.get("used_percent") is not None:
                    win_mins = w.get("window_minutes")
                    secs = int(win_mins) * 60 if win_mins else None
                    lbl = _window_label_from_seconds(secs, fallback)
                    windows.append(
                        UsageWindow(
                            label=lbl,
                            used_percent=float(w["used_percent"]),
                            resets_at=_parse_dt(w.get("resets_at")),
                        )
                    )
            plan = str(last_rl.get("plan_type") or "").replace("_", " ").title()
            return ProviderStatus(
                provider_id="codex",
                name=meta.name,
                short_name=meta.short_name,
                color=meta.color,
                plan=plan,
                windows=windows,
                source_label="本機 Codex Session 紀錄",
                last_updated=_parse_dt(last_ts) or datetime.now(timezone.utc),
                auto_detected=True,
            )
    return None


def fetch_codex(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["codex"]
    now = datetime.now(timezone.utc)
    auth_path = Path.home() / ".codex" / "auth.json"
    api_err = ""
    if auth_path.exists():
        try:
            auth = json.loads(auth_path.read_text(encoding="utf-8"))
            tokens = auth.get("tokens") or {}
            access_token = tokens.get("access_token")
            if access_token:
                headers = {"Authorization": f"Bearer {access_token}"}
                if tokens.get("account_id"):
                    headers["ChatGPT-Account-Id"] = str(tokens["account_id"])
                data = _http_json("https://chatgpt.com/backend-api/wham/usage", headers=headers)
                plan = str(data.get("plan_type") or "").replace("_", " ").title()
                windows: list[UsageWindow] = []
                rl = data.get("rate_limit") or {}
                for key, fallback in (("primary_window", "主要額度"), ("secondary_window", "次要額度")):
                    w = rl.get(key)
                    if isinstance(w, dict) and w.get("used_percent") is not None:
                        secs = w.get("limit_window_seconds")
                        windows.append(
                            UsageWindow(
                                label=_window_label_from_seconds(secs, fallback),
                                used_percent=float(w["used_percent"]),
                                resets_at=_parse_dt(w.get("reset_at")),
                            )
                        )
                if windows:
                    return ProviderStatus(
                        provider_id="codex",
                        name=meta.name,
                        short_name=meta.short_name,
                        color=meta.color,
                        plan=plan,
                        windows=windows,
                        source_label="Codex OAuth 即時查詢",
                        last_updated=now,
                        auto_detected=True,
                    )
        except urllib.error.HTTPError as e:
            api_err = f"OAuth HTTP {e.code}"
        except Exception as e:
            api_err = str(e)[:60]

    # Fallback to local session JSONL (always works offline too!)
    local_st = _fetch_codex_from_jsonl()
    if local_st:
        if api_err:
            local_st.status_text = f"使用本機紀錄（雲端: {api_err}）"
        return local_st

    manual = _build_manual_window(cfg, "codex", "5 小時視窗")
    return ProviderStatus(
        provider_id="codex",
        name=meta.name,
        short_name=meta.short_name,
        color=meta.color,
        windows=[manual] if manual else [],
        source_label="手動計時" if manual else "未登入",
        error="" if manual else (api_err or "尚未登入 Codex CLI（請執行 codex login）"),
        last_updated=now,
        auto_detected=detect_local_providers().get("codex", False),
    )


# ---------- 2. Claude / Claude Code ----------
def _scan_claude_local_jsonl() -> Optional[UsageWindow]:
    projects_dir = Path.home() / ".claude" / "projects"
    if not projects_dir.exists():
        return None
    cutoff = datetime.now(timezone.utc) - timedelta(hours=5)
    total_tokens = 0
    earliest_dt: Optional[datetime] = None
    files = sorted(projects_dir.rglob("*.jsonl"), key=lambda p: p.stat().st_mtime, reverse=True)
    for fpath in files[:15]:
        if datetime.fromtimestamp(fpath.stat().st_mtime, tz=timezone.utc) < cutoff:
            continue
        try:
            for line in fpath.read_text(encoding="utf-8", errors="ignore").splitlines():
                if '"usage"' not in line:
                    continue
                obj = json.loads(line)
                ts = _parse_dt(obj.get("timestamp"))
                if ts and ts < cutoff:
                    continue
                msg = obj.get("message") if isinstance(obj.get("message"), dict) else obj
                u = (msg or {}).get("usage")
                if isinstance(u, dict):
                    total_tokens += int(u.get("input_tokens") or 0) + int(u.get("output_tokens") or 0)
                    if ts and (earliest_dt is None or ts < earliest_dt):
                        earliest_dt = ts
        except Exception:
            continue
    if total_tokens > 0 or earliest_dt is not None:
        resets_at = (earliest_dt + timedelta(hours=5)) if earliest_dt else None
        return UsageWindow(
            label="5 小時視窗 (本機)",
            used_percent=None,
            resets_at=resets_at,
            detail=f"{total_tokens:,} tokens",
        )
    return None


def fetch_claude(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["claude"]
    now = datetime.now(timezone.utc)
    cred_path = Path.home() / ".claude" / ".credentials.json"
    err = ""

    # 1. Official Claude Code OAuth credentials
    if cred_path.exists():
        try:
            creds = json.loads(cred_path.read_text(encoding="utf-8"))
            oauth = creds.get("claudeAiOauth") or {}
            token = oauth.get("accessToken")
            if token:
                data = _http_json(
                    "https://api.anthropic.com/api/oauth/usage",
                    headers={
                        "Authorization": f"Bearer {token}",
                        "anthropic-beta": "oauth-2025-04-20",
                        "User-Agent": "claude-code/2.1.0",
                    },
                )
                windows: list[UsageWindow] = []
                for key, lbl in (("five_hour", "5 小時視窗"), ("seven_day", "每週額度")):
                    w = data.get(key)
                    if isinstance(w, dict) and w.get("utilization") is not None:
                        windows.append(
                            UsageWindow(
                                label=lbl,
                                used_percent=float(w["utilization"]),
                                resets_at=_parse_dt(w.get("resets_at")),
                            )
                        )
                plan = str(oauth.get("subscriptionType") or "").replace("_", " ").title()
                if windows:
                    return ProviderStatus(
                        provider_id="claude",
                        name=meta.name,
                        short_name=meta.short_name,
                        color=meta.color,
                        plan=plan,
                        windows=windows,
                        source_label="Claude Code OAuth 即時查詢",
                        last_updated=now,
                        auto_detected=True,
                    )
        except urllib.error.HTTPError as e:
            err = f"OAuth HTTP {e.code}（請重新 claude login）"
        except Exception as e:
            err = str(e)[:60]

    # 2. Optional user-pasted Claude.ai sessionKey cookie (opt-in only)
    session_key = secrets.get("claude_session_token", "").strip()
    if session_key:
        try:
            cookie = session_key if "sessionKey=" in session_key else f"sessionKey={session_key}"
            orgs = _http_json("https://claude.ai/api/organizations", headers={"Cookie": cookie})
            if isinstance(orgs, list) and orgs:
                org_id = orgs[0].get("uuid")
                if org_id:
                    usage = _http_json(
                        f"https://claude.ai/api/organizations/{org_id}/usage",
                        headers={"Cookie": cookie},
                    )
                    windows = []
                    for key, lbl in (("five_hour", "5 小時視窗"), ("seven_day", "每週額度")):
                        w = usage.get(key)
                        if isinstance(w, dict) and w.get("utilization") is not None:
                            windows.append(
                                UsageWindow(
                                    label=lbl,
                                    used_percent=float(w["utilization"]),
                                    resets_at=_parse_dt(w.get("resets_at")),
                                )
                            )
                    if windows:
                        return ProviderStatus(
                            provider_id="claude",
                            name=meta.name,
                            short_name=meta.short_name,
                            color=meta.color,
                            plan="Web",
                            windows=windows,
                            source_label="Claude.ai Session（手動貼入）",
                            last_updated=now,
                            auto_detected=True,
                        )
        except Exception as e:
            err = f"Session 查詢失敗: {str(e)[:45]}"

    # 3. Local JSONL fallback
    local_win = _scan_claude_local_jsonl()
    if local_win:
        return ProviderStatus(
            provider_id="claude",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            windows=[local_win],
            source_label="本機 Claude 紀錄",
            status_text="已偵測本機紀錄（未登入 OAuth）",
            last_updated=now,
            auto_detected=True,
        )

    manual = _build_manual_window(cfg, "claude", "5 小時視窗")
    return ProviderStatus(
        provider_id="claude",
        name=meta.name,
        short_name=meta.short_name,
        color=meta.color,
        windows=[manual] if manual else [],
        source_label="手動計時" if manual else "已偵測 CLI",
        status_text="" if manual else (err or "請執行 claude login 或在設定填入 sessionKey"),
        last_updated=now,
        auto_detected=detect_local_providers().get("claude", False),
    )


# ---------- 3. Cursor ----------
def _read_cursor_local_plan() -> tuple[str, str]:
    csdb = Path(os.environ.get("APPDATA", "")) / "Cursor" / "User" / "globalStorage" / "state.vscdb"
    if not csdb.exists():
        return "", ""
    try:
        con = sqlite3.connect(f"file:{csdb}?mode=ro", uri=True)
        cur = con.cursor()
        rows = dict(
            cur.execute(
                "SELECT key, value FROM ItemTable WHERE key IN ('cursorAuth/stripeMembershipType', 'cursorAuth/cachedEmail')"
            ).fetchall()
        )
        con.close()
        plan = str(rows.get("cursorAuth/stripeMembershipType") or "").strip().title()
        email = str(rows.get("cursorAuth/cachedEmail") or "").strip()
        return plan, email
    except Exception:
        return "", ""


def fetch_cursor(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["cursor"]
    now = datetime.now(timezone.utc)
    plan, _ = _read_cursor_local_plan()
    token = secrets.get("cursor_session_token", "").strip()
    err = ""

    if token:
        try:
            cookie = token if "WorkosCursorSessionToken=" in token else f"WorkosCursorSessionToken={token}"
            # Cursor user id is the prefix before %3A%3A or ::
            raw_tok = token.split("WorkosCursorSessionToken=")[-1].split(";")[0].strip()
            user_id = raw_tok.split("%3A%3A")[0].split("::")[0]
            data = _http_json(
                f"https://cursor.com/api/usage?user={user_id}",
                headers={"Cookie": cookie},
            )
            gpt4 = data.get("gpt-4") or {}
            used = gpt4.get("numRequests")
            limit = gpt4.get("maxRequestUsage")
            start_of_month = _parse_dt(data.get("startOfMonth"))
            resets_at = (start_of_month + timedelta(days=30)) if start_of_month else _next_month_start_utc()
            windows: list[UsageWindow] = []
            if used is not None and limit:
                pct = float(used) / float(limit) * 100.0
                windows.append(
                    UsageWindow(
                        label="快速請求",
                        used_percent=pct,
                        resets_at=resets_at,
                        detail=f"{used} / {limit} 次",
                    )
                )
            if windows:
                return ProviderStatus(
                    provider_id="cursor",
                    name=meta.name,
                    short_name=meta.short_name,
                    color=meta.color,
                    plan=plan or "Pro",
                    windows=windows,
                    source_label="Cursor Session（手動貼入）",
                    last_updated=now,
                    auto_detected=True,
                )
        except Exception as e:
            err = f"Session 查詢失敗: {str(e)[:45]}"

    manual = _build_manual_window(cfg, "cursor", "每月額度")
    if not manual and plan:
        manual = UsageWindow(
            label="每月重置",
            used_percent=None,
            resets_at=_next_month_start_utc(),
            detail=f"方案: {plan}",
        )
    return ProviderStatus(
        provider_id="cursor",
        name=meta.name,
        short_name=meta.short_name,
        color=meta.color,
        plan=plan,
        windows=[manual] if manual else [],
        source_label="本機 Cursor 方案" if plan else "手動計時",
        status_text=err or ("可於設定貼入 Session Token 查精確次數" if plan and not token else ""),
        last_updated=now,
        auto_detected=bool(plan) or detect_local_providers().get("cursor", False),
    )


# ---------- 4. Gemini / Google AI ----------
def fetch_gemini(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["gemini"]
    now = datetime.now(timezone.utc)
    api_key = secrets.get("gemini_api_key", "").strip()
    detected = detect_local_providers().get("gemini", False)
    plan = ""
    status_text = ""

    if api_key:
        try:
            _http_json(
                f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=1&key={api_key}"
            )
            plan = "API Key"
            status_text = "金鑰有效（AI Studio 無公開剩餘額度 API）"
        except Exception as e:
            status_text = f"金鑰驗證失敗: {str(e)[:45]}"
    elif (Path.home() / ".gemini" / "antigravity").exists():
        plan = "本機環境"
        status_text = "已偵測 ~/.gemini（每日 UTC 00:00 重置）"

    manual = _build_manual_window(cfg, "gemini", "每日額度")
    windows = [manual] if manual else [
        UsageWindow(label="每日重置", used_percent=None, resets_at=_next_utc_midnight(), detail="UTC 00:00 重置")
    ]
    return ProviderStatus(
        provider_id="gemini",
        name=meta.name,
        short_name=meta.short_name,
        color=meta.color,
        plan=plan,
        windows=windows,
        source_label="Gemini API / 每日倒數" if api_key else "本機偵測 / 每日倒數",
        status_text=status_text,
        last_updated=now,
        auto_detected=detected,
    )


# ---------- 5. GitHub Copilot ----------
def fetch_copilot(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["copilot"]
    now = datetime.now(timezone.utc)
    token = secrets.get("copilot_api_key", "").strip()
    use_gh = bool(cfg.get("copilot_use_gh_cli", True))
    err = ""
    data: Optional[dict[str, Any]] = None

    if token:
        try:
            data = _http_json(
                "https://api.github.com/copilot_internal/user",
                headers={
                    "Authorization": f"Bearer {token}",
                    "X-GitHub-Api-Version": "2022-11-28",
                },
            )
        except Exception as e:
            err = f"Token 查詢失敗: {str(e)[:45]}"
    elif use_gh and shutil.which("gh"):
        try:
            res = subprocess.run(
                ["gh", "api", "/copilot_internal/user"],
                capture_output=True,
                text=True,
                timeout=10,
                creationflags=CREATE_NO_WINDOW,
            )
            if res.returncode == 0 and res.stdout.strip():
                data = json.loads(res.stdout)
            else:
                err = "gh CLI 未授權 Copilot 配額查詢"
        except Exception as e:
            err = str(e)[:50]

    if isinstance(data, dict):
        plan = str(data.get("copilot_plan") or "").replace("_", " ").title()
        reset_dt = _parse_dt(data.get("quota_reset_date_utc") or data.get("quota_reset_date")) or _next_month_start_utc()
        snaps = data.get("quota_snapshots") or {}
        windows: list[UsageWindow] = []
        for key, lbl in (("premium_interactions", "進階互動"), ("chat", "Chat"), ("completions", "自動補全")):
            s = snaps.get(key)
            if isinstance(s, dict):
                if s.get("unlimited"):
                    windows.append(UsageWindow(label=lbl, used_percent=0.0, resets_at=reset_dt, detail="無限"))
                elif s.get("percent_remaining") is not None:
                    ent = s.get("entitlement")
                    rem = s.get("remaining")
                    if ent is not None and float(ent) <= 0:
                        continue
                    used_pct = max(0.0, min(100.0, 100.0 - float(s["percent_remaining"])))
                    detail = f"剩 {rem}/{ent}" if (ent is not None and rem is not None) else ""
                    windows.append(UsageWindow(label=lbl, used_percent=used_pct, resets_at=reset_dt, detail=detail))
        if windows:
            return ProviderStatus(
                provider_id="copilot",
                name=meta.name,
                short_name=meta.short_name,
                color=meta.color,
                plan=plan or "Copilot",
                windows=windows[:2],
                source_label="GitHub Copilot API",
                last_updated=now,
                auto_detected=True,
            )

    manual = _build_manual_window(cfg, "copilot", "每月額度")
    return ProviderStatus(
        provider_id="copilot",
        name=meta.name,
        short_name=meta.short_name,
        color=meta.color,
        windows=[manual] if manual else [
            UsageWindow(label="每月重置", used_percent=None, resets_at=_next_month_start_utc())
        ],
        source_label="手動 / 每月倒數",
        status_text=err or "可設定 GitHub Token 或使用本機 gh CLI",
        last_updated=now,
        auto_detected=detect_local_providers().get("copilot", False),
    )


# ---------- 6. Grok / xAI ----------
def fetch_grok(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["grok"]
    now = datetime.now(timezone.utc)
    api_key = secrets.get("grok_api_key", "").strip()
    status_text = ""
    plan = ""

    if api_key:
        try:
            _http_json("https://api.x.ai/v1/models", headers={"Authorization": f"Bearer {api_key}"})
            plan = "xAI API"
            status_text = "金鑰有效（可點 ⚡ 啟動計時，餘額請搭配手動額度）"
        except Exception as e:
            status_text = f"金鑰驗證失敗: {str(e)[:45]}"
    else:
        status_text = "可填 xAI API Key 或使用手動冷卻計時"

    manual = _build_manual_window(cfg, "grok", "冷卻視窗")
    return ProviderStatus(
        provider_id="grok",
        name=meta.name,
        short_name=meta.short_name,
        color=meta.color,
        plan=plan,
        windows=[manual] if manual else [],
        source_label="xAI API / 手動計時",
        status_text=status_text,
        last_updated=now,
        auto_detected=False,
    )


# ---------- 7. OpenRouter API ----------
def fetch_openrouter(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["openrouter"]
    now = datetime.now(timezone.utc)
    api_key = secrets.get("openrouter_api_key", "").strip()
    if not api_key:
        return ProviderStatus(
            provider_id="openrouter",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="需 API Key",
            error="請於設定填入 OpenRouter API Key",
            last_updated=now,
        )
    try:
        headers = {"Authorization": f"Bearer {api_key}"}
        key_data = (_http_json("https://openrouter.ai/api/v1/key", headers=headers)).get("data") or {}
        usage_usd = float(key_data.get("usage") or 0.0)
        limit_usd = key_data.get("limit")
        budget = float(limit_usd) if (limit_usd is not None and float(limit_usd) > 0) else float(
            (cfg.get("budgets_usd") or {}).get("openrouter", 20.0)
        )
        pct = (usage_usd / budget * 100.0) if budget > 0 else 0.0
        detail = f"${usage_usd:.2f} / ${budget:.2f}"
        label = "金鑰額度" if limit_usd else "累計花費"
        windows = [UsageWindow(label=label, used_percent=pct, resets_at=_next_month_start_utc(), detail=detail)]
        return ProviderStatus(
            provider_id="openrouter",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            plan="Free" if key_data.get("is_free_tier") else "Paid",
            windows=windows,
            source_label="OpenRouter 官方 API",
            last_updated=now,
        )
    except Exception as e:
        return ProviderStatus(
            provider_id="openrouter",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="OpenRouter API",
            error=f"查詢失敗: {str(e)[:50]}",
            last_updated=now,
        )


# ---------- 8. OpenAI API ----------
def fetch_openai_api(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["openai_api"]
    now = datetime.now(timezone.utc)
    api_key = secrets.get("openai_api_api_key", "").strip()
    if not api_key:
        return ProviderStatus(
            provider_id="openai_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="需 API Key",
            error="請於設定填入 OpenAI Admin API Key",
            last_updated=now,
        )
    try:
        month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc)
        start_ts = int(month_start.timestamp())
        url = f"https://api.openai.com/v1/organization/costs?start_time={start_ts}&bucket_width=1d&limit=31"
        data = _http_json(url, headers={"Authorization": f"Bearer {api_key}"})
        total_usd = 0.0
        for bucket in data.get("data") or []:
            for r in bucket.get("results") or []:
                amt = (r.get("amount") or {}).get("value")
                if amt is not None:
                    total_usd += float(amt)
        budget = float((cfg.get("budgets_usd") or {}).get("openai_api", 20.0))
        pct = (total_usd / budget * 100.0) if budget > 0 else 0.0
        return ProviderStatus(
            provider_id="openai_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            plan="API",
            windows=[
                UsageWindow(
                    label="本月花費",
                    used_percent=pct,
                    resets_at=_next_month_start_utc(),
                    detail=f"${total_usd:.2f} / ${budget:.2f}",
                )
            ],
            source_label="OpenAI Costs API",
            last_updated=now,
        )
    except urllib.error.HTTPError as e:
        msg = "需要 Admin Key (sk-admin-...) 才能查帳單" if e.code in (401, 403) else f"HTTP {e.code}"
        return ProviderStatus(
            provider_id="openai_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="OpenAI API",
            error=msg,
            last_updated=now,
        )
    except Exception as e:
        return ProviderStatus(
            provider_id="openai_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="OpenAI API",
            error=f"查詢失敗: {str(e)[:50]}",
            last_updated=now,
        )


# ---------- 9. Anthropic API ----------
def fetch_anthropic_api(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["anthropic_api"]
    now = datetime.now(timezone.utc)
    api_key = secrets.get("anthropic_api_api_key", "").strip()
    if not api_key:
        return ProviderStatus(
            provider_id="anthropic_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="需 API Key",
            error="請於設定填入 Anthropic Admin API Key",
            last_updated=now,
        )
    try:
        month_start = datetime(now.year, now.month, 1, tzinfo=timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        end_iso = now.strftime("%Y-%m-%dT%H:%M:%SZ")
        url = (
            "https://api.anthropic.com/v1/organizations/cost_report"
            f"?starting_at={month_start}&ending_at={end_iso}&bucket_width=1d"
        )
        data = _http_json(
            url,
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
            },
        )
        total_usd = 0.0
        for bucket in data.get("data") or []:
            for r in bucket.get("results") or []:
                amt = r.get("amount")
                if amt is not None:
                    # Anthropic cost_report returns cents as string or decimal USD depending on version
                    total_usd += float(amt) / 100.0
        budget = float((cfg.get("budgets_usd") or {}).get("anthropic_api", 20.0))
        pct = (total_usd / budget * 100.0) if budget > 0 else 0.0
        return ProviderStatus(
            provider_id="anthropic_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            plan="API",
            windows=[
                UsageWindow(
                    label="本月花費",
                    used_percent=pct,
                    resets_at=_next_month_start_utc(),
                    detail=f"${total_usd:.2f} / ${budget:.2f}",
                )
            ],
            source_label="Anthropic Cost API",
            last_updated=now,
        )
    except urllib.error.HTTPError as e:
        msg = "需要 Admin Key (sk-ant-admin...) 才能查帳單" if e.code in (401, 403) else f"HTTP {e.code}"
        return ProviderStatus(
            provider_id="anthropic_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="Anthropic API",
            error=msg,
            last_updated=now,
        )
    except Exception as e:
        return ProviderStatus(
            provider_id="anthropic_api",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            source_label="Anthropic API",
            error=f"查詢失敗: {str(e)[:50]}",
            last_updated=now,
        )


# ---------- 10. Custom / Manual ----------
def fetch_custom(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["custom"]
    now = datetime.now(timezone.utc)
    entry = (cfg.get("manual_entries") or {}).get("custom") or {}
    custom_name = str(entry.get("custom_name") or meta.name).strip() or meta.name
    win = _build_manual_window(cfg, "custom", "手動冷卻")
    if not win:
        win = UsageWindow(label="手動冷卻", used_percent=0.0, resets_at=None, detail="請點 ⚡ 開始計時或至設定調整")
    return ProviderStatus(
        provider_id="custom",
        name=custom_name,
        short_name=custom_name[:10],
        color=meta.color,
        plan="手動",
        windows=[win],
        source_label="手動計時",
        last_updated=now,
    )


FETCHERS = {
    "codex": fetch_codex,
    "claude": fetch_claude,
    "cursor": fetch_cursor,
    "gemini": fetch_gemini,
    "copilot": fetch_copilot,
    "grok": fetch_grok,
    "openrouter": fetch_openrouter,
    "openai_api": fetch_openai_api,
    "anthropic_api": fetch_anthropic_api,
    "custom": fetch_custom,
}


def fetch_provider(provider_id: str, cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    fn = FETCHERS.get(provider_id)
    if not fn:
        meta = PROVIDER_MAP[provider_id]
        return ProviderStatus(provider_id=provider_id, name=meta.name, short_name=meta.short_name, color=meta.color, error="不支援的服務")
    return fn(cfg, secrets)
