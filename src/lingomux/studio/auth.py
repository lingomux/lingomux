from __future__ import annotations

import secrets
from dataclasses import dataclass
from http.cookies import CookieError, SimpleCookie
from threading import Lock

from lingomux.errors import InvalidInputError

SESSION_COOKIE = "lingomux_session"


@dataclass(frozen=True, slots=True)
class StudioSessionTokens:
    session_token: str
    csrf_token: str


class StudioSessionStore:
    def __init__(self, launch_token: str | None = None) -> None:
        self._launch_token = launch_token or secrets.token_urlsafe(32)
        self._sessions: dict[str, str] = {}
        self._lock = Lock()

    @property
    def launch_token(self) -> str:
        with self._lock:
            if self._launch_token is None:
                raise InvalidInputError("Studio launch token was already used")
            return self._launch_token

    def bootstrap(self, supplied: str) -> StudioSessionTokens:
        with self._lock:
            expected = self._launch_token
            if expected is None or not secrets.compare_digest(supplied, expected):
                raise InvalidInputError("Studio launch token is invalid")
            self._launch_token = None
            session_token = secrets.token_urlsafe(32)
            csrf_token = secrets.token_urlsafe(32)
            self._sessions[session_token] = csrf_token
            return StudioSessionTokens(session_token=session_token, csrf_token=csrf_token)

    def session_from_cookie(self, header: str | None) -> StudioSessionTokens | None:
        if not header:
            return None
        cookie = SimpleCookie()
        try:
            cookie.load(header)
        except CookieError:
            return None
        morsel = cookie.get(SESSION_COOKIE)
        if morsel is None:
            return None
        supplied = morsel.value
        with self._lock:
            for session_token, csrf_token in self._sessions.items():
                if secrets.compare_digest(supplied, session_token):
                    return StudioSessionTokens(
                        session_token=session_token,
                        csrf_token=csrf_token,
                    )
        return None

    def valid_csrf(self, session: StudioSessionTokens, supplied: str | None) -> bool:
        return bool(supplied) and secrets.compare_digest(supplied or "", session.csrf_token)


def session_cookie(session_token: str) -> str:
    cookie = SimpleCookie()
    cookie[SESSION_COOKIE] = session_token
    cookie[SESSION_COOKIE]["httponly"] = True
    cookie[SESSION_COOKIE]["path"] = "/"
    cookie[SESSION_COOKIE]["samesite"] = "Strict"
    return cookie.output(header="").strip()
