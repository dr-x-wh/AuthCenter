#!/usr/bin/env python3
# ruff: noqa: T201, S105, S310, PLR2004, PLR0915, ANN001, ARG002
"""AuthCenter 端到端冒烟测试（纯标准库 + 项目既有依赖，无需 pytest/httpx）。

覆盖：全表标准列（uuid 主键由数据库生成 UUIDv4、创建/更新主体与时间、
时区 Asia/Shanghai）、数据库约束分层（主键/非空/默认值/唯一落库、
无外键/触发器/CHECK）、首次设置向导并发唯一、用户/管理员完全隔离、应用层字段校验、
应用接入申请与审核、用户授权申请与审核、自定义统一登录协议两条登录路径、
挑战码与登录票据一次性、验票取身份、授权撤销即时生效、匿名限流、端点精简。

运行：``uv run --env-file .env python scripts/smoke_test.py``
脚本启动时会清空开发库业务表与 Redis 状态，因此可重复运行、断言数稳定。
"""

import asyncio
import base64
import hashlib
import html as html_lib
import json
import re
import secrets
import sys
import urllib.error
import urllib.parse
import urllib.request
import uuid
from http.cookiejar import CookieJar
from pathlib import Path
from threading import Thread

import asyncpg
from redis import asyncio as aioredis

BASE = "http://127.0.0.1:8000"
HOME_URL = "http://127.0.0.1:9100/"
REDIRECT = "http://127.0.0.1:9100/app/callback"
CONTACT_EMAIL = "ops@example.com"
ADMIN_NAME = "rootadmin"
ADMIN_PASSWORD = "Admin@2026"
USER_NAME = "alice"
USER_PASSWORD = "Alice@2026"

ROOT = Path(__file__).resolve().parents[1]
CHECKS = 0
FAILED: list[tuple[str, str]] = []


def _env() -> dict[str, str]:
    values: dict[str, str] = {}
    for line in (ROOT / ".env").read_text(encoding="utf-8").splitlines():
        if line.strip() and not line.startswith("#") and "=" in line:
            key, _, value = line.partition("=")
            values[key.strip()] = value.strip()
    return values


_TABLES = (
    "auth_users",
    "auth_admins",
    "auth_clients",
    "auth_client_requests",
    "auth_user_grants",
    "auth_audit_events",
)
_UNIQUE_CONSTRAINTS = {
    "uq_auth_users_username",
    "uq_auth_admins_username",
    "uq_auth_clients_client_id",
    "uq_auth_client_requests_public_id",
    "uq_auth_user_grants_pair",
}
_DEFAULT_COLUMNS = {
    ("auth_users", "is_active"),
    ("auth_users", "created_time"),
    ("auth_admins", "is_initial"),
    ("auth_clients", "enabled"),
    ("auth_clients", "redirect_uris"),
    ("auth_client_requests", "status"),
    ("auth_user_grants", "status"),
    ("auth_audit_events", "created_time"),
}

# 6 张表统一标准列：(数据类型, 是否可空, 数据库默认值关键字)
_STANDARD_COLUMNS = {
    "id": ("uuid", "NO", "gen_random_uuid"),
    "created_by": ("uuid", "NO", None),
    "created_time": ("timestamp with time zone", "NO", "now()"),
    "updated_by": ("uuid", "YES", None),
    "updated_time": ("timestamp with time zone", "YES", None),
}
_SYSTEM_ACTOR = uuid.UUID("00000000-0000-0000-0000-000000000000")
_UUID_TEXT = r"[0-9a-fA-F-]{36}"


def _pg_url() -> str:
    return _env()["DATABASE_URL"].replace("postgresql+asyncpg://", "postgresql://")


async def _reset_state() -> None:
    env = _env()
    conn = await asyncpg.connect(_pg_url())
    await conn.execute(f"TRUNCATE TABLE {', '.join(_TABLES)} RESTART IDENTITY CASCADE")
    await conn.close()
    redis = aioredis.Redis.from_url(env["REDIS_URL"], decode_responses=True)
    keys = [key async for key in redis.scan_iter(match="auth:*", count=500)]
    if keys:
        await redis.delete(*keys)
    await redis.aclose()


async def _check_schema() -> None:
    """验证约束分层：结构性约束落库，逻辑性约束全部在应用层。"""
    conn = await asyncpg.connect(_pg_url())

    primary_keys = await conn.fetchval(
        "SELECT COUNT(*) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE n.nspname = 'public' AND c.contype = 'p' AND t.relname LIKE 'auth_%'"
    )
    check("6 张业务表主键全部落库", primary_keys == len(_TABLES), f"count={primary_keys}")

    unique_names = {
        row["conname"]
        for row in await conn.fetch(
            "SELECT c.conname FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
            "JOIN pg_namespace n ON n.oid = t.relnamespace "
            "WHERE n.nspname = 'public' AND c.contype = 'u' AND t.relname LIKE 'auth_%'"
        )
    }
    check("唯一约束全部落库且命名规范", unique_names == _UNIQUE_CONSTRAINTS, str(sorted(unique_names)))

    not_null = await conn.fetchval(
        "SELECT COUNT(*) FROM information_schema.columns "
        "WHERE table_schema = 'public' AND table_name LIKE 'auth_%' AND is_nullable = 'NO'"
    )
    check("非空约束落库", not_null >= 30, f"count={not_null}")

    defaults = {
        (row["table_name"], row["column_name"])
        for row in await conn.fetch(
            "SELECT table_name, column_name FROM information_schema.columns "
            "WHERE table_schema = 'public' AND table_name LIKE 'auth_%' AND column_default IS NOT NULL"
        )
    }
    check("默认值全部落库（含两张表的 status）", defaults >= _DEFAULT_COLUMNS, str(sorted(_DEFAULT_COLUMNS - defaults)))

    foreign_keys = await conn.fetchval(
        "SELECT COUNT(*) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE n.nspname = 'public' AND c.contype = 'f' AND t.relname LIKE 'auth_%'"
    )
    check("数据库无外键（引用完整性在应用层）", foreign_keys == 0, f"count={foreign_keys}")

    check_constraints = await conn.fetchval(
        "SELECT COUNT(*) FROM pg_constraint c JOIN pg_class t ON t.oid = c.conrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE n.nspname = 'public' AND c.contype = 'c' AND t.relname LIKE 'auth_%'"
    )
    check("数据库无 CHECK 约束（字段校验在应用层）", check_constraints == 0, f"count={check_constraints}")

    triggers = await conn.fetchval(
        "SELECT COUNT(*) FROM pg_trigger g JOIN pg_class t ON t.oid = g.tgrelid "
        "JOIN pg_namespace n ON n.oid = t.relnamespace "
        "WHERE n.nspname = 'public' AND NOT g.tgisinternal"
    )
    check("数据库无触发器（updated_time 由应用层维护）", triggers == 0, f"count={triggers}")

    # ── 全表标准列：类型、可空性、数据库默认值与上海时区 ──────────────────
    columns = {
        (row["table_name"], row["column_name"]): row
        for row in await conn.fetch(
            "SELECT table_name, column_name, data_type, is_nullable, column_default "
            "FROM information_schema.columns WHERE table_schema = 'public' AND table_name LIKE 'auth_%'"
        )
    }
    missing = [f"{table}.{name}" for table in _TABLES for name in _STANDARD_COLUMNS if (table, name) not in columns]
    check("6 张表均具备 5 个标准列", not missing, str(missing))
    mismatched = [
        f"{table}.{name}"
        for table in _TABLES
        for name, (data_type, nullable, _) in _STANDARD_COLUMNS.items()
        if (columns[(table, name)]["data_type"], columns[(table, name)]["is_nullable"]) != (data_type, nullable)
    ]
    check("标准列类型与可空性全部正确", not mismatched, str(mismatched))
    id_defaults = [str(columns[(table, "id")]["column_default"] or "") for table in _TABLES]
    check("id 默认值由数据库生成 UUIDv4", all("gen_random_uuid" in value for value in id_defaults), str(id_defaults))
    time_defaults = [str(columns[(table, "created_time")]["column_default"] or "") for table in _TABLES]
    check("created_time 默认数据库当前时间", all("now()" in value for value in time_defaults), str(time_defaults))
    no_default = [
        f"{table}.{name}"
        for table in _TABLES
        for name in ("created_by", "updated_by", "updated_time")
        if columns[(table, name)]["column_default"] is not None
    ]
    check("created_by / updated_* 无数据库默认值", not no_default, str(no_default))
    check("会话时区为 Asia/Shanghai", await conn.fetchval("SHOW timezone") == "Asia/Shanghai")
    check("时间按上海 +08 呈现", await conn.fetchval("SELECT EXTRACT(TIMEZONE FROM now())") == 28800)

    # 实际写入：uuid 主键确实由数据库生成、created_by 的 NOT NULL 确实落库生效。
    generated = await conn.fetchval(
        "INSERT INTO auth_users (username, password_hash, created_by) "
        "VALUES ('__schema_probe__', 'x', $1::uuid) RETURNING id",
        _SYSTEM_ACTOR,
    )
    check("数据库生成 UUIDv4 主键", isinstance(generated, uuid.UUID) and generated.version == 4, str(generated))
    rejected = False
    try:
        await conn.execute("INSERT INTO auth_users (username, password_hash) VALUES ('__no_creator__', 'x')")
    except asyncpg.NotNullViolationError:
        rejected = True
    check("created_by 缺失被数据库拒绝", rejected)
    await conn.execute("DELETE FROM auth_users WHERE username IN ('__schema_probe__', '__no_creator__')")

    await conn.close()


async def _check_column_values(verified_id: str) -> None:
    """业务流程跑完后校验标准列的实际取值，确认主体与时间写入链路贯通。"""
    conn = await asyncpg.connect(_pg_url())
    user_id = await conn.fetchval("SELECT id FROM auth_users WHERE username = $1", USER_NAME)
    admin_id = await conn.fetchval("SELECT id FROM auth_admins WHERE username = $1", ADMIN_NAME)
    user_row = await conn.fetchrow("SELECT * FROM auth_users WHERE username = $1", USER_NAME)
    check("用户主键为数据库生成的 UUIDv4", isinstance(user_id, uuid.UUID) and user_id.version == 4, str(user_id))
    check("验票返回的身份 id 与数据库主键一致", verified_id == str(user_id), f"{verified_id} vs {user_id}")
    check("自助注册的 created_by 为系统保留主体", user_row["created_by"] == _SYSTEM_ACTOR, str(user_row["created_by"]))
    check("created_time 为带时区时间", user_row["created_time"].tzinfo is not None, str(user_row["created_time"]))

    grant = await conn.fetchrow("SELECT * FROM auth_user_grants WHERE user_id = $1", user_id)
    check("授权申请的 created_by 为申请人", grant["created_by"] == user_id, str(grant["created_by"]))
    check("审核后的 updated_by 为管理员", grant["updated_by"] == admin_id, str(grant["updated_by"]))
    check("审核后的 updated_time 由应用层补齐", grant["updated_time"] is not None, str(grant["updated_time"]))

    audit = await conn.fetchrow("SELECT * FROM auth_audit_events LIMIT 1")
    check(
        "审计流水只追加，updated_* 恒为 NULL",
        audit["updated_by"] is None and audit["updated_time"] is None,
        f"{audit['updated_by']} / {audit['updated_time']}",
    )
    check(
        "审计流水 created_by 为合法主体 UUID",
        isinstance(audit["created_by"], uuid.UUID) and audit["created_by"] in {user_id, admin_id, _SYSTEM_ACTOR},
        str(audit["created_by"]),
    )
    await conn.close()


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl) -> None:
        return None


class Result:
    def __init__(self, status: int, headers: list[tuple[str, str]], body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    def header(self, name: str) -> str:
        for key, value in self.headers:
            if key.lower() == name.lower():
                return value
        return ""

    def cookies(self) -> list[str]:
        return [value for key, value in self.headers if key.lower() == "set-cookie"]

    @property
    def text(self) -> str:
        return self.body.decode("utf-8", errors="replace")

    def json(self) -> dict:
        try:
            return json.loads(self.text)
        except json.JSONDecodeError:
            return {}


class Client:
    def __init__(self) -> None:
        self.jar = CookieJar()
        self.opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(self.jar), NoRedirect())

    def call(
        self,
        url: str,
        *,
        data: dict[str, str] | None = None,
        headers: dict[str, str] | None = None,
    ) -> Result:
        hdrs = dict(headers or {})
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode("utf-8")
            hdrs["Content-Type"] = "application/x-www-form-urlencoded"
        request = urllib.request.Request(url, data=body, headers=hdrs)
        try:
            with self.opener.open(request, timeout=15) as response:
                return Result(response.status, list(response.headers.items()), response.read())
        except urllib.error.HTTPError as exc:
            return Result(exc.code, list(exc.headers.items()), exc.read())


def check(name: str, ok: bool, detail: str = "") -> None:
    global CHECKS  # noqa: PLW0603
    CHECKS += 1
    if not ok:
        FAILED.append((name, detail))
    print(f"{'PASS' if ok else 'FAIL'} [{CHECKS:03d}] {name}" + (f" — {detail}" if detail and not ok else ""))


def _session_key(client: Client, kind: str = "user") -> str:
    """从 CookieJar 取出会话 id，拼出对应的 Redis key。"""
    name = "AUTH_USER_SID" if kind == "user" else "AUTH_ADMIN_SID"
    namespace = _env().get("REDIS_NAMESPACE", "auth")
    for cookie in client.jar:
        if cookie.name == name:
            return f"{namespace}:sso:{kind}:{cookie.value}"
    return ""


def _redis_session(key: str, *, action: str = "ttl", value: int = 0) -> int:
    """对会话 key 执行 ttl / expire / exists，用于验证长期会话与滑动续期。"""
    env = _env()

    async def run() -> int:
        redis = aioredis.Redis.from_url(env["REDIS_URL"], decode_responses=True)
        if action == "ttl":
            result = await redis.ttl(key)
        elif action == "expire":
            result = await redis.expire(key, value)
        else:
            result = await redis.exists(key)
        await redis.aclose()
        return int(result)

    return asyncio.run(run())


def hidden(page: str, name: str) -> str:
    match = re.search(rf'name="{re.escape(name)}" value="([^"]*)"', page)
    return html_lib.unescape(match.group(1)) if match else ""


def form_lt(client: Client, path: str) -> str:
    return hidden(client.call(BASE + path).text, "lt")


def form_id(page: str, action: str) -> str:
    for form in re.findall(r'<form[^>]*action="/admin/review"[^>]*>(.*?)</form>', page, re.DOTALL):
        if f'name="action" value="{action}"' in form:
            match = re.search(rf'name="id" value="({_UUID_TEXT})"', form)
            if match:
                return match.group(1)
    return ""


def notice(result: Result) -> str:
    return urllib.parse.parse_qs(urllib.parse.urlsplit(result.header("Location")).query).get("notice", [""])[0]


def b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=")


def make_authorize(client_id: str, **overrides: str) -> tuple[str, str]:
    proof = secrets.token_urlsafe(50)
    params = {
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "state": "state-alpha",
        "challenge": b64url(hashlib.sha256(proof.encode("ascii")).digest()),
    }
    params.update(overrides)
    return f"{BASE}/sso/authorize?{urllib.parse.urlencode(params)}", proof


def issue_ticket(client: Client, client_id: str) -> tuple[str, str]:
    url, proof = make_authorize(client_id)
    result = client.call(url)
    location = result.header("Location")
    if result.status != 302 or not location.startswith(REDIRECT):
        return "", proof
    ticket = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("ticket", [""])[0]
    return ticket, proof


def verify(ticket: str, client_id: str, proof: str, **overrides: str) -> Result:
    payload = {
        "ticket": ticket,
        "client_id": client_id,
        "redirect_uri": REDIRECT,
        "proof": proof,
    }
    payload.update(overrides)
    return Client().call(f"{BASE}/sso/verify", data=payload)


def apply_payload(lt: str, name: str = "演示应用") -> dict[str, str]:
    return {
        "lt": lt,
        "name": name,
        "home_url": HOME_URL,
        "redirect_uris": REDIRECT,
        "description": "端到端冒烟测试应用",
        "contact_name": "张三",
        "contact_email": CONTACT_EMAIL,
        "purpose": "统一登录",
    }


def main() -> None:
    asyncio.run(_reset_state())
    asyncio.run(_check_schema())
    anon = Client()

    # ── 1. 基础与端点裁剪 ────────────────────────────────────────────────
    check("健康检查就绪", anon.call(f"{BASE}/health/ready").status == 200)
    landing = anon.call(f"{BASE}/")
    check("未登录首页展示用户入口", landing.status == 200 and "用户登录" in landing.text)
    check("未初始化时 /admin 跳设置向导", anon.call(f"{BASE}/admin").header("Location") == "/admin/setup")
    check("设置向导页面可访问", "设置初始管理员" in anon.call(f"{BASE}/admin/setup").text)
    check("注册页可访问", "注册用户账号" in anon.call(f"{BASE}/register").text)
    check("接入申请表可访问", "应用接入申请" in anon.call(f"{BASE}/apply").text)
    for gone in (
        "/cas/login",
        "/cas/p3/serviceValidate",
        "/api/v1/admin/users",
        "/oauth/authorize",
        "/oauth/token",
        "/oauth/introspect",
        "/oauth/revoke",
        "/sso/token",
        "/sso/identity",
        "/sso/introspect",
    ):
        check(f"多余端点 {gone} 已移除", anon.call(BASE + gone).status == 404)
    paths = json.loads(anon.call(f"{BASE}/openapi.json").text)["paths"]
    sso_paths = [path for path in paths if path.startswith("/sso")]
    check("对外协议端点仅 2 个", len(sso_paths) == 2, str(sso_paths))
    check("端点总数为 18", len(paths) == 18, f"count={len(paths)}")
    check(
        "无 CAS / 管理 REST / 旧协议端点",
        not any("cas" in path or path.startswith(("/api/", "/oauth")) for path in paths),
    )

    # ── 2. 首次设置向导（并发唯一） ──────────────────────────────────────
    c1, c2 = Client(), Client()
    lt1, lt2 = form_lt(c1, "/admin/setup"), form_lt(c2, "/admin/setup")
    results: list[tuple[Client, Result]] = []

    def worker(client: Client, lt: str) -> None:
        results.append(
            (
                client,
                client.call(
                    f"{BASE}/admin/setup",
                    data={"lt": lt, "username": ADMIN_NAME, "password": ADMIN_PASSWORD, "display_name": "超级管理员"},
                ),
            ),
        )

    threads = [Thread(target=worker, args=(c1, lt1)), Thread(target=worker, args=(c2, lt2))]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    successes = [(client, result) for client, result in results if result.status == 303]
    check("并发设置向导恰好成功一次", len(successes) == 1, f"statuses={[r.status for _, r in results]}")
    admin, setup_result = successes[0]
    check("初始管理员会话 Cookie 限定 /admin", any("Path=/admin" in value for value in setup_result.cookies()))
    failures = [result for _, result in results if result.status != 303]
    check("重复设置被拒绝", bool(failures) and "已完成初始化" in failures[0].text)
    check("设置向导已永久关闭", "已完成初始化" in anon.call(f"{BASE}/admin/setup").text)
    admin_page = admin.call(f"{BASE}/admin")
    check("管理员可进入控制台", admin_page.status == 200 and "应用接入申请" in admin_page.text)
    check("管理员会话不能当作用户登录", "用户登录" in admin.call(f"{BASE}/").text)

    # ── 3. 用户注册与双账号隔离 ──────────────────────────────────────────
    user = Client()
    reg = user.call(
        f"{BASE}/register",
        data={
            "lt": form_lt(user, "/register"),
            "username": USER_NAME,
            "password": USER_PASSWORD,
            "email": "alice@example.com",
            "display_name": "爱丽丝",
        },
    )
    check("用户注册成功并自动登录", reg.status == 303 and any("AUTH_USER_SID" in value for value in reg.cookies()))
    home = user.call(f"{BASE}/")
    check("登录后首页展示授权面板", home.status == 200 and "我已授权的应用" in home.text)
    check("注册默认零授权", "暂无数据" in home.text)
    duplicate = Client().call(
        f"{BASE}/register",
        data={"lt": form_lt(Client(), "/register"), "username": USER_NAME, "password": USER_PASSWORD},
    )
    check("重复用户名被拒绝", "用户名已被注册" in duplicate.text)
    weak = Client()
    weak_page = weak.call(
        f"{BASE}/register",
        data={"lt": form_lt(weak, "/register"), "username": "weakuser", "password": "123"},
    )
    check("弱密码被拒绝", "密码至少" in weak_page.text)
    long_name = Client()
    long_page = long_name.call(
        f"{BASE}/register",
        data={"lt": form_lt(long_name, "/register"), "username": "u" * 80, "password": USER_PASSWORD},
    )
    check("应用层拦截超长用户名", "用户名需为" in long_page.text)
    long_display = Client()
    long_display_page = long_display.call(
        f"{BASE}/register",
        data={
            "lt": form_lt(long_display, "/register"),
            "username": "displaytest",
            "password": USER_PASSWORD,
            "display_name": "名" * 300,
        },
    )
    check("应用层拦截超长显示名", "不能超过" in long_display_page.text)
    wrong_user_login = Client()
    wrong_user_login.call(f"{BASE}/login")
    cross = wrong_user_login.call(
        f"{BASE}/login",
        data={
            "lt": form_lt(wrong_user_login, "/login"),
            "username": ADMIN_NAME,
            "password": ADMIN_PASSWORD,
            "continue": "/",
        },
    )
    check("管理员凭据不能登录用户端", "用户名或密码错误" in cross.text)
    wrong_admin_login = Client()
    cross_admin = wrong_admin_login.call(
        f"{BASE}/admin/login",
        data={
            "lt": form_lt(wrong_admin_login, "/admin/login"),
            "username": USER_NAME,
            "password": USER_PASSWORD,
            "continue": "/admin",
        },
    )
    check("用户凭据不能登录管理端", "用户名或密码错误" in cross_admin.text)
    same_name = Client()
    same_reg = same_name.call(
        f"{BASE}/register",
        data={"lt": form_lt(same_name, "/register"), "username": ADMIN_NAME, "password": USER_PASSWORD},
    )
    check("用户与管理员用户名空间独立", same_reg.status == 303)
    check("用户会话不能访问管理后台", user.call(f"{BASE}/admin").header("Location") == "/admin/login")

    # ── 4. 匿名应用接入申请 ──────────────────────────────────────────────
    lt = form_lt(anon, "/apply")
    submitted = anon.call(f"{BASE}/apply", data=apply_payload(lt))
    public_id = re.search(r"REQ-[A-Za-z0-9_-]+", submitted.text)
    check("匿名提交接入申请返回编号", submitted.status == 200 and public_id is not None)
    request_id = public_id.group(0) if public_id else ""
    status_url = f"{BASE}/apply/status?{urllib.parse.urlencode({'public_id': request_id, 'email': CONTACT_EMAIL})}"
    pending = anon.call(status_url)
    check("凭编号+邮箱查询到待审核", pending.status == 200 and "待审核" in pending.text)
    bad_mail = anon.call(
        f"{BASE}/apply/status?{urllib.parse.urlencode({'public_id': request_id, 'email': 'wrong@example.com'})}",
    )
    check("邮箱不匹配不泄露申请信息", "不匹配" in bad_mail.text)
    missing = anon.call(f"{BASE}/apply", data={"lt": form_lt(anon, "/apply"), "name": "缺字段"})
    check("必填字段校验", "请填写应用名称" in missing.text)
    bad_uri = anon.call(
        f"{BASE}/apply",
        data={**apply_payload(form_lt(anon, "/apply")), "redirect_uris": "javascript:alert(1)"},
    )
    check("非法回调地址被拒绝", "回调地址不合法" in bad_uri.text)
    long_apply = anon.call(
        f"{BASE}/apply",
        data={**apply_payload(form_lt(anon, "/apply")), "name": "应" * 300},
    )
    check("应用层拦截超长应用名", "不能超过" in long_apply.text)
    too_many = anon.call(
        f"{BASE}/apply",
        data={**apply_payload(form_lt(anon, "/apply")), "redirect_uris": "\n".join([REDIRECT] * 11)},
    )
    check("应用层拦截过多回调地址", "最多" in too_many.text)
    replay_lt = form_lt(anon, "/apply")
    anon.call(f"{BASE}/apply", data={"lt": replay_lt, "name": "占位"})
    check("表单令牌不可重放", anon.call(f"{BASE}/apply", data=apply_payload(replay_lt)).status == 400)

    # ── 5. 管理员审核接入申请 ────────────────────────────────────────────
    page = admin.call(f"{BASE}/admin")
    admin_csrf = hidden(page.text, "csrf")
    check("控制台展示待审接入申请", request_id in page.text and "待审接入申请" in page.text)
    approve_id = form_id(page.text, "approve_client")
    approved = admin.call(
        f"{BASE}/admin/review",
        data={"csrf": admin_csrf, "id": approve_id, "action": "approve_client", "note": "通过"},
    )
    client_match = re.search(r"ac_[A-Za-z0-9_-]+", notice(approved))
    check("批准接入申请并生成 Client ID", approved.status == 303 and client_match is not None, notice(approved))
    client_id = client_match.group(0) if client_match else ""
    accepted = anon.call(status_url)
    check("申请状态更新为已通过", "已通过" in accepted.text and client_id in accepted.text)
    repeat = admin.call(
        f"{BASE}/admin/review",
        data={"csrf": admin_csrf, "id": approve_id, "action": "approve_client", "note": ""},
    )
    check("重复审核被拦截", "请勿重复操作" in notice(repeat))
    second = anon.call(f"{BASE}/apply", data=apply_payload(form_lt(anon, "/apply"), "待拒绝应用"))
    second_match = re.search(r"REQ-[A-Za-z0-9_-]+", second.text)
    second_id = second_match.group(0) if second_match else ""
    check("第二份接入申请可独立提交", bool(second_id))
    page = admin.call(f"{BASE}/admin")
    reject_id = form_id(page.text, "reject_client")
    rejected = admin.call(
        f"{BASE}/admin/review",
        data={"csrf": admin_csrf, "id": reject_id, "action": "reject_client", "note": "资料不全"},
    )
    check("拒绝接入申请", rejected.status == 303 and "已拒绝" in notice(rejected))
    rejected_status = anon.call(
        f"{BASE}/apply/status?{urllib.parse.urlencode({'public_id': second_id, 'email': CONTACT_EMAIL})}",
    )
    check("拒绝结果可查询且含备注", "已拒绝" in rejected_status.text and "资料不全" in rejected_status.text)
    home = user.call(f"{BASE}/")
    client_pk_match = re.search(rf'name="client_pk" value="({_UUID_TEXT})"', home.text)
    check("已接入应用出现在用户可申请列表", client_pk_match is not None and client_id in home.text)

    # ── 6. 未授权时阻断 + 用户申请授权 ───────────────────────────────────
    auth_url, _ = make_authorize(client_id)
    denied = user.call(auth_url)
    check("未授权用户无法取得登录票据", denied.status == 403 and "尚未获得该应用授权" in denied.text)
    user_csrf = hidden(home.text, "csrf")
    client_pk = client_pk_match.group(1) if client_pk_match else "0"
    asked = user.call(
        f"{BASE}/grants/request",
        data={"csrf": user_csrf, "client_pk": client_pk, "reason": "需要访问演示应用"},
    )
    check("用户提交应用授权申请", asked.status == 303 and "等待管理员审核" in notice(asked))
    home = user.call(f"{BASE}/")
    check("首页展示待审核状态", "待审核" in home.text)
    duplicate_grant = user.call(
        f"{BASE}/grants/request",
        data={"csrf": user_csrf, "client_pk": client_pk, "reason": ""},
    )
    check("重复授权申请被拦截", "无需重复申请" in notice(duplicate_grant), notice(duplicate_grant))
    bad_csrf = user.call(
        f"{BASE}/grants/request",
        data={"csrf": "invalid", "client_pk": client_pk, "reason": ""},
    )
    check("CSRF 校验生效", bad_csrf.status == 403)

    # ── 7. 管理员审核授权 ────────────────────────────────────────────────
    page = admin.call(f"{BASE}/admin")
    admin_csrf = hidden(page.text, "csrf")
    grant_id = form_id(page.text, "approve_grant")
    granted = admin.call(
        f"{BASE}/admin/review",
        data={"csrf": admin_csrf, "id": grant_id, "action": "approve_grant", "note": "同意"},
    )
    check("管理员批准授权申请", granted.status == 303 and "授权申请已处理" in notice(granted))
    home = user.call(f"{BASE}/")
    check("用户首页出现已授权应用与入口", "已授权应用" in home.text and HOME_URL in home.text)

    # ── 8. 路径 A：应用跳转 → 本系统登录 → 跳回应用 ──────────────────────
    for label, overrides, expected in (
        ("缺挑战码", {"challenge": ""}, "invalid_parameters"),
        ("挑战码格式错误", {"challenge": "not-a-digest"}, "invalid_parameters"),
        ("回调地址不匹配", {"redirect_uri": "http://evil.example.com/cb"}, "redirect_uri_mismatch"),
        ("未知应用", {"client_id": "ac_unknown"}, "client_unavailable"),
        ("缺少 client_id", {"client_id": ""}, "missing_parameters"),
    ):
        bad_url, _ = make_authorize(**{"client_id": client_id, **overrides})
        bad = anon.call(bad_url)
        check(f"authorize 拒绝：{label}", bad.status == 400 and bad.json().get("error") == expected, bad.text[:120])

    fresh = Client()
    auth_url, _ = make_authorize(client_id)
    step1 = fresh.call(auth_url)
    check("未登录时授权端点跳转登录页", step1.status == 302 and "/login?continue=" in step1.header("Location"))
    login_page = fresh.call(BASE + step1.header("Location"))
    check(
        "登录页携带授权续跳参数", login_page.status == 200 and "/sso/authorize" in hidden(login_page.text, "continue")
    )
    continue_url = hidden(login_page.text, "continue")
    step2 = fresh.call(
        f"{BASE}/login",
        data={
            "lt": hidden(login_page.text, "lt"),
            "username": USER_NAME,
            "password": USER_PASSWORD,
            "continue": continue_url,
        },
    )
    check("登录后回到授权端点", step2.status == 303 and "/sso/authorize" in step2.header("Location"))
    step3 = fresh.call(BASE + step2.header("Location"))
    location = step3.header("Location")
    ticket_a = urllib.parse.parse_qs(urllib.parse.urlsplit(location).query).get("ticket", [""])[0]
    check(
        "跳回应用回调并附带登录票据",
        step3.status == 302 and location.startswith(REDIRECT) and bool(ticket_a),
        location,
    )
    check("state 原样回传", "state-alpha" in location)

    missing_verify = Client().call(f"{BASE}/sso/verify", data={"ticket": ticket_a})
    check("验票缺少参数被拒绝", missing_verify.status == 400 and missing_verify.json()["error"] == "missing_parameters")
    bad_proof_ticket, _ = issue_ticket(user, client_id)
    wrong_proof = verify(bad_proof_ticket, client_id, "x" * 50)
    check("挑战码证明错误被拒绝", wrong_proof.status == 400 and wrong_proof.json()["error"] == "proof_mismatch")
    replay_ticket, replay_proof = issue_ticket(user, client_id)
    verified = verify(replay_ticket, client_id, replay_proof)
    identity = verified.json().get("user", {})
    check(
        "验票成功并返回当前登录用户身份",
        verified.status == 200 and identity.get("username") == USER_NAME,
        verified.text[:160],
    )
    check(
        "身份包含显示名与邮箱",
        identity.get("display_name") == "爱丽丝" and identity.get("email") == "alice@example.com",
    )
    try:
        identity_uuid = uuid.UUID(str(identity.get("id", "")))
    except ValueError:
        identity_uuid = None
    check(
        "身份 id 为 UUIDv4 字符串",
        identity_uuid is not None and identity_uuid.version == 4,
        str(identity.get("id")),
    )
    replay = verify(replay_ticket, client_id, replay_proof)
    check("登录票据一次性", replay.status == 400 and replay.json()["error"] == "ticket_invalid")
    invalid = verify("not-a-ticket", client_id, replay_proof)
    check("无效票据被拒绝", invalid.status == 400 and invalid.json()["error"] == "ticket_invalid")
    redirect_ticket, redirect_proof = issue_ticket(user, client_id)
    wrong_redirect = verify(redirect_ticket, client_id, redirect_proof, redirect_uri="http://evil.example.com/cb")
    check(
        "验票校验 redirect_uri",
        wrong_redirect.status == 400 and wrong_redirect.json()["error"] == "redirect_uri_mismatch",
    )
    unknown_ticket, unknown_proof = issue_ticket(user, client_id)
    unknown_client = verify(unknown_ticket, "ac_unknown", unknown_proof)
    check(
        "验票校验应用接入状态",
        unknown_client.status == 400 and unknown_client.json()["error"] == "client_unavailable",
    )

    # ── 9. 路径 B：已登录用户从应用跳转后直接登录 ────────────────────────
    direct = user.call(make_authorize(client_id)[0])
    direct_location = direct.header("Location")
    direct_ticket = urllib.parse.parse_qs(urllib.parse.urlsplit(direct_location).query).get("ticket", [""])[0]
    check(
        "已登录用户免密直通（不经过登录页）",
        direct.status == 302 and direct_location.startswith(REDIRECT) and bool(direct_ticket),
        direct_location,
    )
    check("直通路径签发新票据", bool(direct_ticket) and direct_ticket != replay_ticket)
    sso_ticket, sso_proof = issue_ticket(user, client_id)
    sso_result = verify(sso_ticket, client_id, sso_proof)
    check("直通路径可验票取身份", sso_result.status == 200 and sso_result.json()["user"]["username"] == USER_NAME)

    # ── 10. 授权撤销与停用即时生效 ───────────────────────────────────────
    pre_ticket, pre_proof = issue_ticket(user, client_id)
    page = admin.call(f"{BASE}/admin")
    admin_csrf = hidden(page.text, "csrf")
    revoke_id = form_id(page.text, "revoke_grant")
    revoked = admin.call(
        f"{BASE}/admin/review",
        data={"csrf": admin_csrf, "id": revoke_id, "action": "revoke_grant", "note": "收回权限"},
    )
    check("管理员撤销授权", revoked.status == 303 and "授权申请已处理" in notice(revoked))
    after_revoke = user.call(make_authorize(client_id)[0])
    check("撤销后无法再签发登录票据", after_revoke.status == 403)
    stale = verify(pre_ticket, client_id, pre_proof)
    check("撤销后未核验票据立即失效", stale.status == 400 and stale.json()["error"] == "grant_revoked")
    page = admin.call(f"{BASE}/admin")
    admin_csrf = hidden(page.text, "csrf")
    toggle_id = ""
    for form in re.findall(r'<form[^>]*action="/admin/toggle"[^>]*>(.*?)</form>', page.text, re.DOTALL):
        if 'name="action" value="toggle_client"' in form:
            match = re.search(rf'name="id" value="({_UUID_TEXT})"', form)
            if match:
                toggle_id = match.group(1)
                break
    disabled = admin.call(
        f"{BASE}/admin/toggle",
        data={"csrf": admin_csrf, "id": toggle_id, "action": "toggle_client"},
    )
    check("管理员停用应用", disabled.status == 303 and "状态已更新" in notice(disabled))
    disabled_auth = user.call(make_authorize(client_id)[0])
    check("停用应用拒绝登录", disabled_auth.status == 400 and disabled_auth.json()["error"] == "client_unavailable")
    admin.call(f"{BASE}/admin/toggle", data={"csrf": admin_csrf, "id": toggle_id, "action": "toggle_client"})
    check("恢复启用后应用重新可用", user.call(make_authorize(client_id)[0]).status in {302, 403})

    # ── 11. 管理员管理与独立退出 ─────────────────────────────────────────
    page = admin.call(f"{BASE}/admin")
    admin_csrf = hidden(page.text, "csrf")
    created = admin.call(
        f"{BASE}/admin/admins",
        data={"csrf": admin_csrf, "username": "admin2", "password": "Second@2026", "display_name": "二号管理员"},
    )
    check("管理员可新增其他管理员", created.status == 303 and "已创建" in notice(created))
    second_admin = Client()
    second_login = second_admin.call(
        f"{BASE}/admin/login",
        data={
            "lt": form_lt(second_admin, "/admin/login"),
            "username": "admin2",
            "password": "Second@2026",
            "continue": "/admin",
        },
    )
    check("新管理员可独立登录", second_login.status == 303 and second_admin.call(f"{BASE}/admin").status == 200)
    admin_out = admin.call(f"{BASE}/admin/logout")
    check("管理员退出", admin_out.status == 303 and admin.call(f"{BASE}/admin").header("Location") == "/admin/login")

    # ── 12. 匿名申请限流 ─────────────────────────────────────────────────
    rate_limited = False
    for _ in range(45):
        limited = anon.call(f"{BASE}/apply", data={"lt": form_lt(anon, "/apply"), "name": "限流探测"})
        if limited.status == 429:
            rate_limited = True
            break
    check("匿名申请 IP 限流生效", rate_limited)

    # ── 13. 本应用长期会话与滑动续期（外部应用长期自动认证的依据） ────────
    user_key = _session_key(user)
    ttl_before = _redis_session(user_key)
    check("用户长期会话 TTL 为 30 天", 2_591_000 <= ttl_before <= 2_592_000, f"ttl={ttl_before}")
    _redis_session(user_key, action="expire", value=60)
    check("人为缩短 TTL 以验证续期", _redis_session(user_key) <= 60)
    refreshed = user.call(f"{BASE}/")
    ttl_after = _redis_session(user_key)
    check("有效访问触发会话滑动续期", ttl_after >= 2_591_000, f"ttl={ttl_after}")
    refreshed_cookie = refreshed.header("Set-Cookie")
    check(
        "续期响应同步重设持久 Cookie",
        "AUTH_USER_SID" in refreshed_cookie and "Max-Age=2592000" in refreshed_cookie,
        refreshed_cookie,
    )
    admin_cookie = second_login.header("Set-Cookie")
    check(
        "管理员会话独立且仅 8 小时",
        "AUTH_ADMIN_SID" in admin_cookie and "Max-Age=28800" in admin_cookie,
        admin_cookie,
    )
    check(
        "外部认证层不提供会话 / 登出类端点",
        not any(path.startswith("/sso") and any(w in path for w in ("session", "logout", "token")) for path in paths),
        str([path for path in paths if path.startswith("/sso")]),
    )

    # ── 14. 用户退出与会话彻底清理 ───────────────────────────────────────
    out = user.call(f"{BASE}/logout")
    check("用户退出登录", out.status == 303 and "用户登录" in user.call(f"{BASE}/").text)
    check("退出登录彻底销毁长期会话", _redis_session(user_key, action="exists") == 0)
    logout_cookie = out.header("Set-Cookie")
    check(
        "退出响应清除 Cookie 且未写回长期 Cookie",
        "AUTH_USER_SID=" in logout_cookie and "Max-Age=2592000" not in logout_cookie,
        logout_cookie,
    )
    check("退出后应用跳转要求重新登录", user.call(make_authorize(client_id)[0]).header("Location").startswith("/login"))

    asyncio.run(_check_column_values(str(identity.get("id", ""))))
    print(f"\n=== {CHECKS - len(FAILED)}/{CHECKS} 通过 ===")
    if FAILED:
        for name, detail in FAILED:
            print(f"  FAIL {name}: {detail}")
        sys.exit(1)


if __name__ == "__main__":
    main()
