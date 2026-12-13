"""Bounded JSON input and its OpenAPI request body for HTTP adapters."""

from typing import Any

from fastapi import Request
from pydantic import BaseModel, ValidationError

from a13n_harness_ui.errors import HarnessUiError

MAX_JSON_BODY = 1024 * 1024


async def read_json[T: BaseModel](request: Request, model: type[T], *, max_bytes: int = MAX_JSON_BODY) -> T:
    data = bytearray()
    async for chunk in request.stream():
        if len(data) + len(chunk) > max_bytes:
            raise HarnessUiError(
                f"Request exceeds the {max_bytes // (1024 * 1024)} MiB limit.", code="request_too_large"
            )
        data.extend(chunk)
    try:
        return model.model_validate_json(data)
    except ValidationError:
        # Validation diagnostics can contain the original input; never echo it.
        raise HarnessUiError("Request does not match the API schema.", code="request_invalid") from None


def json_body(model: type[BaseModel]) -> dict[str, Any]:
    return {
        "requestBody": {
            "required": True,
            "content": {
                "application/json": {"schema": model.model_json_schema(ref_template="#/components/schemas/{model}")}
            },
        }
    }
