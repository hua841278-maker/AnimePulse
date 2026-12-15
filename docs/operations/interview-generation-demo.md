# AnimePulse：阶段续跑与故障演示

已有草稿的审核发布继续使用 Redis/RQ。新增的生成 Worker 从 PostgreSQL 领取阶段，默认关闭；试用时不能同时运行旧定时发布。一次任务的研究档案、写稿快照、独立审稿结论分别持久化，最终发布仍使用原门禁。文章、审稿记录、来源处理标记及生成任务终态在同一事务提交。

## 本地启动

```sh
ENABLE_GENERATION_PIPELINE=1 ENABLE_PUBLISH_SCHEDULER=0 ANIME_AGENT_TRACE_ENABLED=1 \
  docker compose --profile generation up --build -d
```

PowerShell 下先分别设置 `$env:ENABLE_GENERATION_PIPELINE='1'`、`$env:ENABLE_PUBLISH_SCHEDULER='0'`、`$env:ANIME_AGENT_TRACE_ENABLED='1'`，再运行同一条 `docker compose` 命令。空库不自动发稿。以下接口需要管理员 JWT：

- `POST /api/admin/generation-jobs/{candidate_id}`：接收数据库中已有且正文已核验的候选，不接收客户端稿件或审核结论；返回 `202` 和任务地址。候选及业务版本相同则返回同一任务。
- `GET /api/admin/generation-jobs/{job_id}`：返回阶段、状态、尝试次数、中断次数、失败类别和 `trace_run_id`。有提交结果时显示文章 slug 和审核 ID，不输出正文、模型响应或密钥。
- `GET /api/admin/generation-jobs/metrics`：按阶段、状态和失败类别计数，报告就绪积压、最长等待、过期租约。就绪等待到 5 分钟显示 `queue_backlog`，过期租约显示 `expired_leases`。这是管理员自查接口，不包含外部告警推送。

每个阶段最多尝试 3 次。重领只从未提交的阶段执行；若进程在模型已响应但阶段结果尚未提交时退出，该阶段可能重做。重领后，旧租约不能再写回结果。审稿拒绝、工具故障、进程中断在任务记录中分别可见。Trace 可以丢失，不能用它判断是否发稿。

## 不用模型密钥的复现方式

在一次性的本地 `animepulse_test` 数据库上，设置 `PYTHON_DOTENV_DISABLED=1`、`ANIMEPULSE_RUN_GENERATION_INTEGRATION=1` 和本地 `DATABASE_URL`。从项目根目录运行：

```sh
export PYTHONPATH=automation:automation/tests:ops:.
python -B ops/container_database.py --initialize
python -B -m pytest -q -s --noconftest automation/tests/test_generation_pipeline.py
```

Windows 设置 `PYTHONPATH` 时使用分号。测试用替身提供模型和索引通知，其他步骤走实库。写稿后测试直接结束子进程，再启动新进程；核对三次模型阶段调用、一个数据库发布回执及同任务的四个 Trace 阶段。测试也会强制过期一个租约，验证新 Worker 能接手、旧 Worker 无法提交，以及旧文下架后修订只能存为独立草稿。不要将测试命令指向线上库。

保存到 `generation_jobs` 的私有快照是继续执行的依据。若长时间停工导致上传文件已被维护程序清理，重新发布仍会接受媒体检查，不会自动放行缺图稿件。

## 本地缓存基准

先运行 `docker compose build api`，再运行 `python -B ops/benchmark_public_cache.py --samples 30`。脚本使用独立 Compose 项目、仅监听本机，分别抽测三种请求路径，并用 Redis 和 PostgreSQL 的实际计数核对。

2026-11-21 实测：库中 240 篇合成文章，每次 `/api/articles` 返回 60 篇，三组 HTTP 状态与响应正文完全相同。

| 模式 | 样本数 | 中位数 | p95 | PostgreSQL 文章查询 |
| --- | ---: | ---: | ---: | ---: |
| Redis 热命中 | 30 | 2.02 ms | 2.67 ms | 0 |
| 冷缓存回查 | 30 | 197.42 ms | 206.40 ms | 30 |
| Redis 停机回源 | 30 | 198.42 ms | 207.95 ms | 30 |

三组各做 30 次内容版本查询。冷读组每次缓存未命中并重新填充；故障组在请求前后验证 Redis 容器均已停机。结果只代表本机合成数据和串行请求，不代表生产延迟、并发吞吐或 CDN 表现。
