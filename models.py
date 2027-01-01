from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone, timedelta
from typing import Optional

TAIPEI_TZ = timezone(timedelta(hours=8))


@dataclass
class UsageWindow:
    """Single quota/cooldown window for a provider (e.g., 5h session, weekly, monthly)."""
    label: str
    used_percent: Optional[float] = None  # 0.0 - 100.0; None if unknown
    resets_at: Optional[datetime] = None  # timezone-aware UTC datetime
    detail: str = ""  # e.g., "$4.20 / $20.00" or "120 / 500 次"

    def clamped_percent(self) -> float:
        if self.used_percent is None:
            return 0.0
        return max(0.0, min(100.0, float(self.used_percent)))

    def remaining_seconds(self, now: Optional[datetime] = None) -> Optional[int]:
        if self.resets_at is None:
            return None
        now_dt = now or datetime.now(timezone.utc)
        delta = int((self.resets_at - now_dt).total_seconds())
        return max(0, delta)

    def format_countdown(self, now: Optional[datetime] = None) -> str:
        secs = self.remaining_seconds(now)
        if secs is None:
            return "--:--"
        if secs <= 0:
            return "已重置"
        total_mins = secs // 60
        days, rem_mins = divmod(total_mins, 1440)
        hours, mins = divmod(rem_mins, 60)
        if days >= 1:
            return f"{days}d {hours:02d}:{mins:02d}"
        return f"{hours:02d}:{mins:02d}"

    def format_reset_taipei(self) -> str:
        if self.resets_at is None:
            return "未知"
        local_dt = self.resets_at.astimezone(TAIPEI_TZ)
        return local_dt.strftime("%Y-%m-%d %H:%M (UTC+8)")


@dataclass
class ProviderMeta:
    provider_id: str
    name: str
    short_name: str
    color: str
    source_summary: str
    supports_api_key: bool = False
    api_key_label: str = ""
    supports_session_token: bool = False
    session_token_label: str = ""
    supports_budget: bool = False
    default_budget_usd: float = 20.0
    default_cooldown_hours: float = 5.0


@dataclass
class ProviderStatus:
    provider_id: str
    name: str
    short_name: str
    color: str
    plan: str = ""
    windows: list[UsageWindow] = field(default_factory=list)
    source_label: str = ""
    status_text: str = ""
    error: str = ""
    last_updated: Optional[datetime] = None
    auto_detected: bool = False

    def max_used_percent(self) -> Optional[float]:
        vals = [w.used_percent for w in self.windows if w.used_percent is not None]
        return max(vals) if vals else None
