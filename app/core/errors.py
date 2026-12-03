"""全局异常处理：只覆盖系统会真正抛出的两类异常。

页面端点与 OAuth 端点均自行构造响应，不存在统一 Result 包装；表单解析
的 400/413 交给 HTTP 异常处理，未预期异常统一记录日志并返回简洁 JSON。
"""

from fastapi import Request
from fastapi.responses import JSONResponse, Response
from fastapi.utils import is_body_allowed_for_status_code
from starlette.exceptions import HTTPException

from .logging import logger


async def handle_http_error(_request: Request, exc: HTTPException) -> Response:
    if not is_body_allowed_for_status_code(exc.status_code):
        return Response(status_code=exc.status_code, headers=exc.headers)
    return JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)


async def handle_unexpected_error(_request: Request, exc: Exception) -> JSONResponse:
    logger.error("处理请求时发生未捕获的异常", exc_info=exc)
    return JSONResponse({"detail": "服务器内部错误"}, status_code=500)


exception_handlers = {
    HTTPException: handle_http_error,
    Exception: handle_unexpected_error,
}
