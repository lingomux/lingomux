import pytest

from lingomux.errors import InvalidInputError
from lingomux.studio.auth import SESSION_COOKIE, StudioSessionStore, session_cookie


def test_launch_token_creates_cookie_session_once() -> None:
    store = StudioSessionStore("launch-token-value")

    session = store.bootstrap("launch-token-value")

    assert store.session_from_cookie(f"{SESSION_COOKIE}={session.session_token}") == session
    with pytest.raises(InvalidInputError, match="invalid"):
        store.bootstrap("launch-token-value")


def test_session_store_rejects_unknown_cookies() -> None:
    store = StudioSessionStore("launch-token-value")
    store.bootstrap("launch-token-value")

    assert store.session_from_cookie(None) is None
    assert store.session_from_cookie(f"{SESSION_COOKIE}=unknown") is None
    assert store.session_from_cookie("broken-cookie") is None


def test_session_store_checks_csrf_token() -> None:
    store = StudioSessionStore("launch-token-value")
    session = store.bootstrap("launch-token-value")

    assert store.valid_csrf(session, session.csrf_token) is True
    assert store.valid_csrf(session, "wrong") is False
    assert store.valid_csrf(session, None) is False


def test_session_cookie_is_script_inaccessible() -> None:
    rendered = session_cookie("session-token-value")

    assert rendered.startswith(f"{SESSION_COOKIE}=session-token-value")
    assert "HttpOnly" in rendered
    assert "SameSite=Strict" in rendered
    assert "Path=/" in rendered
