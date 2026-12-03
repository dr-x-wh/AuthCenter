"""统一登录协议编排：应用跳转签票、应用后端验票取身份。

协议按本系统业务自行定义：业务只需要「应用拿到当前登录用户是谁」，
因此只有两个动作，不签发长期凭证、不协商响应类型与授权范围，
也不提供独立的身份查询端点。
"""

from urllib.parse import urlencode, urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse, RedirectResponse, Response

from app.core.actors import SYSTEM_ACTOR_ID, parse_uuid
from app.core.config import Settings
from app.core.security import challenge_from_proof, constant_time_compare
from app.repositories.store import Store
from app.services import validation
from app.services.identity import Actor, client_ip
from app.services.sessions import SessionStore
from app.services.views import html_response, render_message

_NO_STORE = {"Cache-Control": "no-store", "Pragma": "no-cache"}


def _error(code: str, message: str, status_code: int = 400) -> JSONResponse:
    """协议错误统一为 ``{error, message}``，错误码由本系统自行定义。"""
    return JSONResponse(
        {"error": code, "message": message},
        status_code=status_code,
        headers=dict(_NO_STORE),
    )


class SsoService:
    """签发一次性登录票据，并在应用后端验票时返回当前用户身份。"""

    def __init__(self, store: Store, sessions: SessionStore, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.settings = settings

    async def authorize(self, request: Request, actor: Actor | None) -> Response:
        """应用跳转入口：已登录且已授权则直接签票，未登录先去登录再跳回。"""
        params = request.query_params
        client_id = params.get("client_id", "")
        redirect_uri = params.get("redirect_uri", "")
        state = params.get("state", "")
        challenge = params.get("challenge", "")

        # 客户端与回调未验证通过前一律不重定向，杜绝开放重定向。
        if not client_id or not redirect_uri:
            return _error("missing_parameters", "缺少 client_id 或 redirect_uri")
        client = await self.store.client_by_client_id(client_id)
        if client is None or not client.enabled:
            return _error("client_unavailable", "应用未接入或已停用")
        https_only = self.settings.env == "production"
        if (
            not validation.valid_http_url(redirect_uri, https_only=https_only)
            or redirect_uri not in client.redirect_uris
        ):
            return _error("redirect_uri_mismatch", "回调地址与注册值不匹配")
        if validation.CHALLENGE_PATTERN.fullmatch(challenge) is None:
            return _error("invalid_parameters", "challenge 必须为 SHA-256 摘要的 BASE64URL 字符串")
        if field_error := validation.length_error("state", state):
            return _error("invalid_parameters", field_error)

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

        ticket = await self.sessions.store_ticket(
            {
                "user_id": str(actor.id),
                "client_id": client.client_id,
                "client_pk": str(client.id),
                "redirect_uri": redirect_uri,
                "challenge": challenge,
            },
        )
        await self.store.audit(
            "ticket.issued",
            "client",
            by=actor.id,
            actor=actor.username,
            target=client.client_id,
            ip=client_ip(request),
        )
        separator = "&" if urlsplit(redirect_uri).query else "?"
        location = f"{redirect_uri}{separator}{urlencode({'ticket': ticket, 'state': state})}"
        return RedirectResponse(location, status_code=302, headers=dict(_NO_STORE))

    async def verify(self, form: dict[str, str]) -> Response:
        """应用后端用一次性票据 + 证明换取当前登录用户身份。

        票据先原子取出再校验，防止失败请求被反复重放；授权状态在这里
        二次硬校验，保证撤销与停用对尚未核验的票据立即生效。
        """
        ticket = form.get("ticket", "")
        client_id = form.get("client_id", "")
        redirect_uri = form.get("redirect_uri", "")
        proof = form.get("proof", "")
        if not all((ticket, client_id, redirect_uri, proof)):
            return _error("missing_parameters", "缺少 ticket / client_id / redirect_uri / proof")
        client = await self.store.client_by_client_id(client_id)
        if client is None or not client.enabled:
            return _error("client_unavailable", "应用未接入或已停用")
        payload = await self.sessions.consume_ticket(ticket)
        if payload is None:
            return _error("ticket_invalid", "登录票据无效、过期或已使用")
        if payload.get("client_id") != client_id or payload.get("client_pk") != str(client.id):
            return _error("ticket_client_mismatch", "登录票据不属于该应用")
        if payload.get("redirect_uri") != redirect_uri:
            return _error("redirect_uri_mismatch", "回调地址与签票时不一致")
        if validation.PROOF_PATTERN.fullmatch(proof) is None or not constant_time_compare(
            challenge_from_proof(proof),
            str(payload.get("challenge", "")),
        ):
            return _error("proof_mismatch", "挑战码校验失败")
        user_id = parse_uuid(str(payload.get("user_id", ""))) or SYSTEM_ACTOR_ID
        user = await self.store.user_by_id(user_id)
        if user is None or not user.is_active:
            return _error("account_unavailable", "用户不存在或已停用")
        if not await self.store.is_approved(user.id, client.id):
            return _error("grant_revoked", "用户对该应用的授权已撤销或未批准")

        await self.store.audit("ticket.verified", "client", by=user.id, actor=client.client_id, target=user.username)
        return JSONResponse(
            {
                "user": {
                    "id": str(user.id),
                    "username": user.username,
                    "display_name": user.display_name,
                    "email": user.email,
                },
            },
            headers=dict(_NO_STORE),
        )
