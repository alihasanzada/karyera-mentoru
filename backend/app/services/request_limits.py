from collections import OrderedDict
from hashlib import sha256
from hmac import digest
from math import ceil
from secrets import token_bytes
from threading import Lock
from time import monotonic

from fastapi import HTTPException, Request
from starlette.responses import JSONResponse

AUTH_PATHS = {
    "/api/auth/password/request", "/api/auth/password/reset", "/api/auth/password/change",
    "/api/auth/logout-all",
    "/api/auth/login", "/api/auth/signup", "/api/auth/signup/verify", "/api/auth/signup/resend",
    "/api/auth/otp/verify", "/api/auth/otp/resend", "/api/auth/otp/cancel",
    "/api/account/email/request", "/api/account/email/verify",
    "/api/auth/google/start", "/api/auth/google/link",
}
AI_PATHS = {"/api/evaluate", "/api/evaluate/preview", "/api/cv/analyze", "/api/match/analyze", "/api/mentor", "/api/chat"}


class LoginAttemptLimits:
    """Bound password checks per normalized identifier within one server process."""

    def __init__(self, limit: int = 8, window: int = 120, capacity: int = 4096):
        self.limit = limit
        self.window = window
        self.capacity = capacity
        self._key = token_bytes(32)
        self._lock = Lock()
        self._windows: OrderedDict[bytes, tuple[float, int]] = OrderedDict()

    def reserve(self, email: str) -> tuple[bytes, float]:
        identifier = digest(self._key, email.encode(), sha256)
        with self._lock:
            now = monotonic()
            while self._windows and next(iter(self._windows.values()))[0] <= now:
                self._windows.popitem(last=False)
            if identifier not in self._windows:
                if len(self._windows) >= self.capacity:
                    raise HTTPException(503, "Server məşğuldur. Bir az sonra cəhd et.")
                self._windows[identifier] = (now + self.window, 0)
            deadline, count = self._windows[identifier]
            if count >= self.limit:
                raise HTTPException(429, "Sorğu limiti doldu. Bir az sonra yenidən cəhd et.",
                                    headers={"Retry-After": str(ceil(deadline - now))})
            self._windows[identifier] = (deadline, count + 1)
            return identifier, deadline

    def verified(self, reservation: tuple[bytes, float]) -> None:
        identifier, deadline = reservation
        with self._lock:
            current = self._windows.get(identifier)
            if current and current[0] == deadline:
                del self._windows[identifier]


class BetaRequestLimits:
    """One minute request windows for the single-process local beta."""

    def __init__(self):
        self.windows: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()
        self.login_attempts = LoginAttemptLimits()

    async def __call__(self, request: Request, call_next):
        path = request.url.path.rstrip("/")
        if path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"detail": "Sorğu bu saytın ünvanından göndərilməlidir."}, status_code=403)

        extra_auth = path.startswith(("/api/auth/authenticator/", "/api/auth/passkeys/"))
        is_admin_write = path.startswith("/api/admin/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}
        if is_admin_write or request.method == "POST" or (request.method == "DELETE" and (path == "/api/account" or extra_auth)):
            is_auth = path in AUTH_PATHS or path == "/api/account" or extra_auth
            is_ai = path in AI_PATHS or path.startswith(("/api/roadmap/", "/api/mentor/conversations"))
            is_support = path == "/api/support"
            if is_admin_write:
                category, limit = "admin", 30
            elif is_support:
                category, limit = "support", 5
            elif is_auth:
                category, limit = "auth", 12
            elif is_ai:
                category, limit = "ai", 10
            else:
                return await call_next(request)
            key = (category, request.client.host if request.client else "unknown")
            now = monotonic()
            while self.windows and next(iter(self.windows.values()))[0] <= now:
                self.windows.popitem(last=False)
            if key not in self.windows:
                if len(self.windows) >= 4096:
                    return JSONResponse({"detail": "Server məşğuldur. Bir az sonra cəhd et."}, status_code=503)
                self.windows[key] = (now + 60, 0)
            deadline, count = self.windows[key]
            if count >= limit:
                return JSONResponse({"detail": "Sorğu limiti doldu. Bir az sonra yenidən cəhd et."},
                                    status_code=429, headers={"Retry-After": str(max(1, int(deadline - now) + 1))})
            self.windows[key] = (deadline, count + 1)
        return await call_next(request)
