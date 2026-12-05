"""Shared error messages, headers and exception handlers (İsterler 4.10)."""

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import PlainTextResponse
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import Response

from app.templating import render

logger = logging.getLogger(__name__)

NO_STORE_HEADERS = {"Cache-Control": "no-store"}

CSRF_ERROR_MESSAGE = "Güvenlik doğrulaması başarısız oldu. Lütfen tekrar deneyin."
FORBIDDEN_MESSAGE = "Bu sayfayı görüntüleme yetkiniz yok."
NOT_FOUND_MESSAGE = "Aradığınız sayfa bulunamadı."
UNEXPECTED_ERROR_MESSAGE = "Beklenmeyen bir hata oluştu. Daha sonra yeniden deneyin."
CONNECTION_ERROR_MESSAGE = "Bağlantı kurulamadı. Yeniden deneyin."
REQUEST_ERROR_MESSAGE = "İstek işlenemedi. Lütfen yeniden deneyin."
VALIDATION_ERROR_MESSAGE = "Lütfen formdaki hatalı alanları kontrol edip tekrar deneyin."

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
    """
    response_headers = {**(headers or {}), **NO_STORE_HEADERS}
    template = "partials/error_message.html" if is_htmx_request(request) else "errors/error.html"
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
        return PlainTextResponse(
            UNEXPECTED_ERROR_MESSAGE,
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            headers=NO_STORE_HEADERS,
        )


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
    app.add_exception_handler(Exception, _unhandled_exception_handler)
