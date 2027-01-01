from fastapi import HTTPException
from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings
from app.services.avatar import MAX_AVATAR_BYTES


CV_UPLOADS = {"/api/cv/upload", "/api/cv/analyze", "/api/evaluate", "/api/evaluate/preview", "/api/match/analyze"}
# Leave room for multipart metadata, form fields and a pasted CV alongside the file cap.
FORM_OVERHEAD = 1024 * 1024
TOO_LARGE = "Sorğunun həcmi icazə verilən həddi aşır."


class RequestBodyLimit:
    def __init__(self, app: ASGIApp):
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        path = scope["path"].rstrip("/")
        method = scope["method"]
        if method == "POST" and path in CV_UPLOADS:
            limit = settings.max_upload_mb * 1024 * 1024 + FORM_OVERHEAD
        elif method == "PUT" and path == "/api/account/avatar":
            limit = MAX_AVATAR_BYTES + FORM_OVERHEAD
        elif path.startswith("/api/") and method in {"POST", "PUT", "PATCH", "DELETE"}:
            limit = FORM_OVERHEAD
        else:
            await self.app(scope, receive, send)
            return

        length = Headers(scope=scope).get("content-length")
        if length and length.isascii() and length.isdecimal():
            # Compare digit strings to avoid converting a header of arbitrary length.
            digits = length.lstrip("0") or "0"
            maximum = str(limit)
            if (len(digits), digits) > (len(maximum), maximum):
                await JSONResponse({"detail": TOO_LARGE}, status_code=413)(scope, receive, send)
                return

        size = 0

        async def bounded_receive():
            nonlocal size
            message = await receive()
            if message["type"] == "http.request":
                size += len(message.get("body", b""))
                if size > limit:
                    raise HTTPException(status_code=413, detail=TOO_LARGE)
            return message

        await self.app(scope, bounded_receive, send)
