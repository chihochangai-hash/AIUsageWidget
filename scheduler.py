from __future__ import annotations

import ctypes
import json
import os
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
import uuid
from dataclasses import asdict, dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

from config import get_app_data_dir
from models import ProviderStatus, TAIPEI_TZ

JOBS_PATH = get_app_data_dir() / "jobs.json"
JOB_LOGS_DIR = get_app_data_dir() / "job_logs"
JOB_LOGS_DIR.mkdir(parents=True, exist_ok=True)
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000)


_KEEP_AWAKE_ACTIVE = False


def set_keep_awake(enable: bool) -> bool:
    """Prevent Windows idle sleep/display lock while desktop UIA jobs are pending."""
    global _KEEP_AWAKE_ACTIVE
    if sys.platform != "win32":
        _KEEP_AWAKE_ACTIVE = False
        return False
    ES_CONTINUOUS = 0x80000000
    ES_SYSTEM_REQUIRED = 0x00000001
    ES_DISPLAY_REQUIRED = 0x00000002
    try:
        flags = (ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED) if enable else ES_CONTINUOUS
        ctypes.windll.kernel32.SetThreadExecutionState(flags)
        _KEEP_AWAKE_ACTIVE = bool(enable)
        return _KEEP_AWAKE_ACTIVE
    except Exception:
        return False


def is_windows_workstation_locked() -> bool:
    """Return True if Windows is currently on the lock screen / Winlogon desktop."""
    if sys.platform != "win32":
        return False
    try:
        user32 = ctypes.windll.user32
        DESKTOP_READOBJECTS = 0x0001
        UOI_NAME = 2
        hdesk = user32.OpenInputDesktop(0, False, DESKTOP_READOBJECTS)
        if not hdesk:
            # Access denied to Winlogon / secure desktop means workstation is locked
            return True
        try:
            buf = ctypes.create_unicode_buffer(256)
            needed = ctypes.c_ulong(0)
            ok = user32.GetUserObjectInformationW(
                hdesk, UOI_NAME, buf, ctypes.sizeof(buf), ctypes.byref(needed)
            )
            if not ok:
                return False
            return buf.value.strip().lower() != "default"
        finally:
            user32.CloseDesktop(hdesk)
    except Exception:
        return False


@dataclass
class ScheduledJob:
    job_id: str
    name: str
    provider_id: str  # codex / claude / cursor / gemini / ... / custom
    send_mode: str  # "cli_resume" or "desktop_uia"
    project_dir: str
    prompt: str
    trigger_type: str  # "datetime" | "delay" | "after_cooldown" | "daily"
    run_at_ts: float = 0.0  # UTC unix timestamp for datetime / delay
    daily_time: str = "08:00"  # HH:MM Asia/Taipei for daily
    daily_last_date: str = ""  # YYYY-MM-DD Asia/Taipei
    cooldown_armed_reset_ts: float = 0.0  # tracks target reset_at when armed
    uia_agent: str = "chatgpt"  # chatgpt / claude / antigravity / cursor / custom
    uia_launch_path: str = ""
    uia_window_title: str = ""
    uia_new_chat: bool = False  # False = 目前對話 (continue), True = 開新對話
    enabled: bool = True
    status: str = "等待中"  # 等待中 / 執行中 / 已完成 / 失敗 / 已錯過
    last_run_at: str = ""
    last_result: str = ""
    last_log_file: str = ""

    @staticmethod
    def new_id() -> str:
        return uuid.uuid4().hex[:8]

    def log_path(self) -> Path:
        return JOB_LOGS_DIR / f"{self.job_id}.log"

    def trigger_summary(self, now: Optional[datetime] = None) -> str:
        now_dt = now or datetime.now(timezone.utc)
        if self.trigger_type == "after_cooldown":
            return "冷卻結束後自動送出"
        if self.trigger_type == "daily":
            return f"每日 {self.daily_time}"
        if self.run_at_ts > 0:
            target = datetime.fromtimestamp(self.run_at_ts, tz=timezone.utc)
            local_s = target.astimezone(TAIPEI_TZ).strftime("%m/%d %H:%M")
            delta = int((target - now_dt).total_seconds())
            if delta > 0 and self.enabled and self.status == "等待中":
                mins = (delta + 59) // 60
                h, m = divmod(mins, 60)
                d, h = divmod(h, 24)
                cd = f"{d}d {h:02d}:{m:02d}" if d else f"{h:02d}:{m:02d}"
                return f"{local_s} (⏳ {cd})"
            return local_s
        return "未設定時間"


def load_jobs() -> list[ScheduledJob]:
    if not JOBS_PATH.exists():
        return []
    try:
        raw = json.loads(JOBS_PATH.read_text(encoding="utf-8"))
        out: list[ScheduledJob] = []
        for item in raw:
            if not isinstance(item, dict):
                continue
            valid = {k: item[k] for k in ScheduledJob.__dataclass_fields__ if k in item}
            out.append(ScheduledJob(**valid))
        return out
    except Exception:
        return []


def save_jobs(jobs: list[ScheduledJob]) -> None:
    JOBS_PATH.write_text(
        json.dumps([asdict(j) for j in jobs], indent=2, ensure_ascii=False),
        encoding="utf-8",
    )


def find_missed_jobs(jobs: list[ScheduledJob], now_ts: Optional[float] = None) -> list[ScheduledJob]:
    now = now_ts if now_ts is not None else datetime.now(timezone.utc).timestamp()
    missed: list[ScheduledJob] = []
    for j in jobs:
        if not j.enabled or j.status != "等待中":
            continue
        if j.trigger_type in ("datetime", "delay") and j.run_at_ts > 0 and j.run_at_ts < now - 10:
            missed.append(j)
    return missed


def _append_log(job: ScheduledJob, lines: list[str]) -> str:
    lp = job.log_path()
    ts = datetime.now(TAIPEI_TZ).strftime("%Y-%m-%d %H:%M:%S (UTC+8)")
    header = f"=== [{ts}] {job.name} ({job.send_mode} / {job.provider_id}) ==="
    block = "\n".join([header] + lines + ["", ""])
    with open(lp, "a", encoding="utf-8") as f:
        f.write(block)
    return str(lp)


def _post_json(url: str, headers: dict[str, str], payload: dict[str, Any], timeout: int = 45) -> dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req_headers = {"Content-Type": "application/json", "User-Agent": "AIUsageWidget/1.0"}
    req_headers.update(headers)
    req = urllib.request.Request(url, data=data, headers=req_headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", errors="replace")
        return json.loads(raw) if raw.strip() else {}


def _run_cli_hidden(cmd: list[str], cwd: Optional[str], timeout: int = 180) -> tuple[int, str, str]:
    work_dir = cwd if (cwd and Path(cwd).is_dir()) else None
    res = subprocess.run(
        cmd,
        cwd=work_dir,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=timeout,
        creationflags=CREATE_NO_WINDOW,
    )
    return res.returncode, res.stdout or "", res.stderr or ""


def execute_job(job: ScheduledJob, secrets: dict[str, str]) -> tuple[bool, str, str]:
    """Execute a scheduled prompt job (CLI resume or Desktop UIA).

    Returns (ok, short_summary, log_file_path).
    Never prints or logs secrets.
    """
    prompt = (job.prompt or "").strip()
    if not prompt:
        lp = _append_log(job, ["錯誤：Prompt 內容為空"])
        return False, "Prompt 內容為空", lp

    cwd = (job.project_dir or "").strip()
    logs: list[str] = [f"專案目錄：{cwd or '(未指定)'}", f"Prompt：{prompt}"]

    try:
        # ---- Mode 1: Desktop UI Automation (adapted from AgentPromptTimer) ----
        if job.send_mode == "desktop_uia":
            from uia_sender import sender as uia_sender

            task = {
                "agent": job.uia_agent,
                "prompt": prompt,
                "mode": "new" if job.uia_new_chat else "current",
                "launch_path": job.uia_launch_path or "",
                "window_name": job.uia_window_title or "",
            }
            result_text = uia_sender.deliver(task)
            logs.append("模式：Windows 視窗 UI Automation (AgentPromptTimer)")
            logs.append(result_text or "(完成)")
            summary = f"已送出至 {job.uia_agent} 視窗"
            logs.append(f"結果：{summary}")
            lp = _append_log(job, logs)
            return True, summary, lp

        # ---- Mode 2: CLI / API / Custom background execution (zero console flash) ----
        pid = job.provider_id

        if pid == "claude":
            exe = shutil.which("claude")
            if not exe:
                raise RuntimeError("找不到 claude CLI，請改用「桌面視窗 UIA」模式或安裝 Claude Code")
            # Try continuing last session in project_dir first: claude -c -p <prompt>
            rc, out, err = _run_cli_hidden([exe, "-c", "-p", prompt], cwd)
            if rc != 0 and ("no conversation" in (err + out).lower() or "continue" in (err + out).lower()):
                logs.append("無可續接對話，改以新對話送出：claude -p")
                rc, out, err = _run_cli_hidden([exe, "-p", prompt], cwd)
            logs.extend([f"ExitCode: {rc}", "--- STDOUT ---", out[:4000], "--- STDERR ---", err[:2000]])
            lp = _append_log(job, logs)
            if rc == 0:
                return True, "已透過 claude CLI 送出", lp
            first_err = (err or out or f"Exit {rc}").strip().splitlines()[0][:60]
            return False, f"claude 失敗: {first_err}", lp

        if pid == "codex":
            exe = shutil.which("codex")
            if not exe:
                raise RuntimeError("找不到 codex CLI，請安裝 codex CLI 或改用「桌面視窗 UIA (ChatGPT)」模式")
            rc, out, err = _run_cli_hidden([exe, "exec", "resume", "--last", prompt], cwd)
            if rc != 0:
                logs.append("codex exec resume --last 失敗，改試 codex exec")
                rc, out, err = _run_cli_hidden([exe, "exec", prompt], cwd)
            logs.extend([f"ExitCode: {rc}", "--- STDOUT ---", out[:4000], "--- STDERR ---", err[:2000]])
            lp = _append_log(job, logs)
            if rc == 0:
                return True, "已透過 codex CLI 送出", lp
            first_err = (err or out or f"Exit {rc}").strip().splitlines()[0][:60]
            return False, f"codex 失敗: {first_err}", lp

        if pid == "gemini":
            exe = shutil.which("gemini")
            if exe:
                rc, out, err = _run_cli_hidden([exe, "-p", prompt], cwd)
                logs.extend([f"ExitCode: {rc}", "--- STDOUT ---", out[:4000], "--- STDERR ---", err[:2000]])
                lp = _append_log(job, logs)
                if rc == 0:
                    return True, "已透過 gemini CLI 送出", lp
                return False, f"gemini 失敗 (Exit {rc})", lp
            key = secrets.get("gemini_api_key", "").strip()
            if key:
                resp = _post_json(
                    f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.0-flash:generateContent?key={key}",
                    {},
                    {"contents": [{"parts": [{"text": prompt}]}]},
                )
                logs.append("Gemini API 回應：" + json.dumps(resp, ensure_ascii=False)[:2000])
                lp = _append_log(job, logs)
                return True, "已透過 Gemini API 送出", lp
            raise RuntimeError("找不到 gemini CLI 且未設定 Gemini API Key")

        if pid == "openai_api":
            key = secrets.get("openai_api_api_key", "").strip()
            if not key:
                raise RuntimeError("未設定 OpenAI API Key")
            resp = _post_json(
                "https://api.openai.com/v1/chat/completions",
                {"Authorization": f"Bearer {key}"},
                {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": prompt}]},
            )
            reply = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            logs.append("OpenAI API 回應：\n" + reply[:3000])
            lp = _append_log(job, logs)
            return True, "已透過 OpenAI API 送出", lp

        if pid == "anthropic_api":
            key = secrets.get("anthropic_api_api_key", "").strip()
            if not key:
                raise RuntimeError("未設定 Anthropic API Key")
            resp = _post_json(
                "https://api.anthropic.com/v1/messages",
                {"x-api-key": key, "anthropic-version": "2023-06-01"},
                {"model": "claude-3-5-haiku-latest", "max_tokens": 512, "messages": [{"role": "user", "content": prompt}]},
            )
            logs.append("Anthropic API 回應：" + json.dumps(resp, ensure_ascii=False)[:2000])
            lp = _append_log(job, logs)
            return True, "已透過 Anthropic API 送出", lp

        if pid == "openrouter":
            key = secrets.get("openrouter_api_key", "").strip()
            if not key:
                raise RuntimeError("未設定 OpenRouter API Key")
            resp = _post_json(
                "https://openrouter.ai/api/v1/chat/completions",
                {"Authorization": f"Bearer {key}"},
                {"model": "openai/gpt-4o-mini", "messages": [{"role": "user", "content": prompt}]},
            )
            reply = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            logs.append("OpenRouter 回應：\n" + reply[:3000])
            lp = _append_log(job, logs)
            return True, "已透過 OpenRouter 送出", lp

        if pid == "grok":
            key = secrets.get("grok_api_key", "").strip()
            if not key:
                raise RuntimeError("未設定 xAI API Key")
            resp = _post_json(
                "https://api.x.ai/v1/chat/completions",
                {"Authorization": f"Bearer {key}"},
                {"model": "grok-3-mini", "messages": [{"role": "user", "content": prompt}]},
            )
            reply = (((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or "")
            logs.append("xAI API 回應：\n" + reply[:3000])
            lp = _append_log(job, logs)
            return True, "已透過 xAI API 送出", lp

        if pid == "custom":
            logs.append("模式：自訂 / 本地測試排程執行成功")
            logs.append(f"已於專案目錄 {cwd or '(未指定)'} 觸發排程事件")
            lp = _append_log(job, logs)
            return True, "已執行自訂排程並寫入紀錄", lp

        raise RuntimeError(f"此服務 ({pid}) 沒有背景 CLI，請將送出方式改為「桌面視窗 UIA」")

    except subprocess.TimeoutExpired:
        logs.append("錯誤：執行逾時 (180 秒)")
        lp = _append_log(job, logs)
        return False, "執行逾時", lp
    except urllib.error.HTTPError as e:
        logs.append(f"錯誤：HTTP {e.code}")
        lp = _append_log(job, logs)
        return False, f"HTTP {e.code}", lp
    except Exception as exc:
        logs.append(f"錯誤：{exc}")
        lp = _append_log(job, logs)
        return False, str(exc)[:65], lp


def find_due_jobs(
    jobs: list[ScheduledJob],
    statuses: list[ProviderStatus],
    running_ids: set[str],
    now: Optional[datetime] = None,
) -> list[ScheduledJob]:
    """Determine which enabled jobs should fire right now."""
    now_dt = now or datetime.now(timezone.utc)
    now_ts = now_dt.timestamp()
    taipei_now = now_dt.astimezone(TAIPEI_TZ)
    today_s = taipei_now.strftime("%Y-%m-%d")
    hhmm_s = taipei_now.strftime("%H:%M")

    status_by_pid = {s.provider_id: s for s in statuses}
    locked = is_windows_workstation_locked()
    due: list[ScheduledJob] = []

    for j in jobs:
        if not j.enabled or j.job_id in running_ids:
            continue

        is_due = False
        if j.status == "等待解鎖":
            # Previously deferred because workstation was locked; fire as soon as unlocked
            is_due = True
        elif j.trigger_type in ("datetime", "delay"):
            if j.status == "等待中" and j.run_at_ts > 0 and now_ts >= j.run_at_ts:
                is_due = True
        elif j.trigger_type == "daily":
            if j.daily_time == hhmm_s and j.daily_last_date != today_s:
                is_due = True
        elif j.trigger_type == "after_cooldown":
            if j.status == "等待中":
                st = status_by_pid.get(j.provider_id)
                reset_dt = None
                if st and st.windows:
                    dts = [w.resets_at for w in st.windows if w.resets_at is not None]
                    if dts:
                        reset_dt = min(dts)
                if reset_dt is not None:
                    rts = reset_dt.timestamp()
                    if j.cooldown_armed_reset_ts <= 0:
                        if rts > now_ts:
                            j.cooldown_armed_reset_ts = rts
                    elif now_ts >= j.cooldown_armed_reset_ts + 15:
                        is_due = True
                elif j.cooldown_armed_reset_ts > 0 and now_ts >= j.cooldown_armed_reset_ts + 15:
                    is_due = True

        if not is_due:
            continue

        # Desktop UIA cannot interact with Windows lock screen (Winlogon desktop).
        # Defer gracefully until unlocked instead of failing permanently.
        if j.send_mode == "desktop_uia" and locked:
            if j.status != "等待解鎖":
                j.status = "等待解鎖"
                j.last_result = "電腦已鎖定，解鎖回到桌面後將自動補送"
            continue

        due.append(j)

    return due
