"""用户门户：首页、注册、登录、登出、申请应用授权。"""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.api.deps import PortalFlowDep
from app.api.forms import parse_urlencoded_form

router = APIRouter(tags=["用户门户"])


@router.get("/", summary="首页")
async def home(request: Request, portal: PortalFlowDep) -> Response:
    return await portal.home(request, request.query_params.get("notice", ""))


@router.get("/register", summary="注册页")
async def register_page(portal: PortalFlowDep) -> Response:
    return await portal.register_page()


@router.post("/register", summary="提交注册")
async def register(request: Request, portal: PortalFlowDep) -> Response:
    return await portal.register(request, await parse_urlencoded_form(request))


@router.get("/login", summary="登录页")
async def login_page(request: Request, portal: PortalFlowDep) -> Response:
    return await portal.login_page(request)


@router.post("/login", summary="提交登录")
async def login(request: Request, portal: PortalFlowDep) -> Response:
    return await portal.login(request, await parse_urlencoded_form(request))


@router.get("/logout", summary="退出登录")
async def logout(request: Request, portal: PortalFlowDep) -> Response:
    return await portal.logout(request)


@router.post("/grants/request", summary="申请应用授权")
async def request_grant(request: Request, portal: PortalFlowDep) -> Response:
    return await portal.request_grant(request, await parse_urlencoded_form(request))
