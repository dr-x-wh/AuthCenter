"""统一登录端点：应用跳转与票据校验（仅此两个）。"""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.api.deps import IdentityDep, SsoServiceDep
from app.api.forms import parse_urlencoded_form

router = APIRouter(prefix="/sso", tags=["统一登录"])


@router.get("/authorize", summary="应用发起登录（浏览器跳转）")
async def authorize(request: Request, identity: IdentityDep, sso: SsoServiceDep) -> Response:
    actor = await identity.current("user", request)
    return await sso.authorize(request, actor)


@router.post("/verify", summary="应用后端校验票据并获取用户身份")
async def verify(request: Request, sso: SsoServiceDep) -> Response:
    return await sso.verify(await parse_urlencoded_form(request))
