"""OAuth 2.0 标准端点：授权、令牌、用户信息（仅此三个）。"""

from fastapi import APIRouter, Request
from fastapi.responses import Response

from app.api.deps import IdentityDep, OAuthServiceDep
from app.api.forms import parse_urlencoded_form

router = APIRouter(prefix="/oauth", tags=["OAuth 2.0"])


@router.get("/authorize", summary="授权码入口（应用跳转）")
async def authorize(request: Request, identity: IdentityDep, oauth: OAuthServiceDep) -> Response:
    actor = await identity.current("user", request)
    return await oauth.authorize(request, actor)


@router.post("/token", summary="用授权码 + PKCE verifier 兑换访问令牌")
async def token(request: Request, oauth: OAuthServiceDep) -> Response:
    return await oauth.token(await parse_urlencoded_form(request))


@router.get("/userinfo", summary="凭 Bearer 令牌查询当前登录用户")
async def userinfo(request: Request, oauth: OAuthServiceDep) -> Response:
    return await oauth.userinfo(request)
