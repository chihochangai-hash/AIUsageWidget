from __future__ import annotations

import base64
import ctypes
import ctypes.wintypes
import json
import os
import sys
import winreg
from pathlib import Path
from typing import Any

APP_NAME = "AIUsageWidget"
RUN_REG_PATH = r"Software\Microsoft\Windows\CurrentVersion\Run"


def get_app_data_dir() -> Path:
    base = os.environ.get("LOCALAPPDATA") or str(Path.home() / "AppData" / "Local")
    d = Path(base) / APP_NAME
    d.mkdir(parents=True, exist_ok=True)
    return d


CONFIG_PATH = get_app_data_dir() / "config.json"
SECRETS_PATH = get_app_data_dir() / "secrets.dpapi.json"
LOG_PATH = get_app_data_dir() / "app.log"


# ---- Windows DPAPI encryption (current user scope, never leaves PC) ----
class _DATA_BLOB(ctypes.Structure):
    _fields_ = [
        ("cbData", ctypes.wintypes.DWORD),
        ("pbData", ctypes.POINTER(ctypes.c_char)),
    ]


_crypt32 = ctypes.windll.crypt32
_kernel32 = ctypes.windll.kernel32
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


def dpapi_encrypt(plaintext: str) -> str:
    if not plaintext:
        return ""
    raw = plaintext.encode("utf-8")
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptProtectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        raise OSError("Windows DPAPI CryptProtectData failed")
    try:
        encrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return base64.b64encode(encrypted).decode("ascii")
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def dpapi_decrypt(b64_cipher: str) -> str:
    if not b64_cipher:
        return ""
    raw = base64.b64decode(b64_cipher.encode("ascii"))
    in_buf = ctypes.create_string_buffer(raw, len(raw))
    in_blob = _DATA_BLOB(len(raw), ctypes.cast(in_buf, ctypes.POINTER(ctypes.c_char)))
    out_blob = _DATA_BLOB()
    ok = _crypt32.CryptUnprotectData(
        ctypes.byref(in_blob),
        None,
        None,
        None,
        None,
        _CRYPTPROTECT_UI_FORBIDDEN,
        ctypes.byref(out_blob),
    )
    if not ok:
        return ""
    try:
        decrypted = ctypes.string_at(out_blob.pbData, out_blob.cbData)
        return decrypted.decode("utf-8")
    finally:
        _kernel32.LocalFree(out_blob.pbData)


def load_secrets() -> dict[str, str]:
    if not SECRETS_PATH.exists():
        return {}
    try:
        data = json.loads(SECRETS_PATH.read_text(encoding="utf-8"))
        out: dict[str, str] = {}
        for k, v in data.items():
            if isinstance(v, str) and v:
                out[k] = dpapi_decrypt(v)
        return out
    except Exception:
        return {}


def save_secrets(secrets: dict[str, str]) -> None:
    enc: dict[str, str] = {}
    for k, v in secrets.items():
        v_clean = (v or "").strip()
        if v_clean:
            enc[k] = dpapi_encrypt(v_clean)
    SECRETS_PATH.write_text(json.dumps(enc, indent=2), encoding="utf-8")


# ---- App Config ----
DEFAULT_CONFIG: dict[str, Any] = {
    "initialized": False,
    "language": "zh-TW",
    "enabled_providers": {},
    "refresh_interval_min": 3,
    "opacity": 0.92,
    "compact_mode": False,
    "percent_display_mode": "remaining",  # "remaining" | "used"
    "collapse_on_click_outside": True,
    "start_with_windows": False,
    "orb_pos": None,  # [x, y] or None
    "warmup_prompt": "hi",
    "missed_job_policy": "ask",  # "ask" | "run_once" | "skip"
    "keep_awake_for_uia_jobs": True,
    "auto_warmup": {
        # provider_id -> {"enabled": False, "time": "08:00", "last_date": ""}
    },
    "budgets_usd": {
        "openai_api": 20.0,
        "anthropic_api": 20.0,
        "openrouter": 20.0,
        "grok": 20.0,
    },
    "copilot_use_gh_cli": True,
    "orb_pinned_providers": [],  # empty = track all enabled providers on the floating orb
    "gemini_account_mode": "all",  # "all" | "follow" | "single"
    "gemini_selected_account": "",
    "gemini_monitored_accounts": [],  # empty = all enabled Cockpit accounts
    "manual_entries": {
        "custom": {
            "custom_name": "自訂 AI 服務",
            "used": 0,
            "limit": 50,
            "unit": "次",
            "cooldown_hours": 5.0,
            "reset_at_ts": 0.0,
        }
    },
}


def load_config(auto_detected_ids: list[str] | None = None) -> dict[str, Any]:
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    if CONFIG_PATH.exists():
        try:
            saved = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
            if isinstance(saved, dict):
                for k, v in saved.items():
                    if isinstance(v, dict) and isinstance(cfg.get(k), dict):
                        cfg[k].update(v)
                    else:
                        cfg[k] = v
        except Exception:
            pass

    if not cfg.get("initialized"):
        enabled = {}
        for pid in (auto_detected_ids or []):
            enabled[pid] = True
        cfg["enabled_providers"] = enabled
        cfg["initialized"] = True
        save_config(cfg)

    return cfg


def save_config(cfg: dict[str, Any]) -> None:
    CONFIG_PATH.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


def get_startup_command() -> str:
    if getattr(sys, "frozen", False):
        return f'"{sys.executable}"'
    pythonw = Path(sys.executable).with_name("pythonw.exe")
    exe = str(pythonw) if pythonw.exists() else sys.executable
    main_script = str(Path(__file__).resolve().parent / "main.py")
    return f'"{exe}" "{main_script}"'


def set_start_with_windows(enabled: bool) -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_SET_VALUE) as key:
            if enabled:
                winreg.SetValueEx(key, APP_NAME, 0, winreg.REG_SZ, get_startup_command())
            else:
                try:
                    winreg.DeleteValue(key, APP_NAME)
                except FileNotFoundError:
                    pass
        return True
    except Exception:
        return False


def is_start_with_windows_enabled() -> bool:
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_REG_PATH, 0, winreg.KEY_READ) as key:
            val, _ = winreg.QueryValueEx(key, APP_NAME)
            return bool(val)
    except Exception:
        return False
