"""页面渲染：纯标准库 HTML，所有外部输入统一转义，无模板引擎依赖。"""

from collections.abc import Sequence
from html import escape

from fastapi.responses import HTMLResponse

from app.services import validation

_STYLE = """
:root { color-scheme: light; }
* { box-sizing: border-box; }
body { margin: 0; min-height: 100vh; background: #f5f7fb; color: #1f2937;
  font-family: -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
a { color: #4f46e5; text-decoration: none; }
a:hover { text-decoration: underline; }
.card { width: min(460px, 92vw); margin: 7vh auto; background: #fff; border: 1px solid #e5e7eb;
  border-radius: 14px; box-shadow: 0 12px 32px rgba(31,41,55,.08); padding: 32px; }
.brand { font-size: 12px; letter-spacing: .14em; color: #6366f1; font-weight: 700; }
h1 { margin: 10px 0 6px; font-size: 23px; }
h2 { margin: 0 0 6px; font-size: 17px; }
p.sub, .hint { margin: 0 0 20px; color: #6b7280; font-size: 13px; line-height: 1.7; }
label { display: block; font-size: 13px; font-weight: 600; margin: 14px 0 6px; }
input[type=text], input[type=email], input[type=password], textarea {
  width: 100%; padding: 9px 11px; border: 1px solid #d1d5db; border-radius: 8px;
  font-size: 14px; outline: none; background: #fff; color: #1f2937; }
input:focus, textarea:focus { border-color: #6366f1; box-shadow: 0 0 0 3px rgba(99,102,241,.14); }
textarea { min-height: 76px; resize: vertical; }
button, .btn { display: inline-block; padding: 8px 13px; border: 1px solid #d1d5db; border-radius: 8px;
  background: #fff; color: #374151; font-size: 13px; font-weight: 600; cursor: pointer; text-decoration: none; }
button.primary, .btn.primary { background: #4f46e5; border-color: #4f46e5; color: #fff; }
button.danger { color: #b91c1c; border-color: #fecaca; background: #fef2f2; }
button:hover, .btn:hover { filter: brightness(.96); }
button.block { width: 100%; margin-top: 22px; padding: 11px; }
.links { margin-top: 18px; text-align: center; font-size: 13px; color: #9ca3af; }
.links a { font-weight: 600; }
.error { background: #fef2f2; border: 1px solid #fecaca; color: #b91c1c; padding: 10px 12px;
  border-radius: 8px; font-size: 13px; margin-bottom: 16px; }
.notice { background: #ecfdf5; border: 1px solid #a7f3d0; color: #047857; padding: 10px 12px;
  border-radius: 8px; font-size: 13px; margin-bottom: 16px; }
.info { background: #eef2ff; border: 1px solid #c7d2fe; color: #3730a3; padding: 10px 12px;
  border-radius: 8px; font-size: 13px; margin-bottom: 16px; word-break: break-all; }
footer { margin-top: 22px; font-size: 12px; color: #9ca3af; text-align: center; line-height: 1.7; }
.topbar { background: #fff; border-bottom: 1px solid #e5e7eb; padding: 14px 0; margin-bottom: 24px; }
.topbar .inner { width: min(1180px, 94vw); margin: 0 auto; display: flex;
  align-items: center; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.topbar .who { display: flex; align-items: center; gap: 14px; font-size: 13px; color: #4b5563; }
.wrap { width: min(1180px, 94vw); margin: 0 auto 60px; }
.stats { display: grid; grid-template-columns: repeat(auto-fit, minmax(170px, 1fr)); gap: 14px; margin-bottom: 22px; }
.stat { background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 18px 20px; }
.stat .value { font-size: 26px; font-weight: 700; color: #312e81; }
.stat .label { font-size: 12px; color: #6b7280; margin-top: 4px; }
.panel { background: #fff; border: 1px solid #e5e7eb; border-radius: 12px; padding: 22px;
  margin-bottom: 20px; box-shadow: 0 4px 16px rgba(31,41,55,.04); }
table { width: 100%; border-collapse: collapse; font-size: 13px; }
th, td { text-align: left; padding: 10px; border-bottom: 1px solid #f0f2f7; vertical-align: middle; }
th { color: #6b7280; font-weight: 600; background: #fafbfe; }
tr:last-child td { border-bottom: 0; }
.muted { color: #9ca3af; font-size: 12px; }
.code { font-family: ui-monospace, SFMono-Regular, Menlo, monospace; font-size: 12px;
  color: #475569; word-break: break-all; }
.badge { display: inline-block; padding: 3px 9px; border-radius: 999px; font-size: 12px; font-weight: 600; }
.badge.pending { background: #fef3c7; color: #92400e; }
.badge.approved { background: #d1fae5; color: #065f46; }
.badge.rejected { background: #fee2e2; color: #991b1b; }
.badge.revoked { background: #f1f5f9; color: #475569; }
.badge.enabled { background: #d1fae5; color: #065f46; }
.badge.disabled { background: #fee2e2; color: #991b1b; }
form.inline { display: inline; margin-right: 6px; }
input.small { width: 150px; padding: 6px 8px; font-size: 12px; }
.actions { display: flex; gap: 10px; margin-top: 20px; flex-wrap: wrap; }
.empty { color: #9ca3af; font-size: 13px; padding: 14px 0; }
"""

_STATUS_LABEL = {
    validation.Status.PENDING: "待审核",
    validation.Status.APPROVED: "已通过",
    validation.Status.REJECTED: "已拒绝",
    validation.Status.REVOKED: "已撤销",
    "enabled": "启用",
    "disabled": "停用",
}


def html_response(page: str, status_code: int = 200) -> HTMLResponse:
    """页面响应统一禁用缓存，避免登录态页面被中间层留存。"""
    return HTMLResponse(page, status_code=status_code, headers={"Cache-Control": "no-store"})


def _esc(value: object) -> str:
    return escape("" if value is None else str(value), quote=True)


def _badge(status: str) -> str:
    kind = status if status in _STATUS_LABEL else "revoked"
    return f'<span class="badge {kind}">{_esc(_STATUS_LABEL.get(status, status))}</span>'


def _shell(title: str, content: str, *, wide: bool = False, topbar: str = "") -> str:
    body = (
        f'<div class="topbar"><div class="inner">{topbar}</div></div><main class="wrap">{content}</main>'
        if wide
        else f'<main class="card">{content}</main>'
    )
    return (
        "<!doctype html>\n"
        '<html lang="zh-CN"><head><meta charset="utf-8">'
        '<meta name="viewport" content="width=device-width, initial-scale=1">'
        f"<title>{_esc(title)} · AuthCenter</title><style>{_STYLE}</style></head>"
        f"<body>{body}</body></html>"
    )


def _brand_block(brand: str) -> str:
    return f'<div class="brand">{_esc(brand)}</div>'


def _notice(notice: str) -> str:
    return f'<div class="notice">{_esc(notice)}</div>' if notice else ""


def _error(error: str) -> str:
    return f'<div class="error">{_esc(error)}</div>' if error else ""


def render_message(title: str, message: str, *, actions: Sequence[tuple[str, str]] | None = None) -> str:
    """通用提示页：未授权、已初始化、提交结果等。"""
    buttons = ""
    if actions:
        buttons = (
            '<div class="actions">'
            + "".join(
                f'<a class="btn{" primary" if index == 0 else ""}" href="{_esc(url)}">{_esc(label)}</a>'
                for index, (label, url) in enumerate(actions)
            )
            + "</div>"
        )
    content = (
        _brand_block("AUTHCENTER · 统一认证")
        + f"<h1>{_esc(title)}</h1>"
        + f'<p class="sub">{_esc(message)}</p>'
        + buttons
        + "<footer>OAuth 2.0 授权码 + PKCE · 统一身份认证</footer>"
    )
    return _shell(title, content)


def render_landing() -> str:
    """未登录首页。"""
    content = (
        _brand_block("AUTHCENTER · 统一认证")
        + "<h1>统一身份认证</h1>"
        + '<p class="sub">登录后可查看已授权的应用、申请新应用授权；应用方请提交接入申请。</p>'
        + '<div class="actions"><a class="btn primary" href="/login">用户登录</a>'
        + '<a class="btn" href="/register">注册账号</a>'
        + '<a class="btn" href="/apply">应用接入申请</a></div>'
        + '<div class="links"><a href="/apply/status">查询接入申请进度</a> · '
        + '<a href="/admin">管理员入口</a></div>'
        + "<footer>OAuth 2.0 授权码 + PKCE · 用户与管理员账号完全独立</footer>"
    )
    return _shell("首页", content)


def render_login(*, action: str, lt: str, continue_url: str, error: str, admin: bool = False) -> str:
    """登录表单；admin=True 时渲染管理员入口（无注册链接）。"""
    title = "管理员登录" if admin else "用户登录"
    links = (
        '<div class="links"><a href="/admin/setup">首次设置管理员</a></div>'
        if admin
        else '<div class="links"><a href="/register">还没有账号？立即注册</a> · <a href="/">返回首页</a></div>'
    )
    footer = "<footer>会话 Cookie 与用户端物理隔离</footer>" if admin else "<footer>统一身份认证</footer>"
    content = (
        _brand_block("AUTHCENTER · 管理员" if admin else "AUTHCENTER · 用户")
        + f"<h1>{_esc(title)}</h1>"
        + '<p class="sub">用户与管理员为两套完全独立的账号，不能互相登录。</p>'
        + _error(error)
        + f'<form method="post" action="{_esc(action)}" autocomplete="on">'
        + f'<input type="hidden" name="lt" value="{_esc(lt)}">'
        + f'<input type="hidden" name="continue" value="{_esc(continue_url)}">'
        + '<label for="username">用户名</label>'
        + '<input id="username" name="username" type="text" autocomplete="username" required autofocus>'
        + '<label for="password">密码</label>'
        + '<input id="password" name="password" type="password" autocomplete="current-password" required>'
        + '<button class="primary block" type="submit">登录</button></form>'
        + links
        + footer
    )
    return _shell(title, content)


def render_register(*, action: str, lt: str, error: str) -> str:
    """用户自助注册表单（只产生普通用户）。"""
    content = (
        _brand_block("AUTHCENTER · 用户注册")
        + "<h1>注册用户账号</h1>"
        + '<p class="sub">注册后默认没有任何应用授权，可在首页提交授权申请，由管理员审核。</p>'
        + _error(error)
        + f'<form method="post" action="{_esc(action)}">'
        + f'<input type="hidden" name="lt" value="{_esc(lt)}">'
        + '<label for="username">用户名</label><input id="username" name="username" type="text" required autofocus>'
        + '<label for="password">密码（至少 8 位）</label>'
        + '<input id="password" name="password" type="password" minlength="8" required>'
        + '<label for="display_name">显示名称</label><input id="display_name" name="display_name" type="text">'
        + '<label for="email">邮箱</label><input id="email" name="email" type="email">'
        + '<button class="primary block" type="submit">注册并登录</button></form>'
        + '<div class="links"><a href="/login">已有账号？去登录</a></div>'
        + "<footer>注册账号永远不具备管理员权限</footer>"
    )
    return _shell("注册", content)


def _table(headers: Sequence[str], rows: Sequence[str]) -> str:
    head = "".join(f"<th>{_esc(item)}</th>" for item in headers)
    if not rows:
        return f'<table><tr>{head}</tr></table><div class="empty">暂无数据</div>'
    return f"<table><tr>{head}</tr>{''.join(rows)}</table>"


def render_home(
    *,
    label: str,
    csrf: str,
    notice: str,
    approved: Sequence[dict[str, str]],
    available: Sequence[dict[str, str]],
    requests: Sequence[dict[str, str]],
) -> str:
    """用户首页：我的授权应用、可申请应用、申请流水。"""
    topbar = (
        _brand_block("AUTHCENTER · 用户中心")
        + f'<div class="who"><span>当前用户：{_esc(label)}</span>'
        + '<a href="/apply">应用接入申请</a><a href="/logout">退出登录</a></div>'
    )
    app_rows = [
        "<tr>"
        f"<td>{_esc(item['name'])}</td>"
        f'<td class="code">{_esc(item["home_url"])}</td>'
        f"<td>{_badge('approved')}</td>"
        f'<td><a class="btn" href="{_esc(item["home_url"])}" rel="noopener">进入应用</a></td>'
        "</tr>"
        for item in approved
    ]
    apply_rows = [
        "<tr>"
        f"<td>{_esc(item['name'])}</td>"
        f'<td class="code">{_esc(item["client_id"])}</td>'
        '<td><form class="inline" method="post" action="/grants/request">'
        f'<input type="hidden" name="csrf" value="{_esc(csrf)}">'
        f'<input type="hidden" name="client_pk" value="{_esc(item["id"])}">'
        '<input class="small" type="text" name="reason" placeholder="申请理由（选填）"> '
        '<button class="primary" type="submit">申请授权</button></form></td>'
        "</tr>"
        for item in available
    ]
    request_rows = [
        f"<tr><td>{_esc(item['name'])}</td><td>{_badge(item['status'])}</td><td>{_esc(item['review_note'])}</td></tr>"
        for item in requests
    ]
    content = (
        _notice(notice)
        + '<div class="stats">'
        + f'<div class="stat"><div class="value">{len(approved)}</div><div class="label">已授权应用</div></div>'
        + f'<div class="stat"><div class="value">{len(available)}</div><div class="label">可申请应用</div></div>'
        + f'<div class="stat"><div class="value">{len(requests)}</div><div class="label">我的申请记录</div></div>'
        + "</div>"
        + '<section class="panel"><h2>我已授权的应用</h2>'
        + '<p class="hint">应用跳转本系统时，已登录会话会直接完成登录，无需再次输入密码。</p>'
        + _table(("应用", "入口地址", "状态", "操作"), app_rows)
        + "</section>"
        + '<section class="panel"><h2>申请应用授权</h2>'
        + '<p class="hint">选择应用提交申请，管理员通过后即可从该应用免密登录。</p>'
        + _table(("应用", "Client ID", "操作"), apply_rows)
        + "</section>"
        + '<section class="panel"><h2>我的申请记录</h2>'
        + _table(("应用", "状态", "审核备注"), request_rows)
        + "</section>"
        + "<footer>OAuth 2.0 授权码 + PKCE · 统一身份认证</footer>"
    )
    return _shell("用户中心", content, wide=True, topbar=topbar)


def render_apply_form(*, action: str, lt: str, error: str, values: dict[str, str]) -> str:
    """匿名应用接入申请表单。"""

    def field(name: str, label: str, *, textarea: bool = False, hint: str = "") -> str:
        value = _esc(values.get(name, ""))
        control = (
            f'<textarea id="{name}" name="{name}">{value}</textarea>'
            if textarea
            else f'<input id="{name}" name="{name}" type="text" value="{value}">'
        )
        return f'<label for="{name}">{_esc(label)}</label>{control}' + (
            f'<p class="hint">{_esc(hint)}</p>' if hint else ""
        )

    content = (
        _brand_block("AUTHCENTER · 应用接入")
        + "<h1>应用接入申请</h1>"
        + '<p class="sub">填写应用信息，由管理员审核。通过后生成 Client ID，应用即可通过标准授权码流程接入。</p>'
        + _error(error)
        + f'<form method="post" action="{_esc(action)}">'
        + f'<input type="hidden" name="lt" value="{_esc(lt)}">'
        + field("name", "应用名称 *")
        + field("home_url", "应用首页地址 *", hint="例如 http://127.0.0.1:9100/")
        + field("redirect_uris", "回调地址 *", textarea=True, hint="每行一个，必须精确匹配，不支持通配符")
        + field("description", "应用说明", textarea=True)
        + field("contact_name", "联系人 *")
        + field("contact_email", "联系邮箱 *")
        + field("purpose", "接入用途", textarea=True)
        + '<button class="primary block" type="submit">提交申请</button></form>'
        + '<div class="links"><a href="/apply/status">查询申请进度</a> · <a href="/">返回首页</a></div>'
        + "<footer>审核结果凭申请编号与联系邮箱查询</footer>"
    )
    return _shell("应用接入申请", content)


def render_apply_success(public_id: str, email: str) -> str:
    """提交成功页：展示申请编号。"""
    return render_message(
        "申请已提交",
        f"申请编号 {public_id}，请使用编号与联系邮箱 {email} 查询审核进度。管理员通过后会生成 Client ID。",
        actions=[("查询进度", "/apply/status"), ("返回首页", "/")],
    )


def render_apply_status(*, public_id: str, email: str, result: dict[str, str] | None, error: str) -> str:
    """匿名进度查询页（GET 表单，无额外提交端点）。"""
    result_html = ""
    if result:
        result_html = (
            '<div class="info">'
            f"申请编号：{_esc(result['public_id'])}<br>应用名称：{_esc(result['name'])}<br>"
            f"状态：{_STATUS_LABEL.get(result['status'], result['status'])}<br>"
            f"审核备注：{_esc(result['review_note'])}<br>"
            f'Client ID：<span class="code">{_esc(result["client_id"])}</span>'
            "</div>"
        )
    content = (
        _brand_block("AUTHCENTER · 进度查询")
        + "<h1>查询接入申请</h1>"
        + '<p class="sub">输入提交时获得的申请编号与联系邮箱。</p>'
        + _error(error)
        + '<form method="get" action="/apply/status">'
        + '<label for="public_id">申请编号</label>'
        + f'<input id="public_id" name="public_id" type="text" value="{_esc(public_id)}" required>'
        + '<label for="email">联系邮箱</label>'
        + f'<input id="email" name="email" type="email" value="{_esc(email)}" required>'
        + '<button class="primary block" type="submit">查询</button></form>'
        + result_html
        + '<div class="links"><a href="/apply">提交新的接入申请</a> · <a href="/">返回首页</a></div>'
        + "<footer>不会公开列举全部申请</footer>"
    )
    return _shell("查询进度", content)


def render_admin_setup(*, action: str, lt: str, error: str) -> str:
    """一次性初始管理员设置向导。"""
    content = (
        _brand_block("AUTHCENTER · 初始化")
        + "<h1>设置初始管理员</h1>"
        + '<p class="sub">系统尚未创建任何管理员。此向导只能执行一次，创建后永久关闭；'
        + "管理员账号与用户账号完全独立。</p>"
        + _error(error)
        + f'<form method="post" action="{_esc(action)}">'
        + f'<input type="hidden" name="lt" value="{_esc(lt)}">'
        + '<label for="username">管理员用户名</label>'
        + '<input id="username" name="username" type="text" required autofocus>'
        + '<label for="password">密码（至少 10 位）</label>'
        + '<input id="password" name="password" type="password" minlength="10" required>'
        + '<label for="display_name">显示名称</label><input id="display_name" name="display_name" type="text">'
        + '<button class="primary block" type="submit">创建并登录</button></form>'
        + "<footer>并发下由数据库 advisory lock 保证只产生一个初始管理员</footer>"
    )
    return _shell("初始设置", content)


def render_admin_console(
    *,
    label: str,
    csrf: str,
    notice: str,
    client_requests: Sequence[dict[str, str]],
    grants: Sequence[dict[str, str]],
    clients: Sequence[dict[str, str]],
    users: Sequence[dict[str, str]],
    admins: Sequence[dict[str, str]],
) -> str:
    """管理员控制台：两类审核 + 应用/用户/管理员管理。"""
    topbar = (
        _brand_block("AUTHCENTER · 管理后台")
        + f'<div class="who"><span>管理员：{_esc(label)}</span><a href="/admin/logout">退出登录</a></div>'
    )
    pending_client = sum(1 for item in client_requests if item["status"] == validation.Status.PENDING)
    pending_grant = sum(1 for item in grants if item["status"] == validation.Status.PENDING)

    def hidden(target_id: str) -> str:
        return (
            f'<input type="hidden" name="csrf" value="{_esc(csrf)}">'
            f'<input type="hidden" name="id" value="{_esc(target_id)}">'
        )

    def action_form(endpoint: str, target_id: str, action: str, text: str, *, danger: bool = False) -> str:
        css = "danger" if danger else "primary"
        return (
            f'<form class="inline" method="post" action="{endpoint}">'
            + hidden(target_id)
            + f'<input type="hidden" name="action" value="{action}">'
            + f'<button type="submit" class="{css}">{_esc(text)}</button></form>'
        )

    def toggle_cell(item: dict[str, str], kind: str) -> str:
        enabled = item["status"] == "enabled"
        button = action_form(
            "/admin/toggle",
            item["id"],
            f"toggle_{kind}",
            "停用" if enabled else "启用",
            danger=enabled and kind == "client",
        )
        return f"<td>{button}</td>"

    app_request_rows = [
        "<tr>"
        f"<td>{_esc(item['public_id'])}</td>"
        f"<td>{_esc(item['name'])}</td>"
        f'<td class="code">{_esc(item["home_url"])}</td>'
        f'<td class="code">{_esc(item["redirect_uris"])}</td>'
        f'<td>{_esc(item["contact_name"])}<br><span class="muted">{_esc(item["contact_email"])}</span></td>'
        f"<td>{_esc(item['purpose'])}</td>"
        f"<td>{_badge(item['status'])}</td>"
        "<td>"
        + (
            action_form("/admin/review", item["id"], "approve_client", "通过")
            + action_form("/admin/review", item["id"], "reject_client", "拒绝", danger=True)
            if item["status"] == validation.Status.PENDING
            else f'<span class="muted">{_esc(item["client_id"])}</span>'
        )
        + "</td></tr>"
        for item in client_requests
    ]
    grant_rows_html = [
        "<tr>"
        f"<td>{_esc(item['username'])}</td>"
        f"<td>{_esc(item['client_name'])}</td>"
        f"<td>{_esc(item['reason'])}</td>"
        f"<td>{_badge(item['status'])}</td>"
        f"<td>{_esc(item['review_note'])}</td>"
        "<td>"
        + (
            action_form("/admin/review", item["id"], "approve_grant", "通过")
            + action_form("/admin/review", item["id"], "reject_grant", "拒绝", danger=True)
            if item["status"] == validation.Status.PENDING
            else action_form("/admin/review", item["id"], "revoke_grant", "撤销", danger=True)
            if item["status"] == validation.Status.APPROVED
            else ""
        )
        + "</td></tr>"
        for item in grants
    ]
    client_rows = [
        "<tr>"
        f"<td>{_esc(item['name'])}</td>"
        f'<td class="code">{_esc(item["client_id"])}</td>'
        f'<td class="code">{_esc(item["redirect_uris"])}</td>'
        f"<td>{_badge(item['status'])}</td>" + toggle_cell(item, "client") + "</tr>"
        for item in clients
    ]
    user_rows = [
        "<tr>"
        f"<td>{_esc(item['username'])}</td>"
        f"<td>{_esc(item['email'])}</td>"
        f"<td>{_badge(item['status'])}</td>" + toggle_cell(item, "user") + "</tr>"
        for item in users
    ]
    admin_rows = [
        f"<tr><td>{_esc(item['username'])}</td><td>{_esc(item['display_name'])}</td>"
        f"<td>{_badge(item['status'])}</td><td>{_esc(item['is_initial'])}</td></tr>"
        for item in admins
    ]
    content = (
        _notice(notice)
        + '<div class="stats">'
        + f'<div class="stat"><div class="value">{pending_client}</div><div class="label">待审接入申请</div></div>'
        + f'<div class="stat"><div class="value">{pending_grant}</div><div class="label">待审授权申请</div></div>'
        + f'<div class="stat"><div class="value">{len(clients)}</div><div class="label">已接入应用</div></div>'
        + f'<div class="stat"><div class="value">{len(users)}</div><div class="label">注册用户</div></div>'
        + "</div>"
        + '<section class="panel"><h2>应用接入申请</h2>'
        + '<p class="hint">通过后自动创建 OAuth 客户端（Client ID），回调地址按填写值精确匹配。</p>'
        + _table(("编号", "应用", "首页", "回调地址", "联系人", "用途", "状态", "操作"), app_request_rows)
        + "</section>"
        + '<section class="panel"><h2>用户授权申请</h2>'
        + '<p class="hint">只有「已通过」的用户才能从对应应用换取授权码；撤销即时生效。</p>'
        + _table(("用户", "应用", "申请理由", "状态", "审核备注", "操作"), grant_rows_html)
        + "</section>"
        + '<section class="panel"><h2>已接入应用</h2>'
        + _table(("应用", "Client ID", "回调地址", "状态", "操作"), client_rows)
        + "</section>"
        + '<section class="panel"><h2>用户账号</h2>'
        + _table(("用户名", "邮箱", "状态", "操作"), user_rows)
        + "</section>"
        + '<section class="panel"><h2>管理员账号</h2>'
        + _table(("用户名", "显示名称", "状态", "初始管理员"), admin_rows)
        + '<form method="post" action="/admin/admins" style="margin-top:18px">'
        + f'<input type="hidden" name="csrf" value="{_esc(csrf)}">'
        + '<div class="actions" style="margin:0">'
        + '<input class="small" type="text" name="username" placeholder="管理员用户名" required>'
        + '<input class="small" type="password" name="password" '
        + 'placeholder="密码（至少 10 位）" minlength="10" required>'
        + '<input class="small" type="text" name="display_name" placeholder="显示名称">'
        + '<button class="primary" type="submit">新增管理员</button></div></form>'
        + "</section>"
        + "<footer>管理员与用户账号、入口、会话完全独立</footer>"
    )
    return _shell("管理后台", content, wide=True, topbar=topbar)
