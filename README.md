# AuthCenter — 现代化统一认证中心

基于 **FastAPI + PostgreSQL + Redis** 的统一认证系统。对外采用现代化 HTTP 服务标准（**OAuth 2.0 授权码流程 + 强制 PKCE + Bearer 令牌**），业务上参考 CAS 的「应用接入审核 → 用户申请授权 → 管理员审核 → 单点登录」闭环，但不实现 CAS 协议本身。

设计上以业务需求为唯一准绳：**只保留必要的页面与接口**（共 19 个路径），不提供 REST 管理 API、旧版 CAS 端点、代理票据、SLO、Discovery、JWKS、刷新令牌等用不到的能力。零新增运行时依赖。

---

## 1. 三类角色与三条业务闭环

| 角色 | 入口 | 能做什么 |
| --- | --- | --- |
| 应用方（匿名） | `/apply` | 填写应用名称、首页地址、回调地址、联系人、用途等，提交接入申请；凭申请编号 + 联系邮箱在 `/apply/status` 查进度 |
| 用户 | `/register`、`/login`、`/` | 注册/登录；查看已授权应用；对已接入但未授权的应用提交授权申请；查看申请流水 |
| 管理员 | `/admin` | 首次设置向导创建初始账号；审核应用接入申请（通过后自动生成 `client_id`）；审核用户授权申请；启停应用/用户；新增管理员 |

闭环：

1. **应用接入**：匿名提交 → 管理员审核通过 → 生成 OAuth 客户端（Client ID + 精确回调白名单）→ 应用出现在用户首页的可申请列表。
2. **用户授权**：用户登录 → 选择应用提交授权申请 → 管理员通过 → 该用户才被允许从该应用登录。注册用户默认零授权。
3. **统一登录（SSO）**：
   - **已登录**：应用跳转 `/oauth/authorize` → 系统识别会话，直接签发授权码跳回应用，无需输入密码；
   - **未登录**：应用跳转 `/oauth/authorize` → 系统引导到 `/login?continue=...` → 登录后自动回到授权端点 → 签发授权码跳回应用。

---

## 2. 用户与管理员完全独立

| 维度 | 用户 | 管理员 |
| --- | --- | --- |
| 数据表 | `auth_users` | `auth_admins` |
| 用户名空间 | 独立（允许与管理员同名） | 独立 |
| 产生方式 | 公开注册 `/register`，永远不能成为管理员 | **首次设置向导** `/admin/setup` 创建首个账号，之后向导永久关闭；后续由管理员在后台新增 |
| 登录入口 | `/login` | `/admin/login` |
| 会话 Cookie | `AUTH_USER_SID`，`Path=/` | `AUTH_ADMIN_SID`，`Path=/admin` |
| Redis 会话前缀 | `auth:sso:user:*` | `auth:sso:admin:*` |
| 可访问范围 | `/`、`/register`、`/login`、`/grants/request`、`/oauth/*` | `/admin/*` |

管理员 Cookie 因路径限制根本不会发送到用户端与协议端点；两类凭据互不通用，任一侧的会话都无法访问另一侧页面。首次设置用 PostgreSQL 事务级 `pg_advisory_xact_lock` 保证并发下只产生一个初始管理员。

---

## 3. 对外协议（仅 3 个端点）

采用 **OAuth 2.0 Authorization Code + PKCE（S256 强制）** 精简剖面：`/oauth/token` 返回不透明 Bearer 令牌，应用后端用 `/oauth/userinfo` 取得当前登录用户身份。不签发 ID Token，因此不需要 JWKS；没有版本协商、没有旧端点兼容负担。

| 方法 | 路径 | 关键参数 | 成功响应 |
| --- | --- | --- | --- |
| GET | `/oauth/authorize` | `client_id` `redirect_uri` `response_type=code` `state` `scope` `code_challenge` `code_challenge_method=S256` | 302 `redirect_uri?code=...&state=...`；未登录 302 `/login?continue=...`；未授权 403 提示页 |
| POST | `/oauth/token` | `grant_type=authorization_code` `code` `client_id` `redirect_uri` `code_verifier` | 200 JSON：`access_token` `token_type=Bearer` `expires_in` `scope` |
| GET | `/oauth/userinfo` | `Authorization: Bearer <token>` | 200 JSON：`sub` `username` `name` `email`（按 scope 释放） |

错误一律返回标准 OAuth JSON（如 `{"error":"invalid_grant","error_description":"..."}`），并带 `Cache-Control: no-store`；客户端与回调地址验证通过前**绝不重定向**，避免开放重定向。

### 应用接入示例（纯标准库）

```python
import base64, hashlib, json, secrets, urllib.parse, urllib.request

BASE = "http://127.0.0.1:8000"
CLIENT_ID = "ac_xxx"                       # 管理员批准接入申请后生成
REDIRECT = "https://app.example.com/callback"

# 1) 应用后端生成 PKCE 并保存 verifier 到自己的会话
verifier = secrets.token_urlsafe(50)
challenge = base64.urlsafe_b64encode(
    hashlib.sha256(verifier.encode("ascii")).digest()
).decode().rstrip("=")

# 2) 浏览器跳转到认证中心
params = {
    "client_id": CLIENT_ID,
    "redirect_uri": REDIRECT,
    "response_type": "code",
    "state": secrets.token_urlsafe(16),
    "scope": "openid profile email",
    "code_challenge": challenge,
    "code_challenge_method": "S256",
}
authorize_url = f"{BASE}/oauth/authorize?{urllib.parse.urlencode(params)}"

# 3) 回调里拿到 code 后，后端兑换令牌
token_body = urllib.parse.urlencode({
    "grant_type": "authorization_code",
    "code": code,
    "client_id": CLIENT_ID,
    "redirect_uri": REDIRECT,
    "code_verifier": verifier,
}).encode()
req = urllib.request.Request(f"{BASE}/oauth/token", data=token_body,
                             headers={"Content-Type": "application/x-www-form-urlencoded"})
access_token = json.load(urllib.request.urlopen(req))["access_token"]

# 4) 取得登录用户身份，建立应用本地会话
info = urllib.request.urlopen(urllib.request.Request(
    f"{BASE}/oauth/userinfo", headers={"Authorization": f"Bearer {access_token}"}))
user = json.load(info)   # {"sub": "1", "username": "alice", "name": "...", "email": "..."}
```

> 使用 `http` 回调仅限开发环境；`ENV=production` 会强制 Cookie `Secure=true`、禁止 DEBUG 日志，并拒绝非 https 回调地址。

---

## 4. 页面与端点清单

| 路径 | 方法 | 用途 |
| --- | --- | --- |
| `/` | GET | 首页：未登录为欢迎页；登录后为「我的应用 / 申请授权 / 申请流水」 |
| `/register` | GET, POST | 用户注册（只产生普通用户） |
| `/login` | GET, POST | 用户登录，支持 `continue` 续跳 |
| `/logout` | GET | 用户退出 |
| `/grants/request` | POST | 用户提交应用授权申请 |
| `/apply` | GET, POST | 匿名应用接入申请 |
| `/apply/status` | GET | 凭编号 + 邮箱查询审核进度 |
| `/admin` | GET | 控制台（未初始化/未登录自动跳转） |
| `/admin/setup` | GET, POST | 一次性初始管理员设置向导 |
| `/admin/login` | GET, POST | 管理员登录 |
| `/admin/logout` | GET | 管理员退出 |
| `/admin/review` | POST | 审核接入申请 / 授权申请（含撤销） |
| `/admin/toggle` | POST | 启用/停用应用或用户 |
| `/admin/admins` | POST | 新增管理员 |
| `/oauth/authorize` `/oauth/token` `/oauth/userinfo` | GET/POST/GET | 见第 3 节 |
| `/health/live` `/health/ready` | GET | 存活 / 就绪检查 |

所有管理动作走页面表单（隐藏 CSRF 字段 + 303 回控制台），**不暴露任何管理 REST API**。

---

## 5. 数据模型与约束分层（单版 `0001` 迁移，6 张表）

| 表 | 内容 |
| --- | --- |
| `auth_users` | 普通用户（scrypt 密码哈希、邮箱、显示名、启停状态） |
| `auth_admins` | 管理员（独立表，`is_initial` 标记向导创建的账号） |
| `auth_clients` | 已接入应用：`client_id`、首页、`redirect_uris`（JSONB 精确白名单）、启停状态、来源申请编号 |
| `auth_client_requests` | 应用接入申请：`public_id`（`REQ-…`）、联系信息、状态 `pending/approved/rejected`、审核备注、批准后的 `client_id` |
| `auth_user_grants` | 用户↔应用授权，唯一约束 `(user_id, client_pk)`；状态 `pending/approved/rejected/revoked`，**只有 approved 可换取授权码** |
| `auth_audit_events` | 注册、登录、申请、审核、签码、发令牌等关键流水（只追加） |

### 约束分层

| 层 | 职责 | 落地方式 |
| --- | --- | --- |
| **数据库（DDL）** | 主键、非空、默认值、唯一约束 | `0001` 迁移显式声明并命名：6 个 `pk_*`、5 个 `uq_*`，`is_active` / `is_initial` / `enabled` / `redirect_uris` / 两张表的 `status` / `created_at` / `updated_at` 均有 `DEFAULT` |
| **应用层** | 外键（引用完整性） | **不建外键**。`Store.request_grant()` 写入前校验用户与应用存在；读取侧用显式 `JOIN` 天然过滤孤儿记录 |
| **应用层** | 触发器 | **不建触发器**。`updated_at` 由 SQLAlchemy `onupdate` 维护 |
| **应用层** | 字段校验、状态枚举 | **不建 CHECK**。`services/validation.py` 统一负责格式、长度（与列宽对齐）、URL 合法性、状态枚举与审计主体类型；超长输入在写入前被拒绝 |

数据库只做「结构正确」的最后防线，不做业务判断；所有规则可从代码直接追溯。冒烟测试会查询 `pg_constraint` / `information_schema` 验证：主键 6、唯一 5、默认值齐全、**外键 0、CHECK 0、触发器 0**。

会话、授权码、访问令牌、表单令牌、限流计数均存 Redis 并带 TTL，不落库。开发阶段不承载生产数据，结构演进统一收敛在唯一 `0001` 初始迁移。

---

## 6. 安全设计

- **回调地址精确匹配**：注册时逐个校验为不含 fragment / 凭据的 http(s) 绝对地址，授权时字符串精确比对，不使用正则或前缀匹配。
- **强制 PKCE**：`code_challenge_method` 必须为 `S256`；授权码一次性（Redis `GETDEL`，90 秒），绑定应用、回调、challenge；`state` 原样回传。
- **授权硬校验**：签发授权码、兑换令牌、查询 userinfo **三处**都要求 `approved` 授权；撤销/停用即时生效，已发放令牌也立即失效。
- **表单防护**：一次性 `lt`（匿名与登录/注册/向导）、会话级 CSRF（门户与管理动作）、登录失败 5 次锁定 5 分钟、匿名申请按 IP 限流。
- **账号防护**：scrypt 内存硬哈希 + 常量时间比较；HttpOnly / SameSite=Lax Cookie，生产强制 Secure；用户枚举统一错误文案。
- **渲染与存储**：所有外部文本 HTML 转义；全部 SQL 走 SQLAlchemy 参数化 / ORM；初始管理员用事务级 advisory lock 防并发。
- **输入校验前置**：所有表单字段在进入数据库前于 `validation.py` 校验格式、长度（与列宽对齐）与枚举；`Store` 在写入授权记录前校验两端引用存在，不依赖数据库报错兜底。

---

## 7. 本地运行

```bash
# 1. 准备本机 PostgreSQL / Redis（连接串写入 .env，参考 .env.example）
cp .env.example .env

# 2. 安装依赖并建表（开发期清空重建时用 drop schema + upgrade head）
uv sync
uv run --env-file .env alembic upgrade head

# 3. 启动
uv run --env-file .env uvicorn app.asgi:app --host 127.0.0.1 --port 8000

# 4. 首次访问
#    http://127.0.0.1:8000/admin  → 设置初始管理员
#    http://127.0.0.1:8000/apply  → 提交应用接入申请
#    http://127.0.0.1:8000/register → 注册用户
```

容器部署：`docker compose up --build` 会自动执行 `alembic upgrade head` 并启动服务。

### 验证

```bash
uv run ruff check app migrations scripts
uv run ruff format --check app migrations scripts
uv run --env-file .env alembic check
uv run --env-file .env python scripts/smoke_test.py     # 91 项，脚本自清库，可重复运行
```

冒烟测试覆盖：数据库约束分层落库、设置向导并发唯一、双账号隔离、应用层字段长度/格式校验、接入申请与审核、授权申请与审核、两条 SSO 路径、PKCE 与授权码一次性、令牌与身份查询、撤销/停用即时生效、匿名限流、端点精简。

---

## 8. 范围说明（刻意不做）

- **不做 CAS 协议**：1.0/2.0/3.0 端点、ST/PT/PGT、XML 校验视图、SLO、代理链全部移除。
- **不做完整 OIDC 身份层**：无 ID Token / JWKS / Discovery / Session Management；业务只需要「应用知道当前登录者是谁」，`userinfo` 已足够。
- **不做多余令牌能力**：无 refresh token、introspection、revocation、client credentials、device flow；应用自行管理本地会话，登出不跨应用广播。
- **不做管理 REST API**：管理操作全部在后台页面完成。
- **不做外部身份源**：无 LDAP / OAuth 第三方登录 / MFA / SAML。

如果需要其中某项（例如给 SPA 或移动端补 OIDC ID Token + JWKS），可在现有三个协议端点之外增量添加，不必改动账号与授权模型。
