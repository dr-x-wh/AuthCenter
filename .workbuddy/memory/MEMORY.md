# AuthCenter 项目长期笔记

- 项目定位：**完整 CAS 3.0.3 规范**的统一认证中心，同一服务端并列提供 CAS 1.0 / 2.0 / 3.0 校验端点（用户最终确认「还原完整CAS」）；Python 3.12 + FastAPI + SQLAlchemy(asyncpg) + Redis(asyncio)，包管理 uv，代码质量 Ruff（`select = ["ALL"]`，复杂度阈值已在 pyproject 放宽）。
- 协议口径（重要，别再删旧端点）：CAS 三代是能力线性递进，但**没有版本协商，版本由客户端调用的校验 URL 决定**；官方 3.0.3 规范本身就是三代合订，§2 URI 表并列 1.0/2.0/3.0 端点，`/p3/` 前缀当年就是为保持 2.0 端点不变而新增。phpCAS / Java CAS Client / django-cas-ng 默认打 `/serviceValidate`；只留 `/p3/*` 会让这些客户端 404。新应用推荐 3.0 端点（属性 + JSON）。

## 既有约定（务必沿用）
- `app/api/routes/__init__.py` 汇总 `routers` 列表，`app/api/router.py` 顺序注册；FastAPI 新版本用 `_IncludedRouter` 惰性挂载，`app.routes` 数量少不代表路由失效。
- `app/lifespan.py` 通过 `app.state.session_factory` / `app.state.redis` 注入连接；请求级依赖在 `app/api/deps.py`，写操作由 repository 自行 commit。
- 业务 API 统一用 `core/response.py` 的 `Result` 结构；**CAS 协议端点必须返回协议原生格式**（XML/JSON/纯文本/重定向），不能套 `Result`。
- 全局异常处理器在 `core/errors.py`；`BusinessError` → HTTP 200 + `code=-1`。

## 关键实现决策
- 数据库建表只走 Alembic（`python -m app.cli init-db`），不要与 `Base.metadata.create_all` 双轨混用。开发态不承载生产数据，**结构演进合并为唯一 `0001` 初始迁移**；需要重建时按 README 第 1 节清空 public schema + Redis `cas:*` 后 `upgrade head`。
- 表单仅接受 `application/x-www-form-urlencoded`，因为环境未安装 python-multipart；新增依赖前先确认是否真的需要。
- 生产环境配置校验：`ENV=production` 强制 `ADMIN_API_KEY` 非空、`TGC_COOKIE_SECURE=true`、`ALLOW_INSECURE_PGT_URL=false`。
- 端到端验证入口：`scripts/smoke_test.py`（**103 项**，通过管理 API 自举演示数据，自举断言恒定执行因此计数稳定、可重复运行）与 `scripts/check_first_user.py`（临时空库验证首用户管理员，自动删库）。
- `CASService.validate()` 用 `CasProtocol = Literal["v1","v2","v2proxy","p3","p3proxy"]` 一套逻辑服务五类端点：`v2proxy/p3proxy` 接受 PT、`p3/p3proxy` 释放属性、仅 `v1` 不支持 `pgtUrl` 且返回纯文本；2.0/3.0 共用 `cas_xml` 视图。三套端点消费同一张一次性 ST。

## 门户与授权模型（单版 0001 迁移后）
- `cas_service_grants` 是唯一授权真相：只有 `approved` 可拿票据；CAS 在**签票 + 校验**两阶段都校验，撤销即时生效。注册用户默认零授权。
- `TGC_COOKIE_PATH` 必须为 `/`，门户首页 `/` 与 `/cas/*` 共用同一 TGT；修改此值会破坏首页登录态。
- 首个注册用户自动成为管理员，靠 `pg_advisory_xact_lock` 防并发；管理员角色也可由 CLI `promote-admin` 或管理 API `PATCH /users/{name}/role` 调整。
- 门户页面与动作集中在 `services/portal.py`、`services/portal_pages.py`、`api/routes/portal.py`；所有 POST 以 303 回首页 + `?notice=`，管理动作要求 TGC 用户 `is_admin=True`。
- 新增依赖仍是零；页面为纯标准库 HTML 渲染，所有用户可控文本必须转义。

## 匿名应用接入申请
- `cas_service_requests` 与 `cas_service_grants` 是两条不同链路：前者是「应用方申请把应用接入认证中心」（匿名，管理员审核通过后才生成 `cas_services` 记录），后者是「用户申请访问已接入应用」。
- 公开端点 `/apply`、`/apply/status` 无需登录；凭 `public_id`（REQ- 编号）+ `contact_email` 查询，避免公开列举。防滥用靠 LT 一次性令牌 + `cas:apply:rate:*` IP 限流；`service_id` 正则必须匹配应用入口且不能匹配外部域名样本。
- 批准动作在 `ServiceRequestRepository.approve` **单事务**内创建服务并更新申请状态；`PortalService.review_application` 同时供门户与 admin API 使用，批准后自动给联系邮箱对应账号 + 审核人开通授权。
