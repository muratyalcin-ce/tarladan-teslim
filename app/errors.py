"""Shared error messages, headers and exception handlers (İsterler 4.10)."""

import logging

import psycopg
from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import InterfaceError as SAInterfaceError
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from app.templating import render, templates

logger = logging.getLogger(__name__)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}

# Shared message area in base.html; htmx error fragments are retargeted here (FR-4.10.20).
HTMX_ERROR_TARGET = "#htmx-error"
_HTMX_ERROR_HEADERS = {"HX-Retarget": HTMX_ERROR_TARGET, "HX-Reswap": "innerHTML"}

CSRF_ERROR_MESSAGE = "Güvenlik doğrulaması başarısız oldu. Lütfen tekrar deneyin."
FORBIDDEN_MESSAGE = "Bu sayfayı görüntüleme yetkiniz yok."
NOT_FOUND_MESSAGE = "Aradığınız sayfa bulunamadı."
UNEXPECTED_ERROR_MESSAGE = "Beklenmeyen bir hata oluştu. Daha sonra yeniden deneyin."
CONNECTION_ERROR_MESSAGE = "Bağlantı kurulamadı. Yeniden deneyin."
REQUEST_ERROR_MESSAGE = "İstek işlenemedi. Lütfen yeniden deneyin."
VALIDATION_ERROR_MESSAGE = "Lütfen formdaki hatalı alanları kontrol edip tekrar deneyin."

# base.html reads the connection message from here (data-connection-error), so the text
# lives in one place. Set here because templating.py importing errors would be circular.
templates.env.globals["connection_error_message"] = CONNECTION_ERROR_MESSAGE

_ERROR_TITLES = {
    status.HTTP_403_FORBIDDEN: "Erişim engellendi",
    status.HTTP_404_NOT_FOUND: "Sayfa bulunamadı",
}
_DEFAULT_ERROR_TITLE = "Bir hata oluştu"


def is_htmx_request(request: Request) -> bool:
    """Return True when the request was sent by htmx."""
    return request.headers.get("HX-Request", "").lower() == "true"


def render_error(
    request: Request,
    status_code: int,
    message: str,
    headers: dict[str, str] | None = None,
) -> Response:
    """Render an error page (or an htmx fragment) carrying only a safe Turkish message.

    If rendering itself fails, fall back to a plain-text 500 without any details
    (FR-4.10.19).

    For htmx requests the fragment is retargeted to the shared message area so it
    never replaces the element that sent the request.
    """
    is_htmx = is_htmx_request(request)
    response_headers = {**(headers or {}), **NO_STORE_HEADERS}
    if is_htmx:
        response_headers.update(_HTMX_ERROR_HEADERS)
    template = "partials/error_message.html" if is_htmx else "errors/error.html"
    try:
        return render(
            request,
            template,
            {
                "error_title": _ERROR_TITLES.get(status_code, _DEFAULT_ERROR_TITLE),
                "error_message": message,
            },
            status_code=status_code,
            headers=response_headers,
        )
    except Exception as exc:
        logger.error("Error page rendering failed: %s", type(exc).__name__)
        fallback_headers = {**NO_STORE_HEADERS, **(_HTMX_ERROR_HEADERS if is_htmx else {})}
        # A connection error keeps its 503 and message even in the plain-text fallback.
        if status_code == status.HTTP_503_SERVICE_UNAVAILABLE:
            return PlainTextResponse(
                CONNECTION_ERROR_MESSAGE,
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                headers=fallback_headers,
            )
        return PlainTextResponse(
            UNEXPECTED_ERROR_MESSAGE,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            headers=fallback_headers,
        )


# SQLSTATE codes of server-side errors that mean the database cannot be reached:
# 57P01 admin_shutdown, 57P02 crash_shutdown, 57P03 cannot_connect_now.
# Class 08 (connection exception) is matched by prefix below.
_CONNECTION_SQLSTATES = frozenset({"57P01", "57P02", "57P03"})


def is_db_connection_error(exc: BaseException) -> bool:
    """Return True when exc means the database could not be reached (FR-4.10.22).

    With SQLAlchemy async + psycopg, a refused/failed connect arrives as
    sqlalchemy.exc.OperationalError wrapping psycopg.OperationalError with
    sqlstate None, and connection_invalidated is False there (the psycopg dialect
    only reports a disconnect when a live connection exists). A connection lost
    mid-query arrives with connection_invalidated=True. Other database errors
    (e.g. QueryCanceled 57014, integrity errors) are not connection errors.
    """
    if isinstance(exc, DBAPIError):
        if exc.connection_invalidated or isinstance(exc, SAInterfaceError):
            return True
        orig: BaseException | None = exc.orig
    else:
        orig = exc

    if isinstance(orig, psycopg.InterfaceError):
        return True
    if isinstance(orig, psycopg.OperationalError):
        sqlstate = orig.sqlstate
        return sqlstate is None or sqlstate.startswith("08") or sqlstate in _CONNECTION_SQLSTATES
    return False


async def _http_exception_handler(request: Request, exc: StarletteHTTPException) -> Response:
    # Redirects raised as exceptions (e.g. require_user's 303 to /login) pass through.
    if exc.status_code < 400:
        return Response(status_code=exc.status_code, headers=exc.headers)

    if exc.status_code == status.HTTP_403_FORBIDDEN:
        message = CSRF_ERROR_MESSAGE if exc.detail == CSRF_ERROR_MESSAGE else FORBIDDEN_MESSAGE
    elif exc.status_code == status.HTTP_404_NOT_FOUND:
        message = NOT_FOUND_MESSAGE
    elif exc.status_code >= 500:
        message = UNEXPECTED_ERROR_MESSAGE
    else:
        message = REQUEST_ERROR_MESSAGE
    # exc.detail is never written to the response as-is.
    return render_error(request, exc.status_code, message, headers=exc.headers)


async def _validation_exception_handler(
    request: Request,
    exc: RequestValidationError,
) -> Response:
    # An invalid path parameter (e.g. /groups/abc) means the record cannot exist: 404.
    # Input values are never echoed back.
    has_path_error = any(error.get("loc") and error["loc"][0] == "path" for error in exc.errors())
    if has_path_error:
        return render_error(request, status.HTTP_404_NOT_FOUND, NOT_FOUND_MESSAGE)
    return render_error(
        request,
        status.HTTP_422_UNPROCESSABLE_CONTENT,
        VALIDATION_ERROR_MESSAGE,
    )


async def _db_error_handler(request: Request, exc: DBAPIError) -> Response:
    if not is_db_connection_error(exc):
        # Not a connection problem: let it reach the generic 500 handler unchanged.
        raise exc
    logger.error("Database connection error: %s", type(exc).__name__)
    return render_error(
        request,
        status.HTTP_503_SERVICE_UNAVAILABLE,
        CONNECTION_ERROR_MESSAGE,
    )


async def _unhandled_exception_handler(request: Request, exc: Exception) -> Response:
    logger.error("Unhandled application error: %s", type(exc).__name__)
    return render_error(
        request,
        status.HTTP_500_INTERNAL_SERVER_ERROR,
        UNEXPECTED_ERROR_MESSAGE,
    )


def register_exception_handlers(app: FastAPI) -> None:
    """Replace FastAPI's JSON/plain-text error responses with Turkish HTML responses."""
    app.add_exception_handler(StarletteHTTPException, _http_exception_handler)
    app.add_exception_handler(RequestValidationError, _validation_exception_handler)
    app.add_exception_handler(DBAPIError, _db_error_handler)
    app.add_exception_handler(Exception, _unhandled_exception_handler)
