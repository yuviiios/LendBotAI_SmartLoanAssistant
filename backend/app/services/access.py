"""Anonymous demo ownership. Persist only a digest of the browser credential."""
from contextvars import ContextVar
from hashlib import sha256
import re
from secrets import compare_digest, token_urlsafe
from time import monotonic

from fastapi import HTTPException
from fastapi.responses import JSONResponse

principal = ContextVar("demo_owner", default=None)
_counts = {}
_window = -1


def check_owner(record):
    saved = record.get("owner_digest")
    if not saved or not compare_digest(saved, principal.get() or ""):
        raise HTTPException(404, "Resource unavailable")


async def browser_access(request, call_next):
    if not request.url.path.startswith("/api/"):
        return await call_next(request)
    # Limit writes per peer and worker. Never trust forwarded IPs from clients.
    if request.method == "POST":
        origin = request.headers.get("origin")
        if origin and origin != str(request.base_url).rstrip("/") and origin not in request.app.state.allowed_origins:
            return JSONResponse({"detail": "Origin unavailable"}, status_code=403)
        global _window
        minute = int(monotonic() // 60)
        if minute != _window:
            _counts.clear()
            _window = minute
        peer = request.client.host if request.client else "local"
        count = _counts.get(peer, 0)
        if count >= 120 or (peer not in _counts and len(_counts) >= 10000):
            return JSONResponse({"detail": "Please wait a minute before trying again."}, status_code=429,
                                headers={"Retry-After": "60"})
        _counts[peer] = count + 1
    secret = request.cookies.get("lendbot_owner", "")
    fresh = not re.fullmatch(r"[A-Za-z0-9_-]{43}", secret)
    if fresh:
        secret = token_urlsafe(32)
    token = principal.set(sha256(secret.encode()).hexdigest())
    try:
        response = await call_next(request)
    finally:
        principal.reset(token)
    response.headers["Cache-Control"] = "private, no-store"
    if fresh:
        secure = request.url.scheme == "https" or bool(request.app.state.allowed_origins and
                                                        request.app.state.allowed_origins[0].startswith("https://"))
        response.set_cookie("lendbot_owner", secret, httponly=True, secure=secure,
                            samesite="none" if secure else "lax", max_age=30*86400, path="/api")
    return response
