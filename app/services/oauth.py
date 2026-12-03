"""OAuth 2.0 授权码 + PKCE 协议编排（业务最小集，只有三个标准端点）。

不实现 ID Token / JWKS / Discovery / Refresh / Introspection / SLO / 代理票据：
业务只需要「应用拿到当前登录用户是谁」，一个 userinfo 端点即可满足。
"""

from urllib.parse import urlencode, urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.core.config import Settings
from app.core.security import constant_time_compare, pkce_s256
from app.repositories.store import Store
from app.services import validation
from app.services.identity import Actor, client_ip
from app.services.sessions import SessionStore
from app.services.views import html_response, render_message

DEFAULT_SCOPE = "openid profile email"
_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _error(error: str, description: str, status_code: int = 400, *, bearer: bool = False) -> JSONResponse:
    headers = dict(_NO_STORE)
    if bearer:
        headers["WWW-Authenticate"] = 'Bearer error="invalid_token"'
    return JSONResponse(
        {"error": error, "error_description": description},
        status_code=status_code,
        headers=headers,
    )


class OAuthService:
    """授权码签发、令牌兑换与用户信息查询。"""

    def __init__(self, store: Store, sessions: SessionStore, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.settings = settings

    async def authorize(self, request: Request, actor: Actor | None) -> Response:
        """应用跳转入口：已登录且已授权则直接签码，未登录先去登录再跳回。"""
        params = request.query_params
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        response_type = params.get("response_type", "code")
        state = params.get("state", "")
        code_challenge = params.get("code_challenge", "")
        method = params.get("code_challenge_method", "")
        scope = params.get("scope", DEFAULT_SCOPE)

        # 客户端与回调未验证通过前一律不重定向，杜绝开放重定向。
        if not client_id or not redirect_uri:
            return _error("invalid_request", "缺少 client_id 或 redirect_uri")
        client = await self.store.client_by_client_id(client_id)
        if client is None or not client.enabled:
            return _error("invalid_client", "应用未接入或已停用")
        https_only = self.settings.env == "production"
        if (
            not validation.valid_http_url(redirect_uri, https_only=https_only)
            or redirect_uri not in client.redirect_uris
        ):
            return _error("invalid_request", "redirect_uri 与注册值不匹配")
        if response_type != "code":
            return _error("unsupported_response_type", "仅支持 authorization code 流程")
        if method != "S256" or validation.PKCE_PATTERN.fullmatch(code_challenge) is None:
            return _error("invalid_request", "必须使用 PKCE S256（code_challenge / code_challenge_method）")
        if field_error := validation.validate_fields({"state": state, "scope": scope}):
            return _error("invalid_request", field_error)

        if actor is None:
            continue_path = request.url.path + (f"?{request.url.query}" if request.url.query else "")
            login_url = "/login?" + urlencode({"continue": continue_path})
            return RedirectResponse(login_url, status_code=302, headers=dict(_NO_STORE))

        if not await self.store.is_approved(actor.id, client.id):
            page = render_message(
                "尚未获得该应用授权",
                f"账号 {actor.username} 暂无「{client.name}」的访问权限。请先在用户中心提交授权申请，"
                "管理员通过后再从应用重新发起登录。",
                actions=[("前往用户中心申请授权", "/"), ("返回应用", client.home_url)],
            )
            return html_response(page, 403)

        code = await self.sessions.store_code(
            {
                "user_id": actor.id,
                "client_id": client.client_id,
                "client_pk": client.id,
                "redirect_uri": redirect_uri,
                "code_challenge": code_challenge,
                "scope": scope,
            },
        )
        await self.store.audit(
            "code.issued",
            "client",
            actor=actor.username,
            target=client.client_id,
            ip=client_ip(request),
        )
        separator = "&" if urlsplit(redirect_uri).query else "?"
        location = f"{redirect_uri}{separator}{urlencode({'code': code, 'state': state})}"
        return RedirectResponse(location, status_code=302, headers=dict(_NO_STORE))

    async def token(self, form: dict[str, str]) -> Response:
        """应用后端用一次性授权码 + PKCE verifier 兑换 Bearer 令牌。"""
        if form.get("grant_type") != "authorization_code":
            return _error("unsupported_grant_type", "仅支持 authorization_code")
        code = form.get("code", "")
        client_id = form.get("client_id", "")
        redirect_uri = form.get("redirect_uri", "")
        verifier = form.get("code_verifier", "")
        if not all((code, client_id, redirect_uri, verifier)):
            return _error("invalid_request", "缺少 code / client_id / redirect_uri / code_verifier")
        client = await self.store.client_by_client_id(client_id)
        if client is None or not client.enabled:
            return _error("invalid_client", "应用未接入或已停用", 401)
        payload = await self.sessions.consume_code(code)
        if payload is None:
            return _error("invalid_grant", "授权码无效、过期或已使用")
        if payload.get("client_id") != client_id or payload.get("client_pk") != client.id:
            return _error("invalid_grant", "授权码不属于该应用")
        if payload.get("redirect_uri") != redirect_uri:
            return _error("invalid_grant", "redirect_uri 与签发时不一致")
        if validation.PKCE_PATTERN.fullmatch(verifier) is None or not constant_time_compare(
            pkce_s256(verifier),
            str(payload.get("code_challenge", "")),
        ):
            return _error("invalid_grant", "PKCE 校验失败")
        user = await self.store.user_by_id(int(payload["user_id"]))
        if user is None or not user.is_active:
            return _error("invalid_grant", "用户不存在或已停用")
        if not await self.store.is_approved(user.id, client.id):
            return _error("invalid_grant", "用户对该应用的授权已撤销")

        scope = str(payload.get("scope", DEFAULT_SCOPE))
        access_token = await self.sessions.store_access_token(
            {"user_id": user.id, "client_id": client.client_id, "scope": scope, "username": user.username},
        )
        await self.store.audit("token.issued", "client", actor=client.client_id, target=user.username)
        return JSONResponse(
            {
                "access_token": access_token,
                "token_type": "Bearer",
                "expires_in": self.settings.access_token_lifetime,
                "scope": scope,
            },
            headers=dict(_NO_STORE),
        )

    async def userinfo(self, request: Request) -> Response:
        """应用后端凭 Bearer 令牌获取当前登录用户身份。"""
        scheme, _, token = request.headers.get("authorization", "").partition(" ")
        if scheme.lower() != "bearer" or not token:
            return _error("invalid_token", "需要 Bearer 访问令牌", 401, bearer=True)
        payload = await self.sessions.get_access_token(token.strip())
        if payload is None:
            return _error("invalid_token", "访问令牌无效或已过期", 401, bearer=True)
        user = await self.store.user_by_id(int(payload["user_id"]))
        client = await self.store.client_by_client_id(str(payload["client_id"]))
        if user is None or not user.is_active or client is None or not client.enabled:
            return _error("invalid_token", "账号或应用已停用", 401, bearer=True)
        if not await self.store.is_approved(user.id, client.id):
            return _error("invalid_token", "用户授权已撤销", 401, bearer=True)
        scope = str(payload.get("scope", DEFAULT_SCOPE))
        claims: dict[str, str] = {"sub": str(user.id), "username": user.username}
        if "profile" in scope:
            claims["name"] = user.display_name or user.username
        if "email" in scope and user.email:
            claims["email"] = user.email
        return JSONResponse(claims, headers=dict(_NO_STORE))
