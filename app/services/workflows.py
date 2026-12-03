"""三条业务闭环：用户门户、匿名应用接入申请、管理员后台。"""

from typing import Literal
from urllib.parse import urlencode
from uuid import UUID

from fastapi import Request
from fastapi.responses import RedirectResponse, Response

from app.core.actors import SYSTEM_ACTOR_ID, parse_uuid
from app.core.config import Settings
from app.core.security import constant_time_compare
from app.repositories.store import ClientRequestData, Store
from app.services import validation, views
from app.services.identity import Actor, IdentityService, client_ip, safe_continue
from app.services.sessions import SessionStore
from app.services.views import html_response


def _back(url: str, notice: str) -> RedirectResponse:
    return RedirectResponse(f"{url}?{urlencode({'notice': notice})}", status_code=303)


class PortalFlow:
    """用户注册、登录、首页与授权申请。"""

    def __init__(self, store: Store, sessions: SessionStore, identity: IdentityService, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.identity = identity
        self.settings = settings

    async def home(self, request: Request, notice: str) -> Response:
        actor = await self.identity.current("user", request)
        if actor is None:
            return html_response(views.render_landing())
        rows = await self.store.user_grant_rows(actor.id)
        approved: list[dict[str, str]] = []
        requests: list[dict[str, str]] = []
        blocked: set[UUID] = set()
        for grant, client in rows:
            if grant.status in {validation.Status.APPROVED, validation.Status.PENDING}:
                blocked.add(client.id)
            if grant.status == validation.Status.APPROVED:
                approved.append({"name": client.name, "home_url": client.home_url})
            requests.append(
                {"name": client.name, "status": grant.status, "review_note": grant.review_note or ""},
            )
        clients = await self.store.list_clients(enabled_only=True)
        available = [
            {"id": str(client.id), "name": client.name, "client_id": client.client_id}
            for client in clients
            if client.id not in blocked
        ]
        return html_response(
            views.render_home(
                label=actor.label,
                csrf=actor.csrf,
                notice=notice,
                approved=approved,
                available=available,
                requests=requests,
            ),
        )

    async def register_page(self) -> Response:
        lt = await self.sessions.new_form_token("register")
        return html_response(views.render_register(action="/register", lt=lt, error=""))

    async def register(self, request: Request, form: dict[str, str]) -> Response:
        valid_lt = await self.sessions.consume_form_token("register", form.get("lt", ""))
        username = form.get("username", "").strip()
        password = form.get("password", "")
        email = form.get("email", "").strip()
        display_name = form.get("display_name", "").strip()
        error = (
            validation.username_error(username)
            or validation.password_error(password, 8)
            or (validation.email_error(email) if email else "")
            or validation.validate_fields({"display_name": display_name})
        )

        async def retry(message: str, status: int = 200) -> Response:
            lt = await self.sessions.new_form_token("register")
            return html_response(views.render_register(action="/register", lt=lt, error=message), status)

        if not valid_lt:
            return await retry("表单已失效，请重新提交", 400)
        if error:
            return await retry(error)
        # 自助注册时账号尚未存在，创建主体只能是系统保留主体；注册成功后
        # 的审计流水改用新账号自身的 UUID。
        user = await self.store.create_user(username, password, email, display_name, by=SYSTEM_ACTOR_ID)
        if user is None:
            return await retry("用户名已被注册")
        await self.store.audit("user.registered", "user", by=user.id, actor=username, ip=client_ip(request))
        sid = await self.identity.start_session("user", user)
        response = RedirectResponse("/", status_code=303)
        self.identity.set_cookie(response, "user", sid)
        return response

    async def login_page(self, request: Request) -> Response:
        continue_url = safe_continue(request.query_params.get("continue", "/"))
        lt = await self.sessions.new_form_token("login")
        return html_response(views.render_login(action="/login", lt=lt, continue_url=continue_url, error=""))

    async def login(self, request: Request, form: dict[str, str]) -> Response:
        valid_lt = await self.sessions.consume_form_token("login", form.get("lt", ""))
        continue_url = safe_continue(form.get("continue", "/"))
        username = form.get("username", "").strip()

        async def retry(message: str, status: int = 200) -> Response:
            lt = await self.sessions.new_form_token("login")
            return html_response(
                views.render_login(action="/login", lt=lt, continue_url=continue_url, error=message),
                status,
            )

        if not valid_lt:
            return await retry("表单已失效，请重新登录", 400)
        account, error = await self.identity.authenticate(
            "user", username, form.get("password", ""), client_ip(request)
        )
        if account is None:
            return await retry(error)
        await self.store.audit("user.login", "user", by=account.id, actor=username, ip=client_ip(request))
        sid = await self.identity.start_session("user", account)
        response = RedirectResponse(continue_url, status_code=303)
        self.identity.set_cookie(response, "user", sid)
        return response

    async def logout(self, request: Request) -> Response:
        response = RedirectResponse("/", status_code=303)
        await self.identity.logout("user", request, response)
        return response

    async def request_grant(self, request: Request, form: dict[str, str]) -> Response:
        actor = await self.identity.current("user", request)
        if actor is None:
            return RedirectResponse("/login", status_code=302)
        if not constant_time_compare(form.get("csrf", ""), actor.csrf):
            return html_response(views.render_message("请求无效", "表单校验失败，请刷新首页后重试。"), 403)
        client_pk = parse_uuid(form.get("client_pk", ""))
        client = await self.store.client_by_id(client_pk or SYSTEM_ACTOR_ID)
        if client is None or not client.enabled:
            return _back("/", "应用不存在或已停用")
        reason = form.get("reason", "").strip()
        if field_error := validation.length_error("reason", reason):
            return _back("/", field_error)
        result = await self.store.request_grant(actor.id, client.id, reason, by=actor.id)
        if result == validation.Result.INVALID_REFERENCE:
            return _back("/", "账号或应用不存在")
        notice = (
            "授权申请已提交，等待管理员审核"
            if result == validation.Result.OK
            else "已有待审核或已通过的授权，无需重复申请"
        )
        await self.store.audit(
            "grant.requested", "user", by=actor.id, actor=actor.username, target=client.name, ip=client_ip(request)
        )
        return _back("/", notice)


class ApplyFlow:
    """应用方匿名提交接入申请，并凭编号 + 邮箱查询审核结果。"""

    def __init__(self, store: Store, sessions: SessionStore, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.settings = settings

    async def form(self) -> Response:
        lt = await self.sessions.new_form_token("apply")
        return html_response(views.render_apply_form(action="/apply", lt=lt, error="", values={}))

    async def submit(self, request: Request, form: dict[str, str]) -> Response:
        values = {
            key: form.get(key, "")
            for key in ("name", "home_url", "redirect_uris", "description", "contact_name", "contact_email", "purpose")
        }

        async def retry(message: str, status: int = 200) -> Response:
            lt = await self.sessions.new_form_token("apply")
            return html_response(views.render_apply_form(action="/apply", lt=lt, error=message, values=values), status)

        if not await self.sessions.consume_form_token("apply", form.get("lt", "")):
            return await retry("表单已失效，请重新提交", 400)
        ip = client_ip(request)
        if not await self.sessions.within_rate_limit(
            "apply", ip, self.settings.apply_rate_limit, self.settings.apply_rate_window
        ):
            return html_response(
                views.render_message("提交过于频繁", "请稍后再试。", actions=[("返回", "/apply")]), 429
            )
        cleaned = {key: value.strip() for key, value in values.items() if key != "redirect_uris"}
        name = cleaned["name"]
        home_url = cleaned["home_url"]
        contact_name = cleaned["contact_name"]
        contact_email = cleaned["contact_email"]
        if not all((name, home_url, contact_name, contact_email)):
            return await retry("请填写应用名称、首页地址、联系人和有效邮箱")
        if field_error := validation.validate_fields(cleaned):
            return await retry(field_error)
        if email_error := validation.email_error(contact_email):
            return await retry(email_error)
        https_only = self.settings.env == "production"
        if not validation.valid_http_url(home_url, https_only=https_only):
            return await retry("应用首页地址不合法")
        redirects, redirect_error = validation.parse_redirect_uris(values["redirect_uris"], https_only=https_only)
        if redirect_error:
            return await retry(redirect_error)
        data = ClientRequestData(
            name=name,
            home_url=home_url,
            redirect_uris=redirects,
            description=cleaned["description"],
            contact_name=contact_name,
            contact_email=contact_email,
            purpose=cleaned["purpose"],
        )
        record = await self.store.create_client_request(data, ip, by=SYSTEM_ACTOR_ID)
        await self.store.audit(
            "client_request.submitted", "anonymous", by=SYSTEM_ACTOR_ID, target=record.public_id, ip=ip
        )
        return html_response(views.render_apply_success(record.public_id, contact_email))

    async def status(self, request: Request) -> Response:
        public_id = request.query_params.get("public_id", "").strip()
        email = request.query_params.get("email", "").strip()
        result: dict[str, str] | None = None
        error = ""
        if public_id and email:
            record = await self.store.client_request_by_public_id(public_id)
            if record is None or record.contact_email.lower() != email.lower():
                error = "申请编号或联系邮箱不匹配"
            else:
                result = {
                    "public_id": record.public_id,
                    "name": record.name,
                    "status": record.status,
                    "review_note": record.review_note or "无",
                    "client_id": record.client_id or "审核通过后生成",
                }
        elif public_id or email:
            error = "请同时填写申请编号与联系邮箱"
        return html_response(views.render_apply_status(public_id=public_id, email=email, result=result, error=error))


class AdminFlow:
    """首次设置向导、独立管理员登录、两类申请审核与账号管理。"""

    def __init__(self, store: Store, sessions: SessionStore, identity: IdentityService, settings: Settings) -> None:
        self.store = store
        self.sessions = sessions
        self.identity = identity
        self.settings = settings

    async def _guard(self, request: Request, form: dict[str, str]) -> Actor | Response:
        actor = await self.identity.current("admin", request)
        if actor is None or not constant_time_compare(form.get("csrf", ""), actor.csrf):
            return RedirectResponse("/admin/login", status_code=302)
        return actor

    @staticmethod
    def _target_id(form: dict[str, str]) -> UUID:
        # 非法值退化为系统保留主体，全零 uuid 不会命中任何业务记录。
        return parse_uuid(form.get("id", "")) or SYSTEM_ACTOR_ID

    async def entry(self, request: Request) -> Response:
        if await self.store.count_admins() == 0:
            return RedirectResponse("/admin/setup", status_code=302)
        actor = await self.identity.current("admin", request)
        if actor is None:
            return RedirectResponse("/admin/login", status_code=302)
        return await self.console(actor, request.query_params.get("notice", ""))

    async def console(self, actor: Actor, notice: str) -> Response:
        client_requests = [
            {
                "id": str(item.id),
                "public_id": item.public_id,
                "name": item.name,
                "home_url": item.home_url,
                "redirect_uris": " / ".join(item.redirect_uris),
                "contact_name": item.contact_name,
                "contact_email": item.contact_email,
                "purpose": item.purpose or "",
                "status": item.status,
                "client_id": item.client_id or "",
            }
            for item in await self.store.list_client_requests()
        ]
        grants = [
            {
                "id": str(grant.id),
                "username": username,
                "client_name": client_name,
                "reason": grant.reason or "",
                "status": grant.status,
                "review_note": grant.review_note or "",
            }
            for grant, username, client_name in await self.store.grant_rows()
        ]
        clients = [
            {
                "id": str(item.id),
                "name": item.name,
                "client_id": item.client_id,
                "redirect_uris": " / ".join(item.redirect_uris),
                "status": "enabled" if item.enabled else "disabled",
            }
            for item in await self.store.list_clients()
        ]
        users = [
            {
                "id": str(item.id),
                "username": item.username,
                "email": item.email or "",
                "status": "enabled" if item.is_active else "disabled",
            }
            for item in await self.store.list_users()
        ]
        admins = [
            {
                "username": item.username,
                "display_name": item.display_name or "",
                "status": "enabled" if item.is_active else "disabled",
                "is_initial": "是" if item.is_initial else "否",
            }
            for item in await self.store.list_admins()
        ]
        return html_response(
            views.render_admin_console(
                label=actor.label,
                csrf=actor.csrf,
                notice=notice,
                client_requests=client_requests,
                grants=grants,
                clients=clients,
                users=users,
                admins=admins,
            ),
        )

    async def setup_page(self) -> Response:
        if await self.store.count_admins() > 0:
            return html_response(
                views.render_message(
                    "已完成初始化",
                    "初始管理员已创建，设置向导已永久关闭。",
                    actions=[("管理员登录", "/admin/login")],
                ),
                403,
            )
        lt = await self.sessions.new_form_token("setup")
        return html_response(views.render_admin_setup(action="/admin/setup", lt=lt, error=""))

    async def setup(self, request: Request, form: dict[str, str]) -> Response:
        valid_lt = await self.sessions.consume_form_token("setup", form.get("lt", ""))
        username = form.get("username", "").strip()
        password = form.get("password", "")
        display_name = form.get("display_name", "").strip()
        error = (
            validation.username_error(username)
            or validation.password_error(password, 10)
            or validation.validate_fields({"display_name": display_name})
        )

        async def retry(message: str, status: int = 200) -> Response:
            lt = await self.sessions.new_form_token("setup")
            return html_response(views.render_admin_setup(action="/admin/setup", lt=lt, error=message), status)

        if not valid_lt:
            return await retry("表单已失效，请重新提交", 400)
        if error:
            return await retry(error)
        admin = await self.store.create_initial_admin(username, password, display_name, by=SYSTEM_ACTOR_ID)
        if admin is None:
            return html_response(
                views.render_message(
                    "已完成初始化", "初始管理员已存在，向导已关闭。", actions=[("管理员登录", "/admin/login")]
                ),
                403,
            )
        await self.store.audit("admin.setup", "admin", by=admin.id, actor=username, ip=client_ip(request))
        sid = await self.identity.start_session("admin", admin)
        response = RedirectResponse("/admin", status_code=303)
        self.identity.set_cookie(response, "admin", sid)
        return response

    async def login_page(self) -> Response:
        if await self.store.count_admins() == 0:
            return RedirectResponse("/admin/setup", status_code=302)
        lt = await self.sessions.new_form_token("admin_login")
        return html_response(
            views.render_login(action="/admin/login", lt=lt, continue_url="/admin", error="", admin=True)
        )

    async def login(self, request: Request, form: dict[str, str]) -> Response:
        valid_lt = await self.sessions.consume_form_token("admin_login", form.get("lt", ""))
        username = form.get("username", "").strip()

        async def retry(message: str, status: int = 200) -> Response:
            lt = await self.sessions.new_form_token("admin_login")
            return html_response(
                views.render_login(action="/admin/login", lt=lt, continue_url="/admin", error=message, admin=True),
                status,
            )

        if not valid_lt:
            return await retry("表单已失效，请重新登录", 400)
        account, error = await self.identity.authenticate(
            "admin", username, form.get("password", ""), client_ip(request)
        )
        if account is None:
            return await retry(error)
        await self.store.audit("admin.login", "admin", by=account.id, actor=username, ip=client_ip(request))
        sid = await self.identity.start_session("admin", account)
        response = RedirectResponse("/admin", status_code=303)
        self.identity.set_cookie(response, "admin", sid)
        return response

    async def logout(self, request: Request) -> Response:
        response = RedirectResponse("/admin/login", status_code=303)
        await self.identity.logout("admin", request, response)
        return response

    async def review(self, request: Request, form: dict[str, str]) -> Response:
        actor = await self._guard(request, form)
        if isinstance(actor, Response):
            return actor
        action = form.get("action", "")
        target_id = self._target_id(form)
        note = form.get("note", "").strip()
        if field_error := validation.length_error("note", note):
            return _back("/admin", field_error)
        if action in {"approve_client", "reject_client"}:
            result, client = await self.store.review_client_request(
                target_id, action == "approve_client", note, actor.username, by=actor.id
            )
            messages = {
                validation.Result.OK: f"接入申请已通过，Client ID：{client.client_id}" if client else "接入申请已拒绝",
                validation.Result.MISSING: "申请不存在",
                validation.Result.NOT_PENDING: "该申请已审核，请勿重复操作",
            }
            await self.store.audit("client_request.reviewed", "admin", by=actor.id, actor=actor.username, target=action)
            return _back("/admin", messages[result])
        if action in {"approve_grant", "reject_grant", "revoke_grant"}:
            decision = {"approve_grant": "approve", "reject_grant": "reject", "revoke_grant": "revoke"}[action]
            result = await self.store.review_grant(target_id, decision, note, actor.username, by=actor.id)
            messages = {
                validation.Result.OK: "授权申请已处理",
                validation.Result.MISSING: "授权记录不存在",
                validation.Result.NOT_PENDING: "该申请已审核，请勿重复操作",
                validation.Result.NOT_APPROVED: "只能撤销已通过的授权",
            }
            await self.store.audit("grant.reviewed", "admin", by=actor.id, actor=actor.username, target=action)
            return _back("/admin", messages[result])
        return _back("/admin", "未知操作")

    async def toggle(self, request: Request, form: dict[str, str]) -> Response:
        actor = await self._guard(request, form)
        if isinstance(actor, Response):
            return actor
        action = form.get("action", "")
        kinds: dict[str, Literal["client", "user"]] = {"toggle_client": "client", "toggle_user": "user"}
        kind = kinds.get(action)
        if kind is None:
            return _back("/admin", "未知操作")
        changed = await self.store.flip_active(kind, self._target_id(form), by=actor.id)
        await self.store.audit("entity.toggled", "admin", by=actor.id, actor=actor.username, target=kind)
        return _back("/admin", "状态已更新" if changed else "对象不存在")

    async def create_admin(self, request: Request, form: dict[str, str]) -> Response:
        actor = await self._guard(request, form)
        if isinstance(actor, Response):
            return actor
        username = form.get("username", "").strip()
        password = form.get("password", "")
        display_name = form.get("display_name", "").strip()
        error = (
            validation.username_error(username)
            or validation.password_error(password, 10)
            or validation.validate_fields({"display_name": display_name})
        )
        if error:
            return _back("/admin", error)
        created = await self.store.create_admin(username, password, display_name, by=actor.id)
        await self.store.audit("admin.created", "admin", by=actor.id, actor=actor.username, target=username)
        return _back("/admin", f"管理员 {username} 已创建" if created else "管理员用户名已存在")
