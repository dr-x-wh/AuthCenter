"""健康检查：仅保留存活与就绪两个端点。"""

import logging
from asyncio import timeout

from asyncpg import InterfaceError, PostgresError
from fastapi import APIRouter, status
from fastapi.responses import JSONResponse
from redis.exceptions import RedisError
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.api.deps import DBSession, RedisClient
from app.core.logging import logger

router = APIRouter(prefix="/health", tags=["健康检查"])

READINESS_TIMEOUT = 3


@router.get("/live", summary="存活检查")
async def live() -> dict[str, str]:
    return {"status": "UP"}


@router.get("/ready", summary="就绪检查")
async def ready(db: DBSession, redis: RedisClient) -> JSONResponse:
    try:
        async with timeout(READINESS_TIMEOUT):
            await db.execute(text("SELECT 1"))
            is_ready = await redis.ping()
    except TimeoutError:
        logger.warning("就绪检查超时")
        is_ready = False
    except (OSError, InterfaceError, PostgresError, RedisError, SQLAlchemyError) as exc:
        logger.warning("就绪检查失败：%s", exc, exc_info=logger.isEnabledFor(logging.DEBUG))
        is_ready = False
    return JSONResponse(
        {"status": "UP" if is_ready else "DOWN"}, status_code=200 if is_ready else status.HTTP_503_SERVICE_UNAVAILABLE
    )
