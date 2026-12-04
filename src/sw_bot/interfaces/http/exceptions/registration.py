"""Mapper from logic exceptions to JSONResponses is defined here."""

from fastapi import status
from fastapi.responses import JSONResponse

from sw_bot.application import errors as application
from sw_bot.application.ports.documents import DocumentNotFoundError, DocumentStorageError
from sw_bot.interfaces.http.exceptions.mapper import ExceptionMapper
from sw_bot.shared.errors import common


def _get_response(status_code: int, error: str, detail: str) -> JSONResponse:
    """Convert a mapped API error into the common JSON response envelope."""
    return JSONResponse({"error": error, "detail": detail}, status_code=status_code)


def register_exceptions(mapper: ExceptionMapper) -> None:
    """Install the handlers that map application failures to HTTP responses."""
    mapper.register_func(
        DocumentNotFoundError, lambda exc: _get_response(404, "Document not found", exc.public_message)
    )
    mapper.register_func(
        DocumentStorageError, lambda exc: _get_response(503, "Storage unavailable", exc.public_message)
    )
    mapper.register_func(application.ConflictError, lambda exc: _get_response(409, "Conflict", exc.public_message))
    mapper.register_func(
        application.ApplicationValidationError, lambda exc: _get_response(400, "Invalid input", exc.public_message)
    )
    mapper.register_func(
        application.UnknownActorError,
        lambda _: _get_response(403, "Unknown account", "Учётная запись не зарегистрирована."),
    )
    mapper.register_func(
        application.BlockedActorError,
        lambda _: _get_response(403, "Account blocked", "Учётная запись заблокирована."),
    )
    mapper.register_func(
        application.CharacterUnavailableError,
        lambda _: _get_response(409, "Character unavailable", "Выбрать можно только персонажа со статусом active."),
    )
    mapper.register_func(
        common.EntityNotFoundById,
        lambda exc: _get_response(
            status.HTTP_404_NOT_FOUND,
            "Entity not found by ID",
            f"Сущность '{exc.entity}' с (id={exc.requested_id}) не найдена.",
        ),
    )
    mapper.register_func(
        common.AccessDeniedError,
        lambda exc: _get_response(
            status.HTTP_403_FORBIDDEN,
            "Access denied",
            f"Доступ к '{exc.entity}' с (id)={exc.requested_id} запрещён.",
        ),
    )
