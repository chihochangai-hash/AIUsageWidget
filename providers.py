from __future__ import annotations

import base64
from concurrent.futures import ThreadPoolExecutor, as_completed
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import shutil
import sqlite3
import subprocess
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
import webbrowser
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
        source_summary="自動讀取 Antigravity Cockpit / IDE 帳號配額與冷卻，或 Gemini API 金鑰",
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
        (home / ".antigravity_cockpit" / "accounts.json").exists()
        or (home / ".antigravity_tools" / "accounts.json").exists()
        or (appdata / "Antigravity" / "User" / "globalStorage" / "state.vscdb").exists()
        or (home / ".gemini" / "oauth_creds.json").exists()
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
_ANTIGRAVITY_TOKEN_URL = "https://oauth2.googleapis.com/token"
_ANTIGRAVITY_AUTH_URL = "https://accounts.google.com/o/oauth2/v2/auth"
_ANTIGRAVITY_USERINFO_URL = "https://www.googleapis.com/oauth2/v2/userinfo"
_ANTIGRAVITY_OAUTH_SCOPES = (
    "https://www.googleapis.com/auth/cloud-platform",
    "https://www.googleapis.com/auth/userinfo.email",
    "https://www.googleapis.com/auth/userinfo.profile",
    "https://www.googleapis.com/auth/cclog",
    "https://www.googleapis.com/auth/experimentsandconfigs",
)
_ANTIGRAVITY_OAUTH_CLIENT_CACHE: Optional[tuple[str, str]] = None


def _get_antigravity_oauth_client() -> tuple[str, str]:
    """Read Google OAuth client_id/client_secret from local Antigravity Cockpit extension or env vars."""
    global _ANTIGRAVITY_OAUTH_CLIENT_CACHE
    if _ANTIGRAVITY_OAUTH_CLIENT_CACHE:
        return _ANTIGRAVITY_OAUTH_CLIENT_CACHE

    cid = os.environ.get("ANTIGRAVITY_CLIENT_ID", "").strip()
    csec = os.environ.get("ANTIGRAVITY_CLIENT_SECRET", "").strip()
    if cid and csec:
        _ANTIGRAVITY_OAUTH_CLIENT_CACHE = (cid, csec)
        return cid, csec

    import re

    home = Path.home()
    ext_roots = (
        home / ".antigravity" / "extensions",
        home / ".vscode" / "extensions",
    )
    for root in ext_roots:
        if not root.exists():
            continue
        for ext_dir in sorted(root.glob("*cockpit*"), reverse=True):
            cfile = ext_dir / "out" / "constants.js"
            if not cfile.exists():
                continue
            try:
                text = cfile.read_text(encoding="utf-8", errors="ignore")
                m_id = re.search(r'CLIENT_ID\s*=\s*["\']([^"\']+)["\']', text)
                m_sec = re.search(r'CLIENT_SECRET\s*=\s*["\']([^"\']+)["\']', text)
                if m_id and m_sec:
                    _ANTIGRAVITY_OAUTH_CLIENT_CACHE = (m_id.group(1), m_sec.group(1))
                    return _ANTIGRAVITY_OAUTH_CLIENT_CACHE
            except Exception:
                continue

    return "", ""
_ANTIGRAVITY_USER_AGENT = "Antigravity/4.1.29 (Windows NT 10.0; Win64; x64) Chrome/132.0.6834.160 Electron/39.2.3"
_ANTIGRAVITY_LOAD_CODE_ASSIST_ENDPOINTS = (
    "https://daily-cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
    "https://cloudcode-pa.googleapis.com/v1internal:loadCodeAssist",
    "https://daily-cloudcode-pa.sandbox.googleapis.com/v1internal:loadCodeAssist",
)
_ANTIGRAVITY_QUOTA_ENDPOINTS = (
    "https://daily-cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels",
    "https://cloudcode-pa.googleapis.com/v1internal:fetchAvailableModels",
    "https://daily-cloudcode-pa.sandbox.googleapis.com/v1internal:fetchAvailableModels",
)
_ANTIGRAVITY_TOKEN_CACHE: dict[str, tuple[str, float]] = {}


def _pb_read_varint(buf: bytes, off: int) -> tuple[int, int]:
    res = 0
    shift = 0
    while off < len(buf):
        b = buf[off]
        off += 1
        res |= (b & 0x7F) << shift
        if not (b & 0x80):
            break
        shift += 7
    return res, off


def _pb_get_field(buf: bytes, target_field: int) -> Any:
    off = 0
    while off < len(buf):
        tag, off = _pb_read_varint(buf, off)
        wire = tag & 7
        fnum = tag >> 3
        if wire == 2:
            ln, off = _pb_read_varint(buf, off)
            val = buf[off : off + ln]
            off += ln
            if fnum == target_field:
                return val
        elif wire == 0:
            val, off = _pb_read_varint(buf, off)
            if fnum == target_field:
                return val
        elif wire == 1:
            off += 8
        elif wire == 5:
            off += 4
        else:
            break
    return None


def _load_antigravity_vscdb_token() -> Optional[dict[str, Any]]:
    db_path = Path(os.environ.get("APPDATA", "")) / "Antigravity" / "User" / "globalStorage" / "state.vscdb"
    if not db_path.exists():
        return None
    try:
        con = sqlite3.connect(f"file:{db_path}?mode=ro", uri=True)
        cur = con.cursor()
        rows = dict(
            cur.execute(
                "SELECT key, value FROM ItemTable WHERE key IN ('antigravityUnifiedStateSync.oauthToken', 'antigravityAuthStatus')"
            ).fetchall()
        )
        con.close()
    except Exception:
        return None

    raw_b64 = rows.get("antigravityUnifiedStateSync.oauthToken")
    if not raw_b64 or not isinstance(raw_b64, str):
        return None

    try:
        outer = base64.b64decode(raw_b64)
        inner = _pb_get_field(outer, 1)
        if not isinstance(inner, (bytes, bytearray)):
            return None
        f2 = _pb_get_field(inner, 2)
        if not isinstance(f2, (bytes, bytearray)):
            return None
        inner2_f1 = _pb_get_field(f2, 1)
        oauth_b64 = (inner2_f1 if isinstance(inner2_f1, (bytes, bytearray)) else f2).decode("utf-8", errors="ignore").strip()
        if not oauth_b64:
            return None
        pad = "=" * (-len(oauth_b64) % 4)
        oauth = base64.b64decode(oauth_b64 + pad)
        at_b = _pb_get_field(oauth, 1)
        rt_b = _pb_get_field(oauth, 3)
        ts_b = _pb_get_field(oauth, 4)
        access_token = at_b.decode("utf-8", errors="ignore").strip() if isinstance(at_b, (bytes, bytearray)) else ""
        refresh_token = rt_b.decode("utf-8", errors="ignore").strip() if isinstance(rt_b, (bytes, bytearray)) else ""
        expiry = _pb_get_field(ts_b, 1) if isinstance(ts_b, (bytes, bytearray)) else 0
        if not access_token and not refresh_token:
            return None
        email = ""
        raw_auth = rows.get("antigravityAuthStatus")
        if raw_auth and isinstance(raw_auth, str):
            try:
                auth_obj = json.loads(raw_auth) or {}
                if isinstance(auth_obj, dict):
                    email = str(auth_obj.get("email") or "").strip()
            except Exception:
                pass
        return {
            "source": "Antigravity IDE",
            "email": email,
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expiry": float(expiry or 0),
        }
    except Exception:
        return None


def _get_cockpit_data_dir() -> Optional[Path]:
    home = Path.home()
    for base_dir in (home / ".antigravity_cockpit", home / ".antigravity_tools"):
        if (base_dir / "accounts.json").exists() and (base_dir / "accounts").exists():
            return base_dir
    return None


def list_antigravity_accounts() -> list[dict[str, Any]]:
    """Return all Antigravity Cockpit accounts, including those with missing/corrupt token files."""
    base_dir = _get_cockpit_data_dir()
    if not base_dir:
        return []
    index_file = base_dir / "accounts.json"
    accounts_dir = base_dir / "accounts"
    try:
        idx = json.loads(index_file.read_text(encoding="utf-8"))
    except Exception:
        return []

    current_id = str(idx.get("current_account_id") or "")
    index_meta: dict[str, dict[str, Any]] = {}
    ordered_ids: list[str] = []
    if current_id:
        ordered_ids.append(current_id)
    for item in idx.get("accounts") or []:
        aid = str(item.get("id") or "")
        if aid:
            index_meta[aid] = item
            if aid not in ordered_ids:
                ordered_ids.append(aid)
    for fpath in sorted(accounts_dir.glob("*.json")):
        aid = fpath.stem
        if aid not in ordered_ids:
            ordered_ids.append(aid)

    seen: set[str] = set()
    result: list[dict[str, Any]] = []
    for aid in ordered_ids:
        if aid in seen:
            continue
        seen.add(aid)
        acc_file = accounts_dir / f"{aid}.json"
        meta_item = index_meta.get(aid) or {}
        email = str(meta_item.get("email") or "").strip()
        name = str(meta_item.get("name") or "").strip()
        needs_login = False

        if acc_file.exists():
            try:
                raw = acc_file.read_text(encoding="utf-8").strip()
                if not raw:
                    needs_login = True
                else:
                    acc = json.loads(raw)
                    if acc.get("disabled"):
                        continue
                    tok = acc.get("token") or {}
                    email = str(acc.get("email") or tok.get("email") or email or aid).strip()
                    name = str(acc.get("name") or name).strip()
                    if not tok.get("access_token") and not tok.get("refresh_token"):
                        needs_login = True
            except Exception:
                needs_login = True
        else:
            needs_login = True

        if not email:
            continue

        result.append(
            {
                "id": aid,
                "email": email,
                "name": name,
                "is_current": aid == current_id,
                "needs_login": needs_login,
            }
        )
    return result


def add_antigravity_account_oauth(timeout_sec: int = 180) -> tuple[bool, str]:
    """Run local Google OAuth callback server (same as Cockpit) to add or repair an account."""
    result_box: dict[str, Any] = {"code": None, "error": None}
    done_evt = threading.Event()

    class _CallbackHandler(BaseHTTPRequestHandler):
        def log_message(self, format: str, *args: Any) -> None:
            return

        def do_GET(self) -> None:  # noqa: N802
            parsed = urllib.parse.urlparse(self.path)
            if parsed.path == "/favicon.ico":
                self.send_response(404)
                self.end_headers()
                return
            if parsed.path == "/oauth-callback":
                qs = urllib.parse.parse_qs(parsed.query)
                code = (qs.get("code") or [""])[0]
                err = (qs.get("error") or [""])[0]
                if code:
                    result_box["code"] = code
                    body = (
                        "<html><meta charset='utf-8'><body style='font-family:sans-serif;background:#0f172a;color:#f8fafc;text-align:center;padding:48px;'>"
                        "<h2>授權成功！</h2><p>已將帳號加入 AIUsageWidget / Antigravity Cockpit，此分頁可關閉。</p>"
                        "<script>setTimeout(function(){window.close();}, 1800);</script></body></html>"
                    ).encode("utf-8")
                    self.send_response(200)
                else:
                    result_box["error"] = err or "未收到授權碼"
                    body = (
                        f"<html><meta charset='utf-8'><body style='font-family:sans-serif;padding:40px;'>"
                        f"<h2>授權失敗</h2><p>{result_box['error']}</p></body></html>"
                    ).encode("utf-8")
                    self.send_response(400)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                done_evt.set()
                return
            self.send_response(404)
            self.end_headers()

    try:
        server = HTTPServer(("127.0.0.1", 0), _CallbackHandler)
    except Exception as e:
        return False, f"無法啟動本機 OAuth 服務: {str(e)[:50]}"

    port = server.server_address[1]
    redirect_uri = f"http://127.0.0.1:{port}/oauth-callback"
    server.timeout = 1.0

    def _serve() -> None:
        deadline = time.time() + timeout_sec
        while not done_evt.is_set() and time.time() < deadline:
            server.handle_request()
        try:
            server.server_close()
        except Exception:
            pass

    th = threading.Thread(target=_serve, daemon=True)
    th.start()

    client_id, client_secret = _get_antigravity_oauth_client()
    if not client_id or not client_secret:
        return False, "找不到本機 Antigravity Cockpit 外掛的 OAuth 設定"

    params = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "redirect_uri": redirect_uri,
            "response_type": "code",
            "scope": " ".join(_ANTIGRAVITY_OAUTH_SCOPES),
            "access_type": "offline",
            "prompt": "consent",
            "include_granted_scopes": "true",
        }
    )
    auth_url = f"{_ANTIGRAVITY_AUTH_URL}?{params}"
    webbrowser.open(auth_url)

    done_evt.wait(timeout=timeout_sec)
    if not result_box["code"]:
        return False, result_box["error"] or "授權逾時或已取消"

    try:
        token_body = urllib.parse.urlencode(
            {
                "client_id": client_id,
                "client_secret": client_secret,
                "code": result_box["code"],
                "redirect_uri": redirect_uri,
                "grant_type": "authorization_code",
            }
        ).encode("utf-8")
        tok_data = _http_json(
            _ANTIGRAVITY_TOKEN_URL,
            headers={"Content-Type": "application/x-www-form-urlencoded"},
            method="POST",
            body=token_body,
        )
        access_token = str(tok_data.get("access_token") or "").strip()
        refresh_token = str(tok_data.get("refresh_token") or "").strip()
        expires_in = int(tok_data.get("expires_in") or 3600)
        if not access_token:
            return False, "Google 未回傳 access_token"

        userinfo = _http_json(
            _ANTIGRAVITY_USERINFO_URL,
            headers={"Authorization": f"Bearer {access_token}"},
        )
        email = str(userinfo.get("email") or "").strip()
        name = str(userinfo.get("name") or "").strip()
        if not email:
            return False, "無法取得 Google 帳號 Email"

        # Save into ~/.antigravity_cockpit (shared with Antigravity Cockpit extension)
        base_dir = _get_cockpit_data_dir() or (Path.home() / ".antigravity_cockpit")
        accounts_dir = base_dir / "accounts"
        accounts_dir.mkdir(parents=True, exist_ok=True)
        index_file = base_dir / "accounts.json"

        idx: dict[str, Any] = {"accounts": [], "current_account_id": None}
        if index_file.exists():
            try:
                idx = json.loads(index_file.read_text(encoding="utf-8"))
            except Exception:
                pass
        idx_accounts = idx.get("accounts") or []

        now_ms = int(time.time() * 1000)
        existing_entry = next((a for a in idx_accounts if str(a.get("email") or "").lower() == email.lower()), None)
        if existing_entry and existing_entry.get("id"):
            account_id = str(existing_entry["id"])
            acc_file = accounts_dir / f"{account_id}.json"
            acc_obj: dict[str, Any] = {}
            if acc_file.exists():
                try:
                    raw = acc_file.read_text(encoding="utf-8").strip()
                    if raw:
                        acc_obj = json.loads(raw)
                except Exception:
                    acc_obj = {}
            if not acc_obj:
                acc_obj = {
                    "id": account_id,
                    "email": email,
                    "name": name,
                    "created_at": existing_entry.get("created_at") or now_ms,
                    "disabled": False,
                }
            # Preserve existing refresh_token if Google didn't return a new one
            if not refresh_token:
                refresh_token = str((acc_obj.get("token") or {}).get("refresh_token") or "")
        else:
            account_id = str(uuid.uuid4())
            acc_obj = {
                "id": account_id,
                "email": email,
                "name": name,
                "created_at": now_ms,
                "disabled": False,
            }
            idx_accounts.append(
                {
                    "id": account_id,
                    "email": email,
                    "name": name,
                    "created_at": now_ms,
                    "last_used": now_ms,
                }
            )
            if not idx.get("current_account_id"):
                idx["current_account_id"] = account_id

        acc_obj["email"] = email
        acc_obj["name"] = name or acc_obj.get("name") or ""
        acc_obj["disabled"] = False
        acc_obj["last_used"] = now_ms
        acc_obj["token"] = {
            "access_token": access_token,
            "refresh_token": refresh_token,
            "expiry_timestamp": int(time.time()) + expires_in,
            "email": email,
        }

        for a in idx_accounts:
            if str(a.get("id") or "") == account_id:
                a["name"] = acc_obj["name"]
                a["last_used"] = now_ms
        idx["accounts"] = idx_accounts

        (accounts_dir / f"{account_id}.json").write_text(
            json.dumps(acc_obj, indent=2, ensure_ascii=False), encoding="utf-8"
        )
        index_file.write_text(json.dumps(idx, indent=2, ensure_ascii=False), encoding="utf-8")

        if refresh_token:
            _ANTIGRAVITY_TOKEN_CACHE[refresh_token] = (access_token, time.time() + expires_in)
        return True, f"已新增／更新帳號：{email}"
    except Exception as e:
        return False, f"新增帳號失敗: {str(e)[:60]}"


def switch_antigravity_cockpit_account(account_id: str) -> tuple[bool, str]:
    """Switch active current_account_id in ~/.antigravity_cockpit/accounts.json."""
    base_dir = _get_cockpit_data_dir()
    if not base_dir:
        return False, "找不到 Antigravity Cockpit 帳號資料夾"
    index_file = base_dir / "accounts.json"
    acc_file = base_dir / "accounts" / f"{account_id}.json"
    if not acc_file.exists():
        return False, "找不到指定帳號檔案"
    try:
        idx = json.loads(index_file.read_text(encoding="utf-8"))
        idx["current_account_id"] = account_id
        now_ts = int(time.time())
        for item in idx.get("accounts") or []:
            if str(item.get("id") or "") == account_id:
                item["last_used"] = now_ts
        index_file.write_text(json.dumps(idx, indent=2, ensure_ascii=False), encoding="utf-8")

        acc = json.loads(acc_file.read_text(encoding="utf-8"))
        acc["last_used"] = now_ts
        acc_file.write_text(json.dumps(acc, indent=2, ensure_ascii=False), encoding="utf-8")
        email = str(acc.get("email") or account_id)
        return True, f"已切換 Cockpit 當前帳號：{email}"
    except Exception as e:
        return False, f"切換失敗: {str(e)[:50]}"


def _load_antigravity_cockpit_token(account_id: Optional[str] = None) -> Optional[dict[str, Any]]:
    base_dir = _get_cockpit_data_dir()
    if not base_dir:
        return None
    index_file = base_dir / "accounts.json"
    accounts_dir = base_dir / "accounts"
    try:
        idx = json.loads(index_file.read_text(encoding="utf-8"))
        accounts = idx.get("accounts") or []
        current_id = str(idx.get("current_account_id") or "")
        candidate_ids: list[str] = []
        if account_id:
            candidate_ids.append(str(account_id))
        else:
            if current_id:
                candidate_ids.append(current_id)
            for a in accounts:
                aid = str(a.get("id") or "")
                if aid and aid not in candidate_ids:
                    candidate_ids.append(aid)

        for aid in candidate_ids:
            acc_file = accounts_dir / f"{aid}.json"
            if not acc_file.exists():
                continue
            acc = json.loads(acc_file.read_text(encoding="utf-8"))
            if acc.get("disabled"):
                continue
            tok = acc.get("token") or {}
            access_token = str(tok.get("access_token") or "").strip()
            refresh_token = str(tok.get("refresh_token") or "").strip()
            if not access_token and not refresh_token:
                continue
            expiry = float(tok.get("expiry_timestamp") or 0)
            if expiry > 1e12:
                expiry = expiry / 1000.0
            email = str(acc.get("email") or tok.get("email") or "").strip()
            return {
                "id": aid,
                "is_current": aid == current_id,
                "source": "Antigravity Cockpit",
                "email": email,
                "access_token": access_token,
                "refresh_token": refresh_token,
                "expiry": expiry,
            }
    except Exception:
        return None
    return None


def _refresh_antigravity_token(refresh_token: str) -> tuple[str, float]:
    client_id, client_secret = _get_antigravity_oauth_client()
    if not client_id or not client_secret:
        raise ValueError("找不到本機 Antigravity Cockpit OAuth 設定")
    body = urllib.parse.urlencode(
        {
            "client_id": client_id,
            "client_secret": client_secret,
            "refresh_token": refresh_token,
            "grant_type": "refresh_token",
        }
    ).encode("utf-8")
    data = _http_json(
        _ANTIGRAVITY_TOKEN_URL,
        headers={"Content-Type": "application/x-www-form-urlencoded"},
        method="POST",
        body=body,
    )
    access_token = str(data.get("access_token") or "").strip()
    expires_in = float(data.get("expires_in") or 3600)
    if not access_token:
        raise ValueError("OAuth refresh 未回傳 access_token")
    expiry = time.time() + expires_in
    _ANTIGRAVITY_TOKEN_CACHE[refresh_token] = (access_token, expiry)
    return access_token, expiry


def _format_antigravity_tier(tier: Optional[str]) -> str:
    if not tier:
        return "Antigravity"
    t_low = tier.lower()
    if "ultra" in t_low:
        return "Ultra"
    if "pro" in t_low:
        return "Pro"
    if "free" in t_low:
        return "Free"
    return tier.replace("-tier", "").replace("_", " ").title()


def _classify_gemini_series(model_name: str) -> str:
    low = model_name.lower()
    if "pro" in low:
        return "Gemini Pro"
    if "image" in low or "banana" in low:
        return "Gemini Image"
    if "flash" in low:
        return "Gemini Flash"
    return "Gemini"


def _query_antigravity_quota(access_token: str) -> tuple[Optional[str], dict[str, Any]]:
    headers = {
        "Authorization": f"Bearer {access_token}",
        "User-Agent": _ANTIGRAVITY_USER_AGENT,
        "Content-Type": "application/json",
    }
    project_id: Optional[str] = None
    tier: Optional[str] = None
    for ep in _ANTIGRAVITY_LOAD_CODE_ASSIST_ENDPOINTS:
        try:
            res = _http_json(
                ep,
                headers=headers,
                method="POST",
                body=json.dumps({"metadata": {"ideType": "ANTIGRAVITY"}}).encode("utf-8"),
            )
            project_id = res.get("cloudaicompanionProject") or project_id
            paid_tier = res.get("paidTier") if isinstance(res.get("paidTier"), dict) else {}
            curr_tier = res.get("currentTier") if isinstance(res.get("currentTier"), dict) else {}
            tier = paid_tier.get("id") or curr_tier.get("id") or tier
            break
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise
            continue
        except Exception:
            continue

    final_project = project_id or "bamboo-precept-lgxtn"
    last_err: Optional[Exception] = None
    for ep in _ANTIGRAVITY_QUOTA_ENDPOINTS:
        try:
            res = _http_json(
                ep,
                headers=headers,
                method="POST",
                body=json.dumps({"project": final_project}).encode("utf-8"),
            )
            return tier, res
        except urllib.error.HTTPError as e:
            if e.code == 401:
                raise
            last_err = e
            continue
        except Exception as e:
            last_err = e
            continue
    if last_err:
        raise last_err
    return tier, {}


def _fetch_antigravity_single_cred(
    cred: dict[str, Any],
) -> tuple[Optional[str], list[UsageWindow], str]:
    """Fetch tier and Gemini usage windows for a single Antigravity credential dict."""
    access_token = cred["access_token"]
    refresh_token = cred["refresh_token"]
    expiry = float(cred.get("expiry") or 0)

    if refresh_token and refresh_token in _ANTIGRAVITY_TOKEN_CACHE:
        cached_tok, cached_exp = _ANTIGRAVITY_TOKEN_CACHE[refresh_token]
        if time.time() < cached_exp - 60:
            access_token = cached_tok
            expiry = cached_exp

    try:
        if (not access_token or (expiry > 0 and time.time() > expiry - 60)) and refresh_token:
            access_token, expiry = _refresh_antigravity_token(refresh_token)

        try:
            tier, quota_res = _query_antigravity_quota(access_token)
        except urllib.error.HTTPError as e:
            if e.code == 401 and refresh_token:
                access_token, expiry = _refresh_antigravity_token(refresh_token)
                tier, quota_res = _query_antigravity_quota(access_token)
            else:
                raise

        models_map = quota_res.get("models") if isinstance(quota_res, dict) else {}
        if not isinstance(models_map, dict) or not models_map:
            return tier, [], "未回傳模型配額"

        entries: list[tuple[str, str, float, Optional[datetime]]] = []
        for m_name, info in sorted(models_map.items()):
            if not isinstance(info, dict) or "gemini" not in m_name.lower():
                continue
            qi = info.get("quotaInfo")
            if not isinstance(qi, dict):
                continue
            rem_frac = qi.get("remainingFraction")
            reset_dt = _parse_dt(qi.get("resetTime"))
            if rem_frac is None:
                continue
            rem_pct = max(0.0, min(100.0, float(rem_frac) * 100.0))
            series = _classify_gemini_series(m_name)
            entries.append((series, m_name, rem_pct, reset_dt))

        if not entries:
            return tier, [], "無可用 Gemini 配額"

        pool_keys = {(round(rem, 1), rdt.isoformat() if rdt else "") for _, _, rem, rdt in entries}
        windows: list[UsageWindow] = []
        if len(pool_keys) == 1:
            rem_pct = entries[0][2]
            reset_dt = entries[0][3]
            used_pct = max(0.0, min(100.0, 100.0 - rem_pct))
            windows.append(
                UsageWindow(
                    label="Gemini 配額",
                    used_percent=used_pct,
                    resets_at=reset_dt,
                    detail=f"剩 {rem_pct:.0f}% ({len(entries)} 模型共用)",
                )
            )
        else:
            by_series: dict[str, list[tuple[str, float, Optional[datetime]]]] = {}
            for series, m_name, rem_pct, reset_dt in entries:
                by_series.setdefault(series, []).append((m_name, rem_pct, reset_dt))
            priority = {"Gemini Pro": 0, "Gemini Flash": 1, "Gemini": 2, "Gemini Image": 3}
            for series in sorted(by_series.keys(), key=lambda s: (priority.get(s, 9), s)):
                items = by_series[series]
                worst = min(items, key=lambda x: x[1])
                rem_pct = worst[1]
                reset_dt = worst[2]
                used_pct = max(0.0, min(100.0, 100.0 - rem_pct))
                windows.append(
                    UsageWindow(
                        label=series,
                        used_percent=used_pct,
                        resets_at=reset_dt,
                        detail=f"剩 {rem_pct:.0f}%",
                    )
                )
        return tier, windows[:3], ""
    except urllib.error.HTTPError as e:
        return None, [], f"HTTP {e.code}"
    except Exception as e:
        return None, [], str(e)[:40]


def _short_email_label(email: str, is_current: bool) -> str:
    base = email.split("@")[0] if "@" in email else email
    if len(base) > 16:
        base = base[:15] + "…"
    return f"★ {base}" if is_current else base


def _fetch_gemini_multi_accounts(cfg: dict[str, Any]) -> tuple[Optional[ProviderStatus], str]:
    meta = PROVIDER_MAP["gemini"]
    now = datetime.now(timezone.utc)
    accounts = list_antigravity_accounts()
    if not accounts:
        return None, ""

    monitored_ids = set(cfg.get("gemini_monitored_accounts") or [])
    if monitored_ids:
        target_accounts = [a for a in accounts if a["id"] in monitored_ids]
        if not target_accounts:
            target_accounts = accounts
    else:
        target_accounts = accounts

    def _query_one(acc_meta: dict[str, Any]) -> tuple[bool, str, UsageWindow]:
        lbl = _short_email_label(acc_meta["email"], acc_meta["is_current"])
        if acc_meta.get("needs_login"):
            return (
                acc_meta["is_current"],
                acc_meta["email"],
                UsageWindow(label=lbl, used_percent=None, resets_at=None, detail="憑證損毀(點➕重登)"),
            )
        cred = _load_antigravity_cockpit_token(account_id=acc_meta["id"])
        if not cred:
            return (
                acc_meta["is_current"],
                acc_meta["email"],
                UsageWindow(label=lbl, used_percent=None, resets_at=None, detail="無憑證(點➕重登)"),
            )
        tier, wins, err = _fetch_antigravity_single_cred(cred)
        tier_lbl = _format_antigravity_tier(tier) if tier else ""
        if wins:
            # Pick the most constrained window (highest used_percent)
            worst = max(wins, key=lambda w: w.used_percent if w.used_percent is not None else -1.0)
            used_pct = worst.used_percent if worst.used_percent is not None else 0.0
            rem_pct = max(0.0, min(100.0, 100.0 - used_pct))
            prefix = f"{tier_lbl} · " if tier_lbl else ""
            return (
                acc_meta["is_current"],
                acc_meta["email"],
                UsageWindow(
                    label=lbl,
                    used_percent=used_pct,
                    resets_at=worst.resets_at,
                    detail=f"{prefix}剩 {rem_pct:.0f}%",
                ),
            )
        return (
            acc_meta["is_current"],
            acc_meta["email"],
            UsageWindow(label=lbl, used_percent=None, resets_at=None, detail=err or "查詢失敗"),
        )

    rows: list[tuple[bool, str, UsageWindow]] = []
    max_workers = min(5, max(1, len(target_accounts)))
    with ThreadPoolExecutor(max_workers=max_workers) as ex:
        futs = [ex.submit(_query_one, a) for a in target_accounts]
        for fut in as_completed(futs):
            try:
                rows.append(fut.result())
            except Exception:
                continue

    if not rows:
        return None, "多帳號查詢無結果"

    # Sort: current account first, then lowest used_percent (most available), then email
    rows.sort(
        key=lambda r: (
            0 if r[0] else 1,
            r[2].used_percent if r[2].used_percent is not None else 999.0,
            r[1].lower(),
        )
    )
    windows = [r[2] for r in rows]
    avail_cnt = sum(1 for w in windows if w.used_percent is not None and w.used_percent < 100.0)
    return (
        ProviderStatus(
            provider_id="gemini",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            plan=f"多帳號 ({len(windows)})",
            windows=windows,
            source_label="Antigravity Cockpit 多帳號監控",
            status_text=f"★ 當前帳號 | 可用 {avail_cnt}/{len(windows)} 組",
            last_updated=now,
            auto_detected=True,
        ),
        "",
    )


def _fetch_gemini_from_antigravity(cfg: dict[str, Any]) -> tuple[Optional[ProviderStatus], str]:
    meta = PROVIDER_MAP["gemini"]
    now = datetime.now(timezone.utc)

    mode = str(cfg.get("gemini_account_mode") or "all")
    selected_id = str(cfg.get("gemini_selected_account") or "").strip()

    if mode == "all":
        multi_st, multi_err = _fetch_gemini_multi_accounts(cfg)
        if multi_st:
            return multi_st, ""
        # Fallback to single if no cockpit accounts directory
        if multi_err:
            return None, multi_err

    if mode == "single" and selected_id:
        cred = _load_antigravity_cockpit_token(account_id=selected_id)
    else:
        # "follow" mode: prefer active Antigravity IDE DB token if logged in, else Cockpit current account
        cred = _load_antigravity_vscdb_token() or _load_antigravity_cockpit_token()

    if not cred:
        return None, ""

    tier, windows, err = _fetch_antigravity_single_cred(cred)
    if not windows:
        return None, f"Antigravity {err}" if err else "Antigravity 查詢失敗"

    email = cred.get("email") or ""
    prefix = "★ " if cred.get("is_current") else ""
    status_text = f"帳號: {prefix}{email}" if email else ""
    return (
        ProviderStatus(
            provider_id="gemini",
            name=meta.name,
            short_name=meta.short_name,
            color=meta.color,
            plan=_format_antigravity_tier(tier),
            windows=windows,
            source_label=f"{cred['source']} 即時查詢",
            status_text=status_text,
            last_updated=now,
            auto_detected=True,
        ),
        "",
    )


def fetch_gemini(cfg: dict[str, Any], secrets: dict[str, str]) -> ProviderStatus:
    meta = PROVIDER_MAP["gemini"]
    now = datetime.now(timezone.utc)

    # 1. Antigravity Cockpit / IDE OAuth real-time quota & cooldown
    ag_status, ag_err = _fetch_gemini_from_antigravity(cfg)
    if ag_status:
        return ag_status

    api_key = secrets.get("gemini_api_key", "").strip()
    detected = detect_local_providers().get("gemini", False)
    plan = ""
    status_text = ag_err

    if api_key:
        try:
            _http_json(
                f"https://generativelanguage.googleapis.com/v1beta/models?pageSize=1&key={api_key}"
            )
            plan = "API Key"
            status_text = "金鑰有效（AI Studio 無公開剩餘額度 API）"
        except Exception as e:
            status_text = f"金鑰驗證失敗: {str(e)[:45]}"
    elif (Path.home() / ".gemini" / "antigravity").exists() and not status_text:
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
