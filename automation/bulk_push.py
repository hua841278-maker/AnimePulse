"""Safely preview or submit recently updated, indexable article URLs to IndexNow."""
import argparse
import json
import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv(override=True)

import requests
from article_locale_policy import article_locale_state
from database import get_connection, release_connection
from feature_flags import enabled
from seo_indexer import (
    article_urls_for_slug,
    _get_or_create_indexnow_key,
)

SITE_URL = os.environ.get("SITE_URL", "https://example.com")
HOST = SITE_URL.replace("https://", "").replace("http://", "").split("/")[0]
def get_indexable_articles(limit: int = 500, since: str = None):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            query = """
                SELECT slug, title, content, meta_description, cover_image,
                       translations, status, updated_at
                FROM articles
                WHERE status = 'published'
            """
            params = []
            if since:
                query += " AND updated_at >= %s"
                params.append(since)
            query += " ORDER BY updated_at DESC LIMIT %s"
            params.append(max(1, min(int(limit or 500), 45000)))
            cur.execute(query, tuple(params))
            articles = []
            for row in cur.fetchall():
                translations = row[5]
                if isinstance(translations, str):
                    try:
                        translations = json.loads(translations)
                    except (TypeError, ValueError):
                        translations = {}
                article = {
                    "slug": row[0],
                    "title": row[1],
                    "content": row[2],
                    "meta_description": row[3],
                    "cover_image": row[4],
                    "translations": translations or {},
                    "status": row[6],
                    "updated_at": row[7],
                }
                state = article_locale_state(article)
                if state["indexableLangs"]:
                    articles.append({**article, **state})
            return articles
    finally:
        release_connection(conn)


def build_indexnow_urls(articles):
    all_urls = []
    for article in articles:
        indexable_langs = article.get("indexableLangs")
        if not isinstance(indexable_langs, list):
            indexable_langs = article_locale_state(article)["indexableLangs"]
        all_urls.extend(
            article_urls_for_slug(
                article["slug"],
                indexable_langs,
            )
        )
    return list(dict.fromkeys(all_urls))


def bulk_push(
    limit: int = 500,
    delay: float = 0.5,
    execute: bool = False,
    since: str = None,
):
    articles = get_indexable_articles(limit, since)
    all_urls = build_indexnow_urls(articles)
    print(f"[BulkPush] indexable_articles={len(articles)} url_count={len(all_urls)}")

    if not execute:
        print("[BulkPush] DRY RUN：未发送网络请求；执行必须同时提供 --execute --since。")
        return {
            "dry_run": True,
            "article_count": len(articles),
            "url_count": len(all_urls),
        }
    if not since:
        raise ValueError("--execute requires --since")
    if not enabled("INDEXNOW_ENABLED"):
        print("[BulkPush] 跳过：INDEXNOW_ENABLED 未开启")
        return {
            "dry_run": False,
            "skipped": "INDEXNOW_ENABLED",
            "url_count": len(all_urls),
        }
    if not all_urls:
        return {"dry_run": False, "submitted": 0, "url_count": 0}

    key = _get_or_create_indexnow_key()
    batch_size = 500
    submitted = 0
    for i in range(0, len(all_urls), batch_size):
        batch = all_urls[i:i + batch_size]
        payload = {
            "host": HOST,
            "key": key,
            "keyLocation": f"{SITE_URL}/{key}.txt",
            "urlList": batch
        }
        try:
            resp = requests.post(
                "https://api.indexnow.org/indexnow",
                json=payload,
                headers={"Content-Type": "application/json; charset=utf-8"},
                timeout=15,
                proxies={"http": None, "https": None}
            )
            print(f"[IndexNow] 批次 {i//batch_size+1}: {resp.status_code} ({len(batch)} URLs)")
            if resp.status_code in (200, 202):
                submitted += len(batch)
        except Exception as e:
            print(f"[IndexNow] 批次 {i//batch_size+1} 异常: {e}")
        time.sleep(delay)
    return {
        "dry_run": False,
        "submitted": submitted,
        "url_count": len(all_urls),
    }

if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--limit", type=int, default=200, help="最大文章数")
    parser.add_argument("--delay", type=float, default=0.5, help="每次推送间隔秒数")
    parser.add_argument("--execute", action="store_true", help="实际发送 IndexNow 请求")
    parser.add_argument("--since", help="只处理该 ISO 日期或时间之后更新的文章")
    args = parser.parse_args()
    bulk_push(
        limit=args.limit,
        delay=args.delay,
        execute=args.execute,
        since=args.since,
    )
