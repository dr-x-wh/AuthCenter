# AuthCenter — 现代化统一认证中心

基于 **FastAPI + PostgreSQL + Redis** 的统一认证系统。系统分两层，**不要混为一谈**：

| 层 | 是什么 | 负责什么 |
| --- | --- | --- |
| **本应用（管理系统）** | 用户与管理员两类账号的管理系统：注册 / 登录 / 退出登录、应用接入审核、用户授权审核 | 维护两类账号**完全独立**的自有会话、审核接入与授权、记录审计流水 |
| **外部统一认证（附加能力）** | 在本应用之上额外提供的对外登录规范（应用跳转签票 → 应用后端验票取身份） | **只负责为外部（第三方）应用确认当前用户身份**；业务上参考 CAS 的审核闭环，但不实现任何第三方协议兼容层 |

设计以业务需求为唯一准绳：**只保留必要的页面与接口**（共 18 个路径），不提供管理 REST API、身份层签名令牌、发现端点、刷新凭证、票据自省、跨应用登出等用不到的能力。零新增运行时依赖。

**职责边界**：外部统一认证只做「身份认证」——验票返回用户身份后立即结束，外部应用拿到身份后**自行建立与管理本地会话**，本系统不签发长期凭证、不维护外部应用会话、不同步登出状态。本应用自身的 `AUTH_USER_SID` 会话（**30 天 + 滑动续期**）是**长期自动认证**的基础：用户一次登录，外部应用再跳转过来即可免密签票；`/logout` 会彻底销毁该会话，此后外部应用跳转将要求重新登录（已建立的外部应用本地会话不受影响）。管理员会话独立且更短，**不参与外部认证**。

---

## 1. 业务全景

### 1.1 三类角色

| 角色 | 入口 | 能做什么 |
| --- | --- | --- |
| 应用方（匿名） | `/apply`、`/apply/status` | 提交接入申请（应用名称、首页、回调地址、联系人、用途）；凭申请编号 + 联系邮箱查进度 |
| 用户 | `/register`、`/login`、`/`、`/grants/request`、`/logout` | 注册/登录；查看已授权应用；对已接入但未授权的应用提交授权申请；查看申请流水 |
| 管理员 | `/admin/*` | 首次设置向导创建初始账号；审核应用接入申请（通过后自动生成 `client_id`）；审核用户授权申请；启停应用/用户；新增管理员 |

### 1.2 三条业务闭环

1. **应用接入**：应用方匿名提交 → 管理员审核通过 → 同一事务内生成接入应用（`client_id` + 精确回调白名单）→ 应用进入用户首页的可申请列表。驳回则写入备注，可凭编号 + 邮箱查到。
2. **用户授权**：用户注册（默认零授权）→ 登录首页选择应用提交申请 → 管理员批准 → 该用户才被允许从该应用登录。撤销后可重新申请。
3. **统一登录（SSO）**：
   - **已登录**：应用跳转 `/sso/authorize` → 系统识别**本应用的用户长期会话**，校验授权后直接签发一次性票据跳回应用，无需输入密码；
   - **未登录**：应用跳转 `/sso/authorize` → 302 到 `/login?continue=...` → 登录后自动回到授权端点 → 签票跳回应用；
   - 应用后端拿票据调 `/sso/verify` 换回当前用户身份，自行建立本地会话。

### 1.3 状态机

| 对象 | 状态流转 |
| --- | --- |
| 应用接入申请 | `pending → approved`（同时创建应用与 `client_id`）/ `rejected`（写审核备注）；只有 `pending` 可审核，重复审核拦截 |
| 用户应用授权 | 无记录 `→ pending → approved / rejected`；`approved → revoked → pending`（重新申请）；`pending` / `approved` 期间重复申请拦截 |
| 账号与应用 | `enabled ↔ disabled`，停用后用户不能登录、应用不能发起登录 |

**授权真相**：`auth_user_grants.status == approved`。签票与验票两处都硬校验；撤销或停用对尚未核验的票据立即生效。

### 1.4 端点分布（18 个路径）

| 分组 | 路径 | 数量 |
| --- | --- | --- |
| 对外协议 | `/sso/authorize`、`/sso/verify` | 2 |
| 用户门户 | `/`、`/register`、`/login`、`/logout`、`/grants/request` | 5 |
| 应用方（匿名） | `/apply`、`/apply/status` | 2 |
| 管理后台 | `/admin`、`/admin/setup`、`/admin/login`、`/admin/logout`、`/admin/review`、`/admin/toggle`、`/admin/admins` | 7 |
| 健康检查 | `/health/live`、`/health/ready` | 2 |

所有管理动作走页面表单（会话级 CSRF + 一次性 `lt` + 303 + `?notice=`），**不暴露任何管理 REST API**。

### 1.5 审计流水

`auth_audit_events` 只追加，记录 13 类事件：`user.registered`、`user.login`、`login.failed`、`grant.requested`、`client_request.submitted`、`client_request.reviewed`、`grant.reviewed`、`admin.setup`、`admin.login`、`admin.created`、`entity.toggled`、`ticket.issued`、`ticket.verified`。

---

## 2. 用户与管理员完全独立

| 维度 | 用户 | 管理员 |
| --- | --- | --- |
| 数据表 | `auth_users` | `auth_admins` |
| 用户名空间 | 独立（允许与管理员同名） | 独立 |
| 产生方式 | 公开注册 `/register`，永远不能成为管理员 | **首次设置向导** `/admin/setup` 创建首个账号，之后向导永久关闭；后续由管理员在后台新增 |
| 登录入口 | `/login` | `/admin/login` |
| 会话 Cookie | `AUTH_USER_SID`，`Path=/` | `AUTH_ADMIN_SID`，`Path=/admin` |
| 会话有效期 | **30 天**，每次有效访问滑动续期；是外部应用长期自动认证的依据 | 8 小时，滑动续期；不参与外部认证 |
| 退出登录 | `/logout`：删除 Redis 会话 + 清除 Cookie | `/admin/logout`：同上 |
| Redis 会话前缀 | `auth:sso:user:*` | `auth:sso:admin:*` |
| 可访问范围 | 用户门户与 `/sso/*` | `/admin/*` |

管理员 Cookie 因路径限制根本不会发送到用户端与协议端点；两类凭据互不通用。两类会话都是 HttpOnly 持久 Cookie，Redis TTL 与 Cookie `max_age` 始终一致：每次成功解析（含 `/sso/authorize` 签票）都会把两者一起顺延，长期不活跃才失效。首次设置用 PostgreSQL 事务级 `pg_advisory_xact_lock` 保证并发下只产生一个初始管理员。

---

## 3. 对外协议：自定义统一登录规范

协议按本系统业务定义，只有两个动作：**浏览器跳转签票**、**应用后端验票取身份**。业务只需要「应用知道当前登录者是谁」，因此不签发长期凭证、不协商响应类型与授权范围、不提供独立身份查询端点。

**与本应用会话的关系**：这一层只借用本应用的用户会话做免密判断 —— `/sso/authorize` 命中有效的 `AUTH_USER_SID` 且授权为 `approved` 时直接签票，否则先去 `/login`。会话由本应用的登录建立、由 `/logout` 终止，**协议层不创建、不延长、不暴露任何外部应用会话**；票据仍是一次性的，验票返回身份后本次认证即结束。

| 方法 | 路径 | 参数 | 成功响应 |
| --- | --- | --- | --- |
| GET | `/sso/authorize` | `client_id` `redirect_uri` `state` `challenge` | 302 `redirect_uri?ticket=...&state=...`；未登录 302 `/login?continue=...`；未授权 403 提示页 |
| POST | `/sso/verify` | `ticket` `client_id` `redirect_uri` `proof` | 200 JSON：`{"user": {"id", "username", "display_name", "email"}}`，`id` 为 UUID 字符串 |

**挑战码**：应用后端生成 43–128 字符随机串 `proof`，`challenge = BASE64URL(SHA256(ASCII(proof)))`（固定 43 字符）。票据绑定 `challenge`，验票时重新计算并做常量时间比对；即使票据在回跳途中被截获，没有 `proof` 也换不到身份。

**错误响应**：统一 `{"error": "<code>", "message": "<说明>"}` + `Cache-Control: no-store`，错误码由本系统自定义：

| 错误码 | 含义 |
| --- | --- |
| `missing_parameters` | 缺少必要参数 |
| `invalid_parameters` | `challenge` / `state` 格式或长度不合法 |
| `client_unavailable` | 应用未接入或已停用 |
| `redirect_uri_mismatch` | 回调地址与注册值 / 签票时不一致 |
| `ticket_invalid` | 票据无效、过期或已使用 |
| `ticket_client_mismatch` | 票据不属于该应用 |
| `proof_mismatch` | 挑战码校验失败 |
| `account_unavailable` | 用户不存在或已停用 |
| `grant_revoked` | 用户授权已撤销或未批准 |

客户端与回调地址验证通过前**绝不重定向**，避免开放重定向。应用拿到身份后自行建立本地会话；本系统不做跨应用登出广播。用户在认证中心 `/logout` 只终止本应用的会话，**不会**注销外部应用已建立的本地会话。

### 应用接入示例（纯标准库）

```python
import base64, hashlib, json, secrets, urllib.parse, urllib.request

BASE = "http://127.0.0.1:8000"
CLIENT_ID = "ac_xxx"                       # 管理员批准接入申请后生成
REDIRECT = "https://app.example.com/callback"

# 1) 应用后端生成证明串（保存在自己的会话中），算出挑战码
proof = secrets.token_urlsafe(50)
challenge = base64.urlsafe_b64encode(
    hashlib.sha256(proof.encode("ascii")).digest()
).decode().rstrip("=")

# 2) 浏览器跳转到认证中心
params = {
    "client_id": CLIENT_ID,
    "redirect_uri": REDIRECT,
    "state": secrets.token_urlsafe(16),
    "challenge": challenge,
}
authorize_url = f"{BASE}/sso/authorize?{urllib.parse.urlencode(params)}"

# 3) 回调里拿到 ticket 后，应用后端验票并取回用户身份
verify_body = urllib.parse.urlencode({
    "ticket": ticket,
    "client_id": CLIENT_ID,
    "redirect_uri": REDIRECT,
    "proof": proof,
}).encode()
req = urllib.request.Request(f"{BASE}/sso/verify", data=verify_body,
                             headers={"Content-Type": "application/x-www-form-urlencoded"})
identity = json.load(urllib.request.urlopen(req))["user"]
# {"id": "b34054e4-57b8-426e-b26d-6f825c958e79", "username": "alice", ...}
# 到这里应用自行建立本地会话即可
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
| `/sso/authorize` `/sso/verify` | GET/POST | 见第 3 节 |
| `/health/live` `/health/ready` | GET | 存活 / 就绪检查 |

---

## 5. 数据模型与约束分层（单版 `0001` 迁移，6 张表）

| 表 | 内容 |
| --- | --- |
| `auth_users` | 普通用户（scrypt 密码哈希、邮箱、显示名、启停状态） |
| `auth_admins` | 管理员（独立表，`is_initial` 标记向导创建的账号） |
| `auth_clients` | 已接入应用：`client_id`、首页、`redirect_uris`（JSONB 精确白名单）、启停状态、来源申请编号 |
| `auth_client_requests` | 应用接入申请：`public_id`（`REQ-…`）、联系信息、状态 `pending/approved/rejected`、审核备注、批准后的 `client_id` |
| `auth_user_grants` | 用户↔应用授权，唯一约束 `(user_id, client_pk)`；状态 `pending/approved/rejected/revoked`，**只有 approved 可签发登录票据** |
| `auth_audit_events` | 关键业务流水（只追加） |

### 全表统一标准列

6 张表**全部**携带以下 5 列：DDL 由 `0001` 迁移的 `_standard_columns()` 集中定义，ORM 由 `models/base.py` 的 `StandardColumnsMixin` 提供。

| 列 | 类型 | 可空 | 数据库默认值 | 含义 |
| --- | --- | --- | --- | --- |
| `id` | `uuid` | 否（主键） | `gen_random_uuid()` | 数据库生成 UUIDv4，应用层不生成主键 |
| `created_by` | `uuid` | 否 | 无 | 创建主体，每次写入由应用层显式提供 |
| `created_time` | `timestamptz` | 否 | `now()` | 数据库当前时间 |
| `updated_by` | `uuid` | 是 | 无 | 最后更新主体 |
| `updated_time` | `timestamptz` | 是 | 无 | 最后更新时间 |

- **时区**：`timestamptz` 存储时刻、按会话时区呈现；数据库连接固定 `Asia/Shanghai`（`extensions/postgres.py` 的 `server_settings`），`now()` 与查询展示均为上海时间。部署时数据库/角色时区也应设为 `Asia/Shanghai`。
- **主体取值**：已登录动作写当前账号 UUID；自助注册、匿名接入申请、初始管理员向导与系统自动审计流水写系统保留主体 `00000000-0000-0000-0000-000000000000`（`core/actors.py`，不会被 `gen_random_uuid()` 生成）。`created_by` / `updated_by` **不建外键** —— 用户与管理员是两套独立账号空间，主体还可能是外部应用或系统。
- **更新语义**：新建时 `updated_by` / `updated_time` 为 NULL；首次 UPDATE 由应用层写 `updated_by`、由 SQLAlchemy `onupdate` 写 `updated_time`。审计表只追加，两列恒为 NULL。
- **ID 传导**：`auth_user_grants.user_id` / `client_pk` 同步为 `uuid`；Redis 会话与票据中的 ID 以字符串保存、读取时解析回 UUID；`/sso/verify` 返回的 `user.id` 是 UUID 字符串。

### 约束分层

| 层 | 职责 | 落地方式 |
| --- | --- | --- |
| **数据库（DDL）** | 主键、非空、默认值、唯一约束 | `0001` 迁移显式声明并命名：6 个 `pk_*`、5 个 `uq_*`；`id` 的 `gen_random_uuid()`、`created_time` 的 `now()`，以及 `is_active` / `is_initial` / `enabled` / `redirect_uris` / 两张表的 `status` 均有 `DEFAULT`。`created_by` 的 NOT NULL 也落库 |
| **应用层** | 引用完整性 | **不建外键**。`Store.request_grant()` 写入前校验用户与应用存在；读取侧用显式 `JOIN` 天然过滤孤儿记录；`created_by` / `updated_by` 只是 UUID 值 |
| **应用层** | 时间戳与更新主体 | **不建触发器**。`updated_time` 由 SQLAlchemy `onupdate` 维护，`updated_by` 由 `Store._touch()` 写入 |
| **应用层** | 字段校验、状态枚举 | **不建 CHECK**。`services/validation.py` 统一负责格式、长度（与列宽对齐）、URL 合法性、状态枚举与审计主体类型；超长输入在写入前被拒绝 |

数据库只做「结构正确」的最后防线，不做业务判断。冒烟测试会查询 `pg_constraint` / `information_schema` 验证：6 张表标准列齐全且类型/可空性正确、`gen_random_uuid()` 与 `now()` 默认值落库、会话时区 `Asia/Shanghai`、实际插入由数据库生成 UUIDv4 且 `created_by` 缺失被拒绝；以及主键 6、唯一 5、**外键 0、CHECK 0、触发器 0**。

### Redis 状态（全部带 TTL，不落库）

| 前缀 | 内容 | 有效期 |
| --- | --- | --- |
| `auth:sso:user:*` | 用户会话（含 CSRF 值）：支撑外部应用长期自动认证 | 30 天，每次有效访问滑动续期 |
| `auth:sso:admin:*` | 管理员会话（含 CSRF 值），不参与外部认证 | 8h，滑动续期 |
| `auth:ticket:*` | 一次性登录票据，绑定应用、回调、挑战码与用户 | 90s |
| `auth:form:<用途>:*` | 一次性表单令牌 `lt` | 10min |
| `auth:fail:*` / `auth:lock:*` | 登录失败计数与锁定 | 5min |
| `auth:rate:*` | 匿名接入申请限流计数 | 1h |

开发阶段不承载生产数据，结构演进统一收敛在唯一 `0001` 初始迁移。

---

## 6. 安全设计

- **回调地址精确匹配**：注册时逐个校验为不含 fragment / 凭据的 http(s) 绝对地址，授权时字符串精确比对，不使用正则或前缀匹配。
- **挑战码与票据**：票据一次性（Redis `GETDEL`，90 秒），绑定应用、回调与挑战码；`state` 原样回传；验票时常量时间比对挑战码。
- **授权硬校验**：签发票据与核验票据**两处**都要求 `approved` 授权；撤销/停用对尚未核验的票据立即生效。
- **表单防护**：一次性 `lt`（匿名与登录/注册/向导）、会话级 CSRF（门户与管理动作）、登录失败 5 次锁定 5 分钟、匿名申请按 IP 限流。
- **账号防护**：scrypt 内存硬哈希 + 常量时间比较；HttpOnly / SameSite=Lax Cookie，生产强制 Secure；用户枚举统一错误文案。
- **渲染与存储**：所有外部文本 HTML 转义；全部 SQL 走 SQLAlchemy 参数化 / ORM；初始管理员用事务级 advisory lock 防并发。
- **输入校验前置**：所有表单字段在进入数据库前于 `validation.py` 校验格式、长度（与列宽对齐）与枚举；`Store` 在写入授权记录前校验两端引用存在，不依赖数据库报错兜底。
- **长期会话与退出登录**：用户会话 30 天、管理员 8h，每次有效访问把 Redis TTL 与 Cookie `max_age` 一起滑动续期（含 `/sso/authorize` 签票）；`/logout` 同步删除 Redis 会话并清除 Cookie，续期中间件不会把已登出的 Cookie 写回。登出只销毁当前浏览器会话，不做全端下线，也不广播到外部应用。

> **取舍**：30 天持久会话换来「长期免登录」，代价是共享设备上的暴露窗口变长，依赖用户主动退出登录。若要更严，可缩短 `USER_SESSION_LIFETIME`、改为「记住我」可选，或增加按账号的会话索引实现全端下线（当前刻意不维护该索引，避免额外状态）。

---

## 7. 本地运行

```bash
# 1. 准备本机 PostgreSQL / Redis（连接串写入 .env，参考 .env.example）
#    PostgreSQL 需 13+（内置 gen_random_uuid()）；数据库时区设为 Asia/Shanghai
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
uv run --env-file .env python scripts/smoke_test.py     # 126 项端到端冒烟，脚本自清库，可重复运行
```

冒烟测试覆盖：**全表标准列（UUIDv4 主键、创建/更新主体与带时区时间、上海时区、验票 id 与库内主键一致）**、数据库约束分层落库、设置向导并发唯一、双账号隔离、应用层字段长度/格式校验、接入申请与审核、授权申请与审核、两条 SSO 路径、挑战码与票据一次性、撤销/停用即时生效、匿名限流、端点精简；以及**用户长期会话 TTL、滑动续期与 Cookie 同步、管理员会话独立、退出登录彻底销毁、外部认证层无会话/登出端点**。

**上手顺序**：打开 `/admin` → 设置初始管理员 → 应用方在 `/apply` 提交接入 → 后台批准拿到 `client_id` → 用户 `/register` 注册并申请授权 → 后台批准 → 应用按第 3 节接入。

---

## 8. 范围说明（刻意不做）

- **不做任何第三方协议兼容层**：不提供旧版端点、XML 校验视图、代理票据链。
- **不做身份层签名令牌**：无签名身份令牌 / 密钥发现 / 对外会话管理端点；业务只需要「应用知道当前登录者是谁」，验票响应已满足。本应用自身会话只服务于门户、后台与外部认证时的免密判断，不提供对外接口。
- **不做多余凭证能力**：无 refresh / introspection / revocation / client credentials / device flow；应用自行管理本地会话。
- **不做跨应用登出广播**：单应用登出不影响其他应用已建立的本地会话。
- **不做管理 REST API**：管理操作全部在后台页面完成。
- **不做外部身份源**：无 LDAP / 第三方登录 / MFA / SAML。
