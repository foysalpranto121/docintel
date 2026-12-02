"""Authentication (API keys), rate limiting, security headers and request IDs."""
from __future__ import annotations

import hashlib
import hmac
import logging
import threading
import time
import uuid

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import APIKeyHeader
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import JSONResponse

from app.config import get_settings
from app.logging_setup import request_id_var

log = logging.getLogger(__name__)
api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)


def _fingerprint(key: str) -> str:
    return hashlib.sha256(key.encode()).hexdigest()[:12]


def require_api_key(request: Request, key: str | None = Depends(api_key_header)) -> str:
    """Constant-time comparison against configured keys. Returns a non-secret principal id."""
    if key:
        for valid in get_settings().api_key_list:
            if hmac.compare_digest(key.encode(), valid.encode()):
                principal = f"key:{_fingerprint(key)}"
                request.state.principal = principal
                return principal
    raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid or missing API key",
                        headers={"WWW-Authenticate": "ApiKey"})


class RateLimiter:
    """Fixed-window limiter. Uses Redis when reachable (shared across API replicas),
    otherwise an in-process window (single replica / dev)."""

    def __init__(self, per_minute: int, redis_url: str | None):
        self.per_minute = per_minute
        self._redis = None
        self._local: dict[str, tuple[int, int]] = {}
        self._lock = threading.Lock()
        if redis_url and get_settings().environment != "test":
            try:
                import redis

                client = redis.Redis.from_url(redis_url, socket_timeout=0.25, socket_connect_timeout=0.25)
                client.ping()
                self._redis = client
            except Exception:
                log.warning("rate limiter: Redis unavailable, using in-process counters")

    def hit(self, key: str) -> tuple[bool, int]:
        window = int(time.time() // 60)
        if self._redis is not None:
            try:
                rkey = f"rl:{key}:{window}"
                pipe = self._redis.pipeline()
                pipe.incr(rkey)
                pipe.expire(rkey, 70)
                count = int(pipe.execute()[0])
                return count <= self.per_minute, max(0, self.per_minute - count)
            except Exception:
                pass  # fail open to local counters
        with self._lock:
            w, count = self._local.get(key, (window, 0))
            if w != window:
                w, count = window, 0
            count += 1
            self._local[key] = (w, count)
            if len(self._local) > 50_000:
                self._local = {k: v for k, v in self._local.items() if v[0] == window}
        return count <= self.per_minute, max(0, self.per_minute - count)


class SecurityMiddleware(BaseHTTPMiddleware):
    def __init__(self, app, limiter: RateLimiter):
        super().__init__(app)
        self.limiter = limiter

    async def dispatch(self, request: Request, call_next):
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        rid = rid[:64]
        token = request_id_var.set(rid)
        started = time.perf_counter()
        try:
            if request.url.path.startswith("/api/"):
                key = request.headers.get("X-API-Key")
                ident = f"k:{_fingerprint(key)}" if key else f"ip:{request.client.host if request.client else '?'}"
                allowed, remaining = self.limiter.hit(ident)
                if not allowed:
                    resp = JSONResponse({"error": {"code": "RATE_LIMITED", "message": "Too many requests"}},
                                        status_code=429, headers={"Retry-After": "60"})
                    resp.headers["X-Request-ID"] = rid
                    return resp
            response = await call_next(request)
            response.headers["X-Request-ID"] = rid
            response.headers["X-Content-Type-Options"] = "nosniff"
            response.headers["X-Frame-Options"] = "DENY"
            response.headers["Referrer-Policy"] = "no-referrer"
            response.headers["Cache-Control"] = response.headers.get("Cache-Control", "no-store")
            if not request.url.path.startswith(("/docs", "/redoc")):
                response.headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
            if request.url.path.startswith("/api/"):
                log.info("%s %s %s %.0fms", request.method, request.url.path, response.status_code,
                         (time.perf_counter() - started) * 1000)
            return response
        finally:
            request_id_var.reset(token)
