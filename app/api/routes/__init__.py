"""路由汇总：协议端点、用户门户、接入申请、管理后台、健康检查。"""

from .admin import router as admin_router
from .apply import router as apply_router
from .health import router as health_router
from .portal import router as portal_router
from .sso import router as sso_router

routers = [sso_router, portal_router, apply_router, admin_router, health_router]

__all__ = ["routers"]
