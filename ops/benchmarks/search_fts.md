# PostgreSQL 搜索：LIKE 与索引检索的本地对照

- 环境：Windows 10（19045）/ Docker Desktop Linux；16 vCPU，16672215040 B Docker 内存配额，PostgreSQL 与客户端分容器；PostgreSQL 16.16。
- 数据：固定合成集 5000 篇（已发布 4783，草稿 217）；在回滚即销毁的临时表导入，复用现有文章索引定义。
- 方法：原 ILIKE 与新 SQL 各预热一次、各测 5 次，交替运行；每次 LIMIT 30。记录 EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) 的 Execution Time 中位数；不含网络、应用映射或规划耗时。
- 英文为词干检索；中日韩索引标题与摘要。两种方法的匹配语义不同，结果数不要求相同；此处不评估召回质量。慢于旧查询的结果也保留。

| 语言 | 查询 | ILIKE 中位数 ms | 新查询中位数 ms | 旧/新倍率 | 新计划采用的索引 |
| --- | --- | ---: | ---: | ---: | --- |
| en | dragon ball | 115.352 | 48.737 | 2.37× | `articles_search_en_idx` (5/5) |
| en | winter premiere | 105.708 | 49.258 | 2.15× | `articles_search_en_idx` (5/5) |
| en | cast announcement | 112.209 | 49.543 | 2.26× | `articles_search_en_idx` (5/5) |
| en | episode guide | 127.435 | 48.154 | 2.65× | 未使用索引 |
| zh | 鬼灭之刃 | 102.299 | 59.601 | 1.72× | 未使用索引 |
| zh | 动画 | 98.895 | 59.208 | 1.67× | 未使用索引 |
| ja | 葬送のフリーレン | 113.256 | 66.569 | 1.70× | 未使用索引 |
| ja | 新作 | 115.744 | 61.042 | 1.90× | 未使用索引 |
| ko | 나 혼자만 레벨업 | 105.191 | 58.531 | 1.80× | 未使用索引 |
| ko | 예고 | 108.560 | 57.301 | 1.89× | 未使用索引 |

## 全部计时样本（ms）

- en / dragon ball：旧 [115.352, 116.925, 117.069, 111.259, 105.564]；新 [47.597, 56.032, 47.263, 48.737, 49.169]。
- en / winter premiere：旧 [105.39, 123.524, 104.478, 120.703, 105.708]；新 [47.723, 56.422, 49.258, 48.312, 53.188]。
- en / cast announcement：旧 [121.103, 112.209, 126.881, 108.17, 105.812]；新 [49.543, 50.78, 51.868, 45.887, 45.744]。
- en / episode guide：旧 [124.217, 128.462, 127.435, 125.899, 128.087]；新 [47.877, 48.134, 51.766, 48.154, 48.711]。
- zh / 鬼灭之刃：旧 [101.669, 104.778, 102.299, 100.569, 102.946]；新 [58.838, 59.372, 62.092, 59.601, 60.992]。
- zh / 动画：旧 [98.895, 102.065, 97.103, 99.766, 95.949]；新 [70.075, 58.51, 59.947, 59.208, 56.293]。
- ja / 葬送のフリーレン：旧 [105.61, 111.567, 114.687, 113.256, 116.548]；新 [59.175, 63.087, 66.569, 73.946, 77.341]。
- ja / 新作：旧 [109.629, 115.048, 117.452, 116.6, 115.744]；新 [59.135, 60.181, 61.042, 74.887, 65.643]。
- ko / 나 혼자만 레벨업：旧 [103.993, 107.175, 106.772, 105.191, 103.571]；新 [60.391, 58.531, 58.104, 57.965, 58.934]。
- ko / 예고：旧 [108.185, 111.668, 111.08, 107.31, 108.56]；新 [60.579, 57.204, 73.216, 55.81, 57.301]。

复跑：在完成搜索迁移的本地基准库设置 `DATABASE_URL`，运行 `python -B ops/benchmarks/search_fts.py --rows 5000 --runs 5 --environment "<本机环境>"`。该脚本仅接受环回地址上的 `animepulse_bench` 数据库。

## 如何解读

5000 篇合成文章中，10 项 SQL 执行时间中位数均低于旧查询；只有前三项英文查询实际选择了 GIN。其余 7 项包括全部中日韩查询仍未使用索引，不能把这些提速归因于 GIN。这组结果只反映数据库在该合成数据集上的执行速度，不代表线上端到端延迟或真实召回率。

## 复跑环境

在仓库根目录（本机已安装 `automation/requirements.txt`）：

```sh
docker compose -p animepulse-search-bench -f compose.yaml -f ops/benchmarks/compose.search.yaml up -d --wait db
export DATABASE_URL=postgresql://animepulse:animepulse@127.0.0.1:55432/animepulse_bench
export PYTHON_DOTENV_DISABLED=1
python -B ops/container_database.py --initialize --upgrade-search
python -B ops/benchmarks/search_fts.py --rows 5000 --runs 5 --environment "<记录实际环境>"
docker compose -p animepulse-search-bench -f compose.yaml -f ops/benchmarks/compose.search.yaml down
```

PowerShell 中以 `$env:DATABASE_URL=...` 和 `$env:PYTHON_DOTENV_DISABLED='1'` 设置同样的环境变量。上述命令仅启动默认凭据的本地基准数据库，不使用生产数据。
