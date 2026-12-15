# Docker、Redis 缓存与 RQ 发布任务

- API 与 RQ Worker 使用同一个镜像。开发环境通过 Compose 启动独立的 PostgreSQL 和 Redis，生产连接现有 PostgreSQL，通过现有 Nginx 反向代理，并共享图片目录。
- 文章列表、详情和 Sitemap 使用带 TTL 的 Redis 缓存。PostgreSQL 在内容写入事务中更新缓存版本，读端按版本取值。Redis 故障时直接回查 PostgreSQL。
- 启用 RQ 后，手工发布在 PostgreSQL 接单后返回 HTTP 202 和任务 ID。独立派发进程将未派发的记录送入 Redis，并限次补投已丢失但还没有终态的任务。管理页轮询状态，同一草稿版本使用确定的任务 ID。Worker 验证草稿版本并复用原有发布事务，成功回执或审核拒绝结果都与审稿记录同事务保存；数据库更新内容时推进草稿版本。定时发布继续使用现有调度。
- 验证重复入队、Worker 的成功和失败状态、跨进程缓存失效、Redis 降级以及开发环境启动。生产切换在独立环境验收后进行。
