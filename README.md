# AnimePulse — 多 Agent 协作与高可用全栈内容平台

> 面向中 / 英 / 日 / 韩四语动漫资讯场景的自动化内容生产与发布平台。针对多语言采编人工成本高、AI 自动撰稿易编造信源与难控质等痛点，基于自研 **`AgentHarness`** 编排多 Agent 协作、按需动态加载审稿 Skill，并通过 Outbox 异步队列与两级版本缓存实现高并发安全交付。

![Python](https://img.shields.io/badge/Python-3.11+-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-009688?logo=fastapi&logoColor=white)
![React](https://img.shields.io/badge/React-19-61DAFB?logo=react&logoColor=black)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-4169E1?logo=postgresql&logoColor=white)
![Redis](https://img.shields.io/badge/Redis-7-DC382D?logo=redis&logoColor=white)
![Docker](https://img.shields.io/badge/Docker_Compose-2496ED?logo=docker&logoColor=white)

---

## 核心解决的问题

1. **防幻觉与独立质检**：传统单 Agent 流水线职责过重、容易编造新闻来源，且返修时往往整篇推倒重跑；系统将生产链路拆分为“**研究 Agent → 撰稿 → 三专员并行审稿**”，工具域严格隔离，引用证据必须绑定真实抓取档案。
2. **动态规范与防注入**：将所有编辑核验规范一次性塞入提示词会稀释注意力；系统仅向 Agent 暴露 Skill 目录摘要并支持 `load_skill` 按需加载 SOP，同时严格隔离外部网页不可信文本防 Prompt 注入。
3. **高可用异步发布与缓存一致性**：多进程并发发稿与缓存更新存在超时、丢单与读写竞态风险；通过 **PG Outbox 持久接单 + 独立 Dispatcher 补投 + RQ 异步执行** 以及 **PG 触发器两级版本号缓存 + 互斥锁防击穿** 实现高并发安全交付。

---

## 系统架构与核心流水线

### 1. 服务与存储架构

```mermaid
flowchart LR
  Browser["React 19 / Vite 前端"] --> API["FastAPI API + SSR HTML"]
  API --> PG[("PostgreSQL<br/>文章 / 版本触发器 / Outbox 任务 / Trace")]
  PG <-->|"持久接单 & 限次补投"| Dispatcher["独立 Dispatcher 进程"]
  Dispatcher --> QRedis[("Redis 队列实例<br/>AOF + noeviction")]
  QRedis --> RQ["RQ 审稿发布 Worker"]
  RQ -->|"同事务落库文章与回执"| PG
  API -->|"Last-Event-ID 断线续传 SSE"| Browser
  API <-->|"两级版本号 Key + Singleflight/互斥锁"| CRedis[("Redis 缓存实例<br/>allkeys-lru + 250ms 超时降级")]
```

### 2. 多 Agent 协作与局部返修闭环

```mermaid
flowchart LR
  Discover["候选发现与可信来源"] --> Research["研究 Agent<br/>站内查重 / 外网核验 / 引用溯源"]
  Research -->|"Research Dossier"| Write["结构化撰稿与四语本地化"]
  Write --> Parallel{"三专员并行审稿<br/>(工具域与证据 ID 隔离)"}
  Parallel --> F["事实与排期核查<br/>(fact_date)"]
  Parallel --> A["旧文查重对照<br/>(archive_diff)"]
  Parallel --> M["多语质量校对<br/>(multilingual_qa)"]
  F & A & M --> Gate{"发布门禁汇总"}
  Gate -->|"通过 (SHIP)"| Publish["幂等发布 / 版本受控更新"]
  Gate -->|"局部阻断 (REVIEW)"| Revise["局部返修<br/>仅重审未通过专员"]
  Revise --> Parallel
```

---

## 四大核心工程亮点

### 1. 自研 `AgentHarness` 与多 Agent 并行审稿编排
* **受控执行器**：[`automation/agent_harness.py`](automation/agent_harness.py) 中的 `AgentHarness` 与 `ToolSpec` 统一管控各 Agent 的时间预算、调用步数上限与只读工具白名单；禁止模型输出自由文本，强制经 `JSON Schema` 契约校验（[`automation/review_protocol.py`](automation/review_protocol.py)），并将正文声明与引用绑定至真实抓取观测 ID，从工程侧拦截幻觉。
* **多角色并行审稿与局部定向复审**：[`automation/ai_quality_judge.py`](automation/ai_quality_judge.py) 中的 `orchestrate_multi_agent_review` 将审稿解耦为三个并行专员（`fact_date` 仅允许外网核验工具、`archive_diff` 仅允许站内档案工具、`multilingual_qa` 仅允许 `load_skill`），严格拦截跨专员伪造观测 ID；某一项未通过时仅局部修改受影响字段，复审时**只重跑未通过专员（已通过专员零重复调用）**。
* **全链路 Trace 与断点续跑**：[`automation/harness_trace.py`](automation/harness_trace.py) 异步记录每次模型/工具调用耗时与 Token 用量；[`automation/generation_pipeline.py`](automation/generation_pipeline.py) 支持按 PG 阶段租约从研究/写稿/审稿断点接管续跑。

### 2. 动态 Skill 按需加载（Progressive Disclosure）与版本门禁
* **按需渐进加载**：[`automation/agent_prompts.py`](automation/agent_prompts.py) 按任务运行状态生成受信任的 Skill 目录摘要（`available_editorial_skills`）和场景指引（`trusted_editorial_skills`），Agent 可在预算内按需调用 `load_skill(skill)` 加载完整核验 SOP（如日期排期核验、旧文对照更新、多语事实校对等）。
* **不可信数据隔离**：系统提示词与程序注入的 Skill 明确与网页正文、搜索摘要、历史文章等外部数据隔离，防御间接 Prompt 注入。
* **版本绑定防越权发布**：锁定“研究档案 → 草稿指纹 → 审核结论”的强版本映射，草稿内容或目标旧文发生变更后，旧审核回执自动失效，禁止跳过独立审核直接发稿。

### 3. Outbox 异步发布与事务幂等
* **持久接单不丢单**：[`automation/manual_publishing.py`](automation/manual_publishing.py)、[`automation/publish_dispatcher.py`](automation/publish_dispatcher.py) 与 [`automation/publish_queue.py`](automation/publish_queue.py) 实现标准事务发件箱模式——`POST /api/publish/{slug}` 先在 PostgreSQL 持久落单并返回 `HTTP 202`，即使队列 Redis 瞬时不可用，独立 Dispatcher 也会在恢复后自动派发并限次补投未终态任务。
* **端到端防重复发文**：基于草稿版本生成确定性任务 ID，结合数据库行锁与“审核记录 + 文章状态 + 发布回执”同事务提交实现零重发；管理端通过支持 `Last-Event-ID` 断点补发的 **SSE**（[`automation/publish_events.py`](automation/publish_events.py)）实时消费排队、审稿与发布状态，断连时自动降级回状态查询接口。

### 4. 两级版本化缓存、互斥锁防击穿与双 Redis 隔离
* **双 Redis 实例物理隔离**：[`compose.yaml`](compose.yaml) 将队列 Redis（`--appendonly yes` + `noeviction` 防丢任务）与公共缓存 Redis（`--save ""` + `allkeys-lru`）完全隔离，互不抢占内存与淘汰策略。
* **两级版本号 + 双层防击穿**：[`automation/public_cache.py`](automation/public_cache.py) 利用 PostgreSQL 触发器分别维护**全局列表版本号**（`public_content_version`）与**单篇文章行级版本号**（`article_content_versions`），编辑单篇文章时不影响其余文章的温暖缓存，并彻底消灭多进程删缓存与写库的读写竞态；缓存未命中时通过**进程内 Singleflight（`threading.Event`）+ 跨进程 Redis 分布式互斥锁**防止缓存击穿，且配置 `250ms` 超时快速降级回查 PostgreSQL。

---

## 工程验证与本地压测数据

> 以下数据均在隔离的本地 Docker Compose 基准环境实测采集（1000 篇合成文章、k6 `4 VUs × 15s`，详细方法与原始 JSON 见 [`docs/2026-11-28-interview-hardening.md`](docs/2026-11-28-interview-hardening.md) 与 [`docs/operations/2026-11-28-sitemap-fallback.md`](docs/operations/2026-11-28-sitemap-fallback.md)）。

### 1. 公开读路径 k6 压测（优化后无缓存回源链路）

| 运行工况 | P50 延迟 | P95 延迟 | 吞吐 (RPS) | 请求失败数 | Redis 命中率 | 原始报告 |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| **缓存开启（预热）** | **12.3 ms** | **123.7 ms** | **122.1** | `0 / 1844` | `100%` | [结果 JSON](ops/benchmarks/public_read_load_sitemap_optimized.json) |
| **缓存关闭（直查库）** | 193.0 ms | 2359.0 ms | 5.8 | `0 / 96` | — | [结果 JSON](ops/benchmarks/public_read_load_sitemap_optimized.json) |
| **缓存 Redis 宕机降级** | 208.2 ms | 2379.0 ms | 5.7 | `0 / 96` | — | [结果 JSON](ops/benchmarks/public_read_load_sitemap_optimized.json) |

### 2. PostgreSQL 四语全文 / Trigram 检索迁移对照
* 基于 Alembic 增量迁移（[`ops/migrations/`](ops/migrations/)）为英文新增 `tsvector + GIN`，为中日韩标题与摘要新增 `pg_trgm + GIN`（支持平滑降级回 `ILIKE` 与一键回滚）。
* 在 5000 篇合成文章本地对照测试中，英文与中日韩 10 组查询 SQL 执行时间中位数较旧 `ILIKE` 缩短 `1.67× – 2.65×`（详见 [`ops/benchmarks/search_fts.md`](ops/benchmarks/search_fts.md)）。

### 3. 自动化测试覆盖
* **后端回归测试**：涵盖 Agent 契约校验、多 Agent 并行与局部返修隔离、动态 Skill 加载、Outbox 发布与版本化缓存互斥锁等 **1800+ 项** pytest 测试（离线全量实测 **1793 项通过**，17 项真实 PG / Redis 集成门控跳过）。
* **前端工程测试**：Vitest 组件与 SEO 路由单元测试 + ESLint 检查。

---

## 快速开始

### 方式一：零依赖 1 分钟体验多 Agent 离线闭环（无需任何模型密钥）

```sh
python -B automation/offline_agent_fixture.py --output ./animepulse-demo.json
```

该脚本使用确定性测试替身完整跑通：**候选研究工具调用 → 抓取证据绑定 → 独立审稿护栏 → 技术发布门禁**，不写数据库、不发起外网请求。

### 方式二：Docker Compose 一键启动完整服务栈

```sh
# 1. 复制并按需修改环境变量（至少保留默认的本地开发配置）
cp .env.example .env

# 2. 构建并启动 API、RQ Worker、Dispatcher、Alembic 迁移、PG 与双 Redis
docker compose up --build -d

# 3. 健康检查
curl http://127.0.0.1:3001/healthz
```

* 如需同时体验独立多阶段生成 Worker，可追加 `--profile generation` 并设置 `ENABLE_GENERATION_PIPELINE=1`。
* 前端本地开发运行 `npm ci && npm run dev`，构建运行 `npm run build`。

### 运行回归测试

```sh
# 后端离线全量回归（需先执行 npm run build 生成前端静态资源供 SSR 用例检查）
pip install -r automation/requirements-test.txt
npm ci && npm run build
PYTHONPATH=automation PYTHON_DOTENV_DISABLED=1 python -B -m pytest -q

# 前端单元与 Lint 检查
npm run test:run
npm run lint
```

---

## 仓库目录结构

```text
.
├── automation/                 # FastAPI 后端、AgentHarness、多 Agent 审稿与队列核心
│   ├── agent_harness.py        # 受控执行循环（时间预算 / 步数上限 / 只读工具白名单）
│   ├── ai_quality_judge.py     # 三专员并行审稿编排与局部返修复审逻辑
│   ├── agent_prompts.py        # 版本化角色 Prompt 与渐进式动态 Skill 目录/上下文
│   ├── generation_pipeline.py  # PG 阶段租约续跑 Worker
│   ├── public_cache.py         # 两级 PG 版本化缓存 + Singleflight + 分布式互斥锁
│   ├── publish_dispatcher.py   # Outbox 持久派发与补投进程
│   └── tests/                  # 后端单元与可选真服务集成测试
├── src/                        # React 19 + Vite 前端（公开站 SSR Hydration + 管理后台）
├── ops/                        # Alembic 迁移、容器建库脚本、k6 压测与离线评测工具
├── docs/                       # 架构设计文档与本地工程验收记录
├── compose.yaml                # 本地完整编排（API / Worker / Dispatcher / PG / 双 Redis）
├── compose.production.yaml     # 生产环境覆盖配置模板（非 root、外部 PG/环境注入）
└── .env.example                # 环境变量配置示例（请勿提交真实 .env）
```

---

## 安全与生产配置提示

* 本仓库为开源脱敏版本，所有生产密钥、站点域名（默认占位 `https://example.com`）、真实上传媒体与运维脚本均已剥离。
* 生产环境部署时请务必通过环境变量显式配置：`APP_ENV=production`、强随机 `JWT_SECRET`、`SITE_URL`、`GOOGLE_CLIENT_ID` 与 `ADMIN_EMAILS`。
* 详细架构与压测复跑说明见 [`docs/superpowers/specs/2026-10-29-agent-harness-foundation-design.md`](docs/superpowers/specs/2026-10-29-agent-harness-foundation-design.md) 与 [`docs/superpowers/specs/2026-11-14-docker-redis-rq-design.md`](docs/superpowers/specs/2026-11-14-docker-redis-rq-design.md)。
