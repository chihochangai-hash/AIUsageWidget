from __future__ import annotations

import json
import shutil
import subprocess
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from typing import Any

from config import save_config
from models import TAIPEI_TZ

CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


def can_warmup(provider_id: str, secrets: dict[str, str]) -> tuple[bool, str]:
    """Return (supported, tooltip_text) for the 'send short prompt to start cooldown' button."""
    if provider_id == "claude":
        if shutil.which("claude"):
            return True, "透過 claude CLI 送出短訊，提前啟動 5 小時冷卻計時（會消耗極少量額度）"
        return False, "未偵測到 claude CLI，無法自動送出短訊"
    if provider_id == "codex":
        if shutil.which("codex"):
            return True, "透過 codex CLI 送出短訊，提前啟動冷卻計時（會消耗極少量額度）"
        return False, "未偵測到 codex CLI，無法自動送出短訊"
    if provider_id == "gemini":
        if shutil.which("gemini"):
            return True, "透過 gemini CLI 送出短訊啟動計時（會消耗極少量額度）"
        if secrets.get("gemini_api_key", "").strip():
            return True, "透過 Gemini API Key 送出極短測試請求（會消耗極少量額度）"
        return False, "未安裝 gemini CLI 且未填 Gemini API Key"
    if provider_id == "openai_api":
        if secrets.get("openai_api_api_key", "").strip():
            return True, "透過 OpenAI API 送出 1-token 短訊（會消耗極少量額度）"
        return False, "請先於設定填入 OpenAI API Key"
    if provider_id == "anthropic_api":
        if secrets.get("anthropic_api_api_key", "").strip():
            return True, "透過 Anthropic API 送出 1-token 短訊（會消耗極少量額度）"
        return False, "請先於設定填入 Anthropic API Key"
    if provider_id == "openrouter":
        if secrets.get("openrouter_api_key", "").strip():
            return True, "透過 OpenRouter API 送出 1-token 短訊（會消耗極少量額度）"
        return False, "請先於設定填入 OpenRouter API Key"
    if provider_id == "grok":
        if secrets.get("grok_api_key", "").strip():
            return True, "透過 xAI API 送出 1-token 短訊（會消耗極少量額度）"
        return False, "請先於設定填入 xAI API Key"
    if provider_id == "custom":
        return True, "立即重設並啟動此手動冷卻倒數計時"
    if provider_id == "cursor":
        return False, "Cursor 無公開 CLI/API 可從外部送出短訊啟動計時"
    if provider_id == "copilot":
        return False, "GitHub Copilot 無外部短訊啟動計時介面（按月曆 1 日自動重置）"
    return False, "此服務不支援自動送出短訊"


def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 20) -> None:
    data = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "User-Agent": "AIUsageWidget/1.0"}
    req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        resp.read(256)


def run_warmup(provider_id: str, prompt: str, cfg: dict[str, Any], secrets: dict[str, str]) -> tuple[bool, str]:
    """Send a tiny prompt (hidden, no console flash) to start rate-limit window early."""
    text = (prompt or "hi").strip() or "hi"
    ts_str = datetime.now(TAIPEI_TZ).strftime("%H:%M")

    try:
        if provider_id == "custom":
            entries = cfg.setdefault("manual_entries", {})
            entry = entries.setdefault("custom", {})
            hours = float(entry.get("cooldown_hours") or 5.0)
            entry["reset_at_ts"] = (datetime.now(timezone.utc) + timedelta(hours=hours)).timestamp()
            entry["used"] = 0
            save_config(cfg)
            return True, f"已於 {ts_str} 啟動 {hours:g}h 倒數"

        if provider_id == "claude":
            exe = shutil.which("claude")
            if not exe:
                return False, "找不到 claude CLI"
            res = subprocess.run(
                [exe, "-p", text],
                capture_output=True,
                text=True,
                timeout=45,
                creationflags=CREATE_NO_WINDOW,
            )
            if res.returncode == 0:
                return True, f"已於 {ts_str} 透過 claude CLI 送出短訊"
            err = (res.stderr or res.stdout or "").strip().splitlines()
            return False, f"claude CLI 失敗: {(err[0] if err else res.returncode)}"[:70]

        if provider_id == "codex":
            exe = shutil.which("codex")
            if not exe:
                return False, "找不到 codex CLI"
            res = subprocess.run(
                [exe, "exec", text],
                capture_output=True,
                text=True,
                timeout=45,
                creationflags=CREATE_NO_WINDOW,
            )
            if res.returncode == 0:
                return True, f"已於 {ts_str} 透過 codex CLI 送出短訊"
            err = (res.stderr or res.stdout or "").strip().splitlines()
            return False, f"codex CLI 失敗: {(err[0] if err else res.returncode)}"[:70]

        if provider_id == "gemini":
            exe = shutil.which("gemini")
            if exe:
                res = subprocess.run(
                    [exe, "-p", text],
                    capture_output=True,
                    text=True,
                    timeout=45,
                    creationflags=CREATE_NO_WINDOW,
                )
                if res.returncode == 0:
                    return True, f"已於 {ts_str} 透過 gemini CLI 送出短訊"
            key = secrets.get("gemini_api_key", "").strip()
            if key:
                _post_json(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={key}",
                    {},
                    {
                        "contents": [{"parts": [{"text": text}]}],
                        "generationConfig": {"maxOutputTokens": 1},
                    },
                )
                return True, f"已於 {ts_str} 透過 Gemini API 送出短訊"
            return False, "無可用的 gemini CLI 或 API Key"

        if provider_id == "openai_api":
            key = secrets.get("openai_api_api_key", "").strip()
            if not key:
                return False, "未設定 OpenAI API Key"
            _post_json(
                "https://api.openai.com/v1/chat/completions",
                {"Authorization": f"Bearer {key}"},
                {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": text}], "max_tokens": 1},
            )
            return True, f"已於 {ts_str} 透過 OpenAI API 送出短訊"

        if provider_id == "anthropic_api":
            key = secrets.get("anthropic_api_api_key", "").strip()
            if not key:
                return False, "未設定 Anthropic API Key"
            _post_json(
                "https://api.anthropic.com/v1/messages",
                {"x-api-key": key, "anthropic-version": "2023-06-01"},
                {"model": "claude-3-5-haiku-latest", "max_tokens": 1, "messages": [{"role": "user", "content": text}]},
            )
            return True, f"已於 {ts_str} 透過 Anthropic API 送出短訊"

        if provider_id == "openrouter":
            key = secrets.get("openrouter_api_key", "").strip()
            if not key:
                return False, "未設定 OpenRouter API Key"
            _post_json(
                "https://openrouter.ai/api/v1/chat/completions",
                {"Authorization": f"Bearer {key}"},
                {"model": "openai/gpt-4o-mini", "messages": [{"role": "user", "content": text}], "max_tokens": 1},
            )
            return True, f"已於 {ts_str} 透過 OpenRouter 送出短訊"

        if provider_id == "grok":
            key = secrets.get("grok_api_key", "").strip()
            if not key:
                return False, "未設定 xAI API Key"
            _post_json(
                "https://api.x.ai/v1/chat/completions",
                {"Authorization": f"Bearer {key}"},
                {"model": "grok-3-mini", "messages": [{"role": "user", "content": text}], "max_tokens": 1},
            )
            return True, f"已於 {ts_str} 透過 xAI API 送出短訊"

        return False, "此服務不支援自動送出短訊"
    except urllib.error.HTTPError as e:
        return False, f"HTTP {e.code}（請檢查金鑰權限）"
    except subprocess.TimeoutExpired:
        return False, "CLI 回應逾時（請確認已登入）"
    except Exception as e:
        return False, f"送出失敗: {str(e)[:55]}"
