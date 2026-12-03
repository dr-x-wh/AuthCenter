"""管理后台：一次性设置向导、独立登录与两类申请审核。"""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.api.deps import AdminFlowDep
from app.api.forms import parse_urlencoded_form

router = APIRouter(prefix="/admin", tags=["管理后台"])


@router.get("", summary="控制台（未初始化/未登录自动跳转）")
async def entry(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.entry(request)


@router.get("/setup", summary="首次设置向导")
async def setup_page(admin: AdminFlowDep) -> Response:
    return await admin.setup_page()


@router.post("/setup", summary="创建初始管理员")
async def setup(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.setup(request, await parse_urlencoded_form(request))


@router.get("/login", summary="管理员登录页")
async def login_page(admin: AdminFlowDep) -> Response:
    return await admin.login_page()


@router.post("/login", summary="管理员登录")
async def login(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.login(request, await parse_urlencoded_form(request))


@router.get("/logout", summary="管理员退出")
async def logout(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.logout(request)


@router.post("/review", summary="审核接入申请或用户授权申请")
async def review(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.review(request, await parse_urlencoded_form(request))


@router.post("/toggle", summary="启用/停用应用或用户")
async def toggle(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.toggle(request, await parse_urlencoded_form(request))


@router.post("/admins", summary="新增管理员")
async def create_admin(request: Request, admin: AdminFlowDep) -> Response:
    return await admin.create_admin(request, await parse_urlencoded_form(request))
