from collections import OrderedDict
from time import monotonic

from fastapi import Request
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


class BetaRequestLimits:
    """One minute request windows for the single-process local beta."""

    def __init__(self):
        self.windows: OrderedDict[tuple[str, str], tuple[float, int]] = OrderedDict()

    async def __call__(self, request: Request, call_next):
        path = request.url.path.rstrip("/")
        if path.startswith("/api/") and request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            origin = request.headers.get("origin")
            if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
                return JSONResponse({"detail": "Sorğu bu saytın ünvanından göndərilməlidir."}, status_code=403)

        extra_auth = path.startswith(("/api/auth/authenticator/", "/api/auth/passkeys/"))
        if request.method == "POST" or (request.method == "DELETE" and (path == "/api/account" or extra_auth)):
            is_auth = path in AUTH_PATHS or path == "/api/account" or extra_auth
            is_ai = path in AI_PATHS or path.startswith(("/api/roadmap/", "/api/mentor/conversations"))
            is_support = path == "/api/support"
            if is_auth or is_ai or is_support:
                category, limit = ("support", 5) if is_support else ("auth", 12) if is_auth else ("ai", 10)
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
