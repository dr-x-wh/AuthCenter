from fastapi import FastAPI, Request, Response
from starlette.middleware.base import RequestResponseEndpoint

from app.api.routes import routers
from app.core import settings
from app.core.errors import exception_handlers
from app.core.logging import configure_logging
from app.lifespan import lifespan
from app.services.identity import set_session_cookie


def create_app() -> FastAPI:
    configure_logging(settings.log_level)
    app = FastAPI(lifespan=lifespan, exception_handlers=exception_handlers)
    app.state.settings = settings
    for feature_router in routers:
        app.include_router(feature_router)

    @app.middleware("http")
    async def slide_session(request: Request, call_next: RequestResponseEndpoint) -> Response:
        """命中有效会话时同步重设 Cookie，让浏览器有效期与 Redis TTL 一起滑动续期。

        只续 Redis 而不重设 Cookie，浏览器 30 天后仍会丢弃 Cookie，续期就失效了。
        登出流程会把标记置为 None，避免响应里刚删掉的 Cookie 被重新写回。
        """
        response = await call_next(request)
        touch = getattr(request.state, "session_touch", None)
        if touch is not None:
            kind, sid = touch
            set_session_cookie(response, request.app.state.settings, kind, sid)
        return response

    return app
