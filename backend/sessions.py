"""Short-lived, process-local sessions for the single-worker deployment."""

import hashlib
import threading
import time

from fastapi import HTTPException, Request

_sessions: dict[str, tuple[int, float]] = {}
_lock = threading.Lock()


def _digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def create_session(token: str, user_id: int, expires_in: int) -> None:
    now = time.monotonic()
    with _lock:
        for key, (_, expires_at) in list(_sessions.items()):
            if expires_at <= now:
                del _sessions[key]
        _sessions[_digest(token)] = (user_id, now + expires_in)


def revoke_session(token: str) -> None:
    with _lock:
        _sessions.pop(_digest(token), None)


def revoke_user_sessions(user_id: int) -> None:
    with _lock:
        for key, (session_user_id, _) in list(_sessions.items()):
            if session_user_id == user_id:
                del _sessions[key]


def authenticate_request(request: Request) -> int:
    authorization = request.headers.get("authorization", "")
    scheme, _, bearer = authorization.partition(" ")
    if scheme.lower() == "bearer" and bearer:
        token = bearer
    elif not authorization and request.method in ("GET", "HEAD"):
        token = request.cookies.get("acl_session", "")
    else:
        token = ""
    if not token:
        raise HTTPException(status_code=401, detail="Please sign in.")

    key = _digest(token)
    with _lock:
        session = _sessions.get(key)
        if session is None or session[1] <= time.monotonic():
            _sessions.pop(key, None)
            raise HTTPException(status_code=401, detail="Your session has expired. Please sign in again.")
    return session[0]
