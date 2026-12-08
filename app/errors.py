"""统一错误模型：所有非 2xx 响应都是 {"error": {"code", "message", "details"}}。"""

from __future__ import annotations

from typing import Any

from fastapi import FastAPI, Request
from fastapi.encoders import jsonable_encoder
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.constants import CODE_VALIDATION


class ApiError(Exception):
    """业务错误：状态码 + 机器可读 code + 中文 message。"""

    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: list[dict[str, Any]] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details or []
        self.headers = headers or {}

    def to_response(self) -> JSONResponse:
        body: dict[str, Any] = {
            "error": {
                "code": self.code,
                "message": self.message,
            }
        }
        if self.details:
            body["error"]["details"] = self.details
        return JSONResponse(
            status_code=self.status_code,
            content=jsonable_encoder(body),
            headers=self.headers,
        )


def _field_path(loc: tuple[Any, ...]) -> str:
    parts = [str(item) for item in loc if item not in ("body", "query", "path")]
    return ".".join(parts) if parts else "body"


def register_error_handlers(app: FastAPI) -> None:
    """把业务错误、校验错误与框架错误统一成同一响应结构。"""

    @app.exception_handler(ApiError)
    async def _api_error(_: Request, exc: ApiError) -> JSONResponse:
        return exc.to_response()

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        details = [
            {
                "field": _field_path(tuple(item.get("loc", ()))),
                "message": str(item.get("msg", "")),
                "type": str(item.get("type", "")),
            }
            for item in exc.errors()
        ]
        payload = jsonable_encoder(
            {
                "error": {
                    "code": CODE_VALIDATION,
                    "message": "请求参数校验未通过，请按 error.details 修正后重试",
                    "details": details,
                },
                # 同时保留 FastAPI 原生 detail 字段，便于既有前端沿用。
                "detail": details,
            }
        )
        return JSONResponse(status_code=422, content=payload)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code = {
            401: "UNAUTHENTICATED",
            403: "OPS_PERMISSION_DENIED",
            404: "JOB_NOT_FOUND",
        }.get(exc.status_code, "HTTP_ERROR")
        return ApiError(exc.status_code, code, str(exc.detail)).to_response()
