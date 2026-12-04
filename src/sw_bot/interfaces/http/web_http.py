"""Share Mini App HTTP conventions across independently mounted feature routers."""

from io import BytesIO
from typing import Annotated, TypeVar

from fastapi import HTTPException, Path, Request, Response
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field, StringConstraints, ValidationError

from sw_bot.application.ports.documents import MAX_DOCUMENT_BYTES

PRIVATE = {"Cache-Control": "private, no-store", "X-Content-Type-Options": "nosniff"}
RecordId = Annotated[int, Path(gt=0, lt=2**63)]
EntityId = Annotated[int, Field(gt=0, lt=2**63)] | Annotated[str, StringConstraints(pattern=r"^[1-9][0-9]{0,18}$")]
Model = TypeVar("Model", bound=BaseModel)


def is_mini_app_path(path: str) -> bool:
    """Identify routes that return Mini App pages, resources or JSON responses."""
    return path == "/app" or path.startswith("/app/")


async def read_json_model(request: Request, model: type[Model], *, maximum: int, invalid: str) -> Model:
    """Read a bounded JSON payload and validate it with the requested model.

    Use a caller-supplied recovery message for invalid values. Validation errors
    can embed submitted data and therefore stay out of the browser response.
    """
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > maximum:
            raise HTTPException(
                413, "Данные формы слишком большие. Сократи текст или выбери файл меньшего размера.", headers=PRIVATE
            )
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        raise HTTPException(422, invalid, headers=PRIVATE) from None


async def read_upload(request: Request, *, max_bytes: int | None = None) -> bytes:
    """Read a raw upload after checking both the declared and streamed size.

    Document uploads use the shared storage limit. Callers with a different
    file contract, such as character models, pass their own byte limit.
    """
    limit = MAX_DOCUMENT_BYTES if max_bytes is None else max_bytes
    label = "10 МБ" if max_bytes is None else f"{limit // 1024**2} МиБ"
    length = request.headers.get("content-length", "").lstrip("0")
    if length.isascii() and length.isdecimal():
        if len(length) > len(str(limit)) or int(length) > limit:
            raise HTTPException(413, f"Выбери файл размером до {label}.", headers=PRIVATE)
    data = BytesIO()
    async for chunk in request.stream():
        if data.tell() + len(chunk) > limit:
            raise HTTPException(413, f"Выбери файл размером до {label}.", headers=PRIVATE)
        data.write(chunk)
    return data.getvalue()


async def mini_app_validation_error(request: Request, error: RequestValidationError) -> Response:
    """Give Mini App users a recovery action for invalid path, query or header values.

    Preserve the structured validation response for clients of the regular API.
    """
    if is_mini_app_path(request.url.path):
        return JSONResponse(
            {"detail": "Не удалось прочитать параметры запроса. Открой раздел заново и повтори действие."},
            status_code=422,
            headers=PRIVATE,
        )
    return await request_validation_exception_handler(request, error)
