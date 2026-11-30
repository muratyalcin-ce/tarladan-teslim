import hmac
import secrets

from fastapi import Request

CSRF_SESSION_KEY = "_csrf_token"


def get_csrf_token(request: Request) -> str:
    """Return the active session CSRF token, creating one if missing."""
    token = request.session.get(CSRF_SESSION_KEY)
    if not isinstance(token, str) or not token:
        token = secrets.token_urlsafe(32)
        request.session[CSRF_SESSION_KEY] = token
    return token


def validate_csrf(request: Request, token: str | None) -> bool:
    """Verify a submitted CSRF token against the session token using constant-time comparison."""
    if not token:
        return False
    expected = request.session.get(CSRF_SESSION_KEY)
    if not isinstance(expected, str) or not expected:
        return False
    return hmac.compare_digest(expected, token)
