import hashlib
import re
import threading
import time
from collections import defaultdict, deque

from redis.asyncio import Redis
from redis.exceptions import RedisError
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request
from starlette.responses import JSONResponse


REDIS_INCREMENT_SCRIPT = """
local current = redis.call('INCR', KEYS[1])
if current == 1 then
    redis.call('EXPIRE', KEYS[1], ARGV[1])
end
local ttl = redis.call('TTL', KEYS[1])
return {current, ttl}
"""


class AuthRateLimitMiddleware(BaseHTTPMiddleware):
    """Shared Redis limiter when configured; process-local fallback for development."""

    def __init__(self, app, limit: int = 10, admin_limit: int = 30, window_seconds: int = 60, redis_url: str | None = None):
        super().__init__(app)
        self.limit = limit
        self.admin_limit = admin_limit
        self.window_seconds = window_seconds
        self._attempts = defaultdict(deque)
        self._lock = threading.Lock()
        self._redis = Redis.from_url(redis_url, decode_responses=True) if redis_url else None

    async def dispatch(self, request: Request, call_next):
        path = request.url.path
        has_admin_key = request.headers.get("x-admin-key") is not None
        if has_admin_key:
            # All admin-key checks share one per-IP bucket across routes and methods,
            # preventing brute-force attempts from rotating endpoint paths.
            rate_limit_path = "__admin_key_validation__"
            request_limit = self.admin_limit
        elif request.method != "POST":
            return await call_next(request)
        else:
            request_limit = self.limit
        limited_paths = {
            "/api/v1/auth/login",
            "/api/v1/auth/register",
            "/api/v1/auth/verification/resend",
            "/api/v1/auth/password-reset/request",
            "/api/v1/auth/password-reset/confirm",
            "/api/v1/organizations",
        }
        # Normalize UUID-bearing upload URLs so callers cannot evade the limit
        # by rotating batch IDs. The shared bucket also protects costly scanning
        # and private-storage writes from repeated uploads.
        if not has_admin_key:
            if re.fullmatch(r"/api/v1/batches/[0-9a-fA-F-]{36}/evidence/me/upload", path):
                rate_limit_path = "/api/v1/batches/{batch_id}/evidence/me/upload"
            elif path in limited_paths:
                rate_limit_path = path
            else:
                return await call_next(request)

        # Do not trust X-Forwarded-For unless a trusted proxy is explicitly configured.
        client_ip = request.client.host if request.client else "unknown"
        if self._redis is not None:
            identity = hashlib.sha256(f"{client_ip}:{rate_limit_path}".encode("utf-8")).hexdigest()
            try:
                count, ttl = await self._redis.eval(
                    REDIS_INCREMENT_SCRIPT, 1, f"nmo:auth-rate:{identity}", self.window_seconds
                )
            except RedisError:
                # Fail closed: authentication must not silently become unprotected.
                return JSONResponse(
                    status_code=503,
                    content={"success": False, "detail": "خدمة المصادقة غير متاحة مؤقتًا؛ حاول لاحقًا"},
                    headers={"Retry-After": "5"},
                )
            if int(count) > request_limit:
                return self._rate_limited(max(1, int(ttl)))
            return await call_next(request)

        # Development/test fallback only. Production requires a shared Redis backend.
        key = (client_ip, rate_limit_path)
        now = time.monotonic()
        with self._lock:
            attempts = self._attempts[key]
            cutoff = now - self.window_seconds
            while attempts and attempts[0] <= cutoff:
                attempts.popleft()
            if len(attempts) >= request_limit:
                retry_after = max(1, int(self.window_seconds - (now - attempts[0])))
                return self._rate_limited(retry_after)
            attempts.append(now)

        return await call_next(request)

    @staticmethod
    def _rate_limited(retry_after: int) -> JSONResponse:
        return JSONResponse(
            status_code=429,
            content={"success": False, "detail": "تم تجاوز عدد محاولات المصادقة المسموح؛ حاول لاحقًا"},
            headers={"Retry-After": str(retry_after)},
        )
