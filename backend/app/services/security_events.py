from collections import Counter
from dataclasses import dataclass
import logging
from time import monotonic


logger = logging.getLogger(__name__)
FACTOR_PATHS = {"/api/auth/otp/verify", "/api/auth/authenticator/verify"}
ALERT_WINDOW_MINUTES = 5
ALERT_COOLDOWN_MINUTES = 15
# Event -> minimum count, minimum active minutes, suggested response.
ALERT_RULES = {
    "login_rejected": (20, 3, "review_sign_in_rates"),
    "admin_denied": (5, 1, "review_staff_access"),
    "gemini_account_limit": (6, 1, "review_account_quota_pressure"),
    "gemini_global_limit": (1, 1, "review_shared_gemini_budget"),
}


@dataclass(frozen=True)
class SecurityAlert:
    event: str
    count: int
    window_minutes: int
    action: str


class ApiAccessLogFilter(logging.Filter):
    """Drop API query strings from Uvicorn's access-log request target."""

    def filter(self, record: logging.LogRecord) -> bool:
        if isinstance(record.args, tuple) and len(record.args) == 5:
            client, method, target, version, status = record.args
            if isinstance(target, str) and target.startswith("/api/"):
                record.args = (client, method, target.partition("?")[0], version, status)
        return True


class SecurityEvents:
    """Aggregate security outcomes without retaining request or account identifiers."""

    def __init__(self) -> None:
        self._counts: Counter[str] = Counter()
        self._windows: dict[int, Counter[str]] = {}
        self._last_alert: dict[str, int] = {}

    def _current_minute(self) -> int:
        minute = int(monotonic()) // 60
        for expired in tuple(self._windows):
            if expired <= minute - ALERT_WINDOW_MINUTES:
                del self._windows[expired]
        return minute

    def _record(self, event: str) -> None:
        self._counts[event] += 1
        if event in ALERT_RULES:
            minute = self._current_minute()
            self._windows.setdefault(minute, Counter())[event] += 1

    def observe_gemini_limit(self, *, global_limit: bool) -> None:
        self._record("gemini_global_limit" if global_limit else "gemini_account_limit")

    def observe(self, method: str, path: str, status: int) -> None:
        if path.startswith("/api/admin/") and status in {401, 403}:
            self._record("admin_denied")
        elif method == "POST" and path.rstrip("/") == "/api/auth/login" and status in {401, 403}:
            self._record("login_rejected")
        elif method == "POST" and path.rstrip("/") in FACTOR_PATHS and status in {400, 401, 403, 410}:
            self._record("factor_rejected")
        elif path.startswith("/api/") and status == 429:
            self._record("api_rate_limited")
        elif path.startswith("/api/") and status == 413:
            self._record("api_body_rejected")

    def flush(self) -> list[SecurityAlert]:
        # These fields are fixed event names and integer counts.
        for event, count in sorted(self._counts.items()):
            logger.warning("security_events event=%s count=%d", event, count)
        self._counts.clear()
        alerts = []
        minute = self._current_minute()
        for event, (threshold, minimum_minutes, action) in ALERT_RULES.items():
            last = self._last_alert.get(event)
            if last is not None and minute - last < ALERT_COOLDOWN_MINUTES:
                continue
            counts = [bucket[event] for bucket in self._windows.values() if bucket[event]]
            if len(counts) >= minimum_minutes and sum(counts) >= threshold:
                alert = SecurityAlert(event, sum(counts), ALERT_WINDOW_MINUTES, action)
                logger.error("security_alert event=%s count=%d window_minutes=%d action=%s",
                             alert.event, alert.count, alert.window_minutes, alert.action)
                self._last_alert[event] = minute
                alerts.append(alert)
        return alerts
