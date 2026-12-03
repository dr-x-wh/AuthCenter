FROM python:3.12-slim

COPY --from=ghcr.io/astral-sh/uv:latest /uv /uvx /bin/

ENV UV_LINK_MODE=copy \
    PYTHONUNBUFFERED=1 \
    PYTHONDONTWRITEBYTECODE=1

WORKDIR /app

# 先只复制依赖声明，充分利用 Docker 层缓存。
COPY pyproject.toml uv.lock README.md ./
RUN uv sync --locked --no-dev --no-install-project

COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./
RUN uv sync --locked --no-dev

EXPOSE 8000

# 启动前自动迁移，保证容器首次启动即可服务；多副本并发迁移依赖 PG 的 DDL 锁，
# 生产建议把迁移放到独立的 release job 中执行。
CMD ["sh", "-c", "uv run --no-dev alembic upgrade head && uv run --no-dev uvicorn app.asgi:app --host 0.0.0.0 --port 8000"]
