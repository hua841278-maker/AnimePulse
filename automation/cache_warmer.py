import argparse
import os
import threading
import time
from urllib.parse import urljoin

import requests
from dotenv import load_dotenv

from database import get_connection, release_connection

load_dotenv()

SITE_URL = os.environ.get("SITE_URL", "https://example.com").rstrip("/")
LANGS = ("zh", "en", "ja", "ko")
USER_AGENT = "AnimePulse-cache-warmer/1.0"
DEFAULT_TIMEOUT = float(os.environ.get("CACHE_WARM_TIMEOUT", "4"))
DEFAULT_DELAY = float(os.environ.get("CACHE_WARM_DELAY", "0.02"))


def article_paths(slug, langs=LANGS):
    clean_slug = str(slug or "").strip("/")
    if not clean_slug:
        return []
    return [f"/{lang}/post/{clean_slug}" for lang in langs]


def recent_paths(slugs, langs=LANGS):
    paths = [f"/{lang}" for lang in langs]
    paths.append("/api/articles")
    for slug in slugs:
        paths.extend(article_paths(slug, langs))
    return paths


def warm_paths(paths, base_url=SITE_URL, session=None, timeout=DEFAULT_TIMEOUT, delay=DEFAULT_DELAY):
    session = session or requests.Session()
    base = base_url.rstrip("/") + "/"
    headers = {"User-Agent": USER_AGENT, "Accept": "text/html,application/json;q=0.9,*/*;q=0.8"}
    results = []

    for path in dict.fromkeys(paths):
        url = urljoin(base, str(path).lstrip("/"))
        start = time.monotonic()
        try:
            resp = session.get(url, timeout=timeout, headers=headers)
            elapsed = getattr(resp, "elapsed", None)
            seconds = elapsed.total_seconds() if elapsed else time.monotonic() - start
            results.append({"url": url, "status": resp.status_code, "seconds": seconds})
        except Exception as e:
            results.append({"url": url, "status": "error", "error": str(e), "seconds": time.monotonic() - start})
        if delay:
            time.sleep(delay)

    return results


def recent_slugs(limit=20):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT slug
                FROM articles
                WHERE status = 'published'
                ORDER BY date DESC
                LIMIT %s
                """,
                (int(limit),),
            )
            return [row[0] for row in cur.fetchall()]
    finally:
        release_connection(conn)


def warm_article(slug, base_url=SITE_URL):
    return warm_paths(article_paths(slug), base_url=base_url)


def warm_article_async(slug, base_url=SITE_URL):
    thread = threading.Thread(target=warm_article, args=(slug, base_url), daemon=True)
    thread.start()
    return thread


def warm_latest(limit=10, base_url=SITE_URL):
    slugs = recent_slugs(limit)
    return warm_paths(recent_paths(slugs), base_url=base_url)


def main():
    parser = argparse.ArgumentParser(description="Warm AnimePulse public caches.")
    parser.add_argument("--limit", type=int, default=10, help="Number of recent articles to warm.")
    parser.add_argument("--base-url", default=SITE_URL, help="Base URL to request.")
    parser.add_argument("--slug", help="Warm a single article slug.")
    args = parser.parse_args()

    results = warm_article(args.slug, args.base_url) if args.slug else warm_latest(args.limit, args.base_url)
    ok = 0
    for item in results:
        status = item["status"]
        if isinstance(status, int) and 200 <= status < 400:
            ok += 1
        print(f'{status} {item["seconds"]:.3f}s {item["url"]}')
    print(f"warmed={ok}/{len(results)}")


if __name__ == "__main__":
    main()
