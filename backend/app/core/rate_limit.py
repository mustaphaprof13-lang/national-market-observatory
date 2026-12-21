import threading
import time
from collections import defaultdict, deque

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


class AuthRateLimitMiddleware(BaseHTTPMiddleware):
    """Process-local fixed-window limiter for authentication entry points."""

    def __init__(self, app, limit: int = 10, window_seconds: int = 60):
        super().__init__(app)
        self.limit = limit
        self.window_seconds = window_seconds
        self._attempts = defaultdict(deque)
        self._lock = threading.Lock()

    async def dispatch(self, request: Request, call_next):
        if request.method != "POST" or request.url.path not in {
            "/api/v1/auth/login",
            "/api/v1/auth/register",
        }:
            return await call_next(request)

        # Do not trust X-Forwarded-For unless a trusted proxy is explicitly configured.
        client_ip = request.client.host if request.client else "unknown"
        key = (client_ip, request.url.path)
        now = time.monotonic()
        with self._lock:
            attempts = self._attempts[key]
            cutoff = now - self.window_seconds
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= self.limit:
                retry_after = max(1, int(self.window_seconds - (now - attempts[0])))
                return JSONResponse(
                    status_code=429,
                    content={
                        "success": False,
                        "detail": "تم تجاوز عدد محاولات المصادقة المسموح؛ حاول لاحقًا",
                    },
                    headers={"Retry-After": str(retry_after)},
                )
            attempts.append(now)

        return await call_next(request)
