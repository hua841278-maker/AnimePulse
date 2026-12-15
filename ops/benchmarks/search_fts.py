"""Compare the actual search SQL in a deterministic, transaction-local fixture."""
import argparse
from collections import Counter
import os
from pathlib import Path
import statistics
import sys
from urllib.parse import urlsplit

import psycopg2
from psycopg2.extras import Json, execute_values

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'automation'))

QUERIES = (
    ('en', 'dragon ball'), ('en', 'winter premiere'), ('en', 'cast announcement'),
    ('en', 'episode guide'), ('zh', '鬼灭之刃'), ('zh', '动画'),
    ('ja', '葬送のフリーレン'), ('ja', '新作'),
    ('ko', '나 혼자만 레벨업'), ('ko', '예고'),
)


def seed(count):
    base = 'The production team updated its regional schedule and shared the official streaming list. '
    filler = base * 8
    for i in range(1, count + 1):
        series = 'Dragon Ball' if i % 117 == 0 else f'Series {i % 777}'
        english = 'winter premiere' if i % 13 == 0 else 'season schedule'
        note = ('cast announcement' if i % 19 == 0 else 'staff details')
        body = f'<p>{filler}{"episode guide" if i % 2 == 0 else "event details"}.</p>'
        zh = '鬼灭之刃' if i % 79 == 0 else f'系列 {i % 631}'
        ja = '葬送のフリーレン' if i % 89 == 0 else f'シリーズ {i % 667}'
        ko = '나 혼자만 레벨업' if i % 97 == 0 else f'시리즈 {i % 701}'
        translations = {
            'en': {'title': f'{series} {english}', 'meta_description': note, 'html_content': body},
            'ja': {'title': ja, 'excerpt': '新作 放送予定' if i % 4 == 0 else '放送のご案内'},
            'ko': {'title': ko, 'excerpt': '예고 소식' if i % 5 == 0 else '방송 일정'},
        }
        yield (i, f'fts-bench-{i}', zh, '<p>官方资讯 ' + filler + '</p>',
               '动画播出指南' if i % 3 == 0 else '官方排期简报',
               'News', 'draft' if i % 23 == 0 else 'published', Json(translations))


def nodes(plan):
    yield plan
    for child in plan.get('Plans', []):
        yield from nodes(child)


def benchmark(url, count, runs):
    from publisher import _article_search_statement

    conn = psycopg2.connect(url, connect_timeout=5)
    try:
        with conn.cursor() as cursor:
            cursor.execute("SET LOCAL statement_timeout = '30s'")
            cursor.execute('CREATE TEMP TABLE articles (LIKE public.articles INCLUDING ALL) ON COMMIT DROP')
            execute_values(cursor, '''INSERT INTO articles
                (id, slug, title, content, excerpt, category, status, translations) VALUES %s''',
                           seed(count), page_size=200)
            cursor.execute('ANALYZE articles')
            cursor.execute('SHOW server_version')
            server = cursor.fetchone()[0]
            cursor.execute('SELECT status, count(*) FROM articles GROUP BY status')
            statuses = dict(cursor.fetchall())
            results = []
            for lang, term in QUERIES:
                statements = [_article_search_statement(term, lang, 30, legacy=legacy) for legacy in (True, False)]
                records = [[], []]
                for n in range(runs + 1):
                    for order in ([0, 1] if n % 2 == 0 else [1, 0]):
                        statement, params = statements[order]
                        cursor.execute('EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) ' + statement, params)
                        row = cursor.fetchone()[0][0]
                        if n:
                            records[order].append(row)
                results.append((lang, term, records))
            return server, statuses, results
    finally:
        conn.rollback()
        conn.close()


def render(server, statuses, results, runs, environment):
    lines = [
        '# PostgreSQL 搜索：LIKE 与索引检索的本地对照', '',
        f'- 环境：{environment}；PostgreSQL {server}。',
        f'- 数据：固定合成集 {sum(statuses.values())} 篇（已发布 {statuses.get("published", 0)}，'
        f'草稿 {statuses.get("draft", 0)}）；在回滚即销毁的临时表导入，复用现有文章索引定义。',
        f'- 方法：原 ILIKE 与新 SQL 各预热一次、各测 {runs} 次，交替运行；每次 LIMIT 30。'
        '记录 EXPLAIN (ANALYZE, BUFFERS, FORMAT JSON) 的 Execution Time 中位数；不含网络、应用映射或规划耗时。',
        '- 英文为词干检索；中日韩索引标题与摘要。两种方法的匹配语义不同，结果数不要求相同；'
        '此处不评估召回质量。慢于旧查询的结果也保留。', '',
        '| 语言 | 查询 | ILIKE 中位数 ms | 新查询中位数 ms | 旧/新倍率 | 新计划采用的索引 |',
        '| --- | --- | ---: | ---: | ---: | --- |',
    ]
    raw = []
    for lang, term, (before, after) in results:
        a = [row['Execution Time'] for row in before]
        b = [row['Execution Time'] for row in after]
        ma, mb = statistics.median(a), statistics.median(b)
        hits = Counter(node['Index Name'] for row in after for node in nodes(row['Plan']) if 'Index Name' in node)
        names = ', '.join(f'`{name}` ({n}/{runs})' for name, n in sorted(hits.items())) or '未使用索引'
        lines.append(f'| {lang} | {term} | {ma:.3f} | {mb:.3f} | {ma / mb:.2f}× | {names} |')
        raw.append(f'- {lang} / {term}：旧 {a}；新 {b}。')
    lines += ['', '## 全部计时样本（ms）', '', *raw, '',
              '复跑：在完成搜索迁移的本地基准库设置 `DATABASE_URL`，运行 '
              '`python -B ops/benchmarks/search_fts.py --rows 5000 --runs 5 --environment "<本机环境>"`。'
              '该脚本仅接受环回地址上的 `animepulse_bench` 数据库。']
    return '\n'.join(lines) + '\n'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--rows', type=int, default=5000)
    parser.add_argument('--runs', type=int, default=5)
    parser.add_argument('--environment', required=True)
    parser.add_argument('--output', type=Path, help='Write measured Markdown instead of printing it')
    args = parser.parse_args()
    if not 1000 <= args.rows <= 50000 or not 3 <= args.runs <= 20:
        parser.error('use 1000–50000 rows and 3–20 measurements per query')
    url = os.environ.get('DATABASE_URL', '')
    target = urlsplit(url)
    if target.hostname != '127.0.0.1' or target.path != '/animepulse_bench' or target.query:
        parser.error('DATABASE_URL must explicitly target local 127.0.0.1/animepulse_bench')
    server, statuses, results = benchmark(url, args.rows, args.runs)
    text = render(server, statuses, results, args.runs, args.environment)
    if args.output:
        args.output.write_text(text, encoding='utf-8')
    else:
        print(text, end='')


if __name__ == '__main__':
    main()
