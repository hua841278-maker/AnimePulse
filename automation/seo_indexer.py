import os
import json
import uuid
import requests
import asyncio
import re
from urllib.parse import quote, urlsplit, urlunsplit

import logger as L
from article_locale_policy import article_locale_state
from feature_flags import enabled

# Bypass local system proxies that might cause connection errors
os.environ['HTTP_PROXY'] = ''
os.environ['HTTPS_PROXY'] = ''
os.environ['http_proxy'] = ''
os.environ['https_proxy'] = ''

# Configuration
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PUBLIC_DIR = os.path.join(BASE_DIR, "public")

# We use the same host logic as api_server.py
SITE_URL = os.environ.get("SITE_URL", "https://example.com")
HOST = SITE_URL.replace("https://", "").replace("http://", "").split("/")[0]
SUPPORTED_LANGS = ("en", "zh", "ja", "ko")
DEFAULT_ARTICLE_LANG = "en"

def _clean_slug(slug: str) -> str:
    text = str(slug or "").strip().strip("/")
    if "/post/" in text:
        text = text.rsplit("/post/", 1)[-1]
    return text.split("?", 1)[0].split("#", 1)[0].strip("/")


def article_url_for_slug(slug: str, lang: str = DEFAULT_ARTICLE_LANG) -> str:
    """Return the final indexable article URL, never the legacy /post redirect."""
    safe_lang = lang if lang in SUPPORTED_LANGS else DEFAULT_ARTICLE_LANG
    safe_slug = quote(_clean_slug(slug), safe="")
    return f"{SITE_URL}/{safe_lang}/post/{safe_slug}"


def article_urls_for_slug(slug: str, langs=None) -> list[str]:
    selected_langs = tuple(langs or SUPPORTED_LANGS)
    return [article_url_for_slug(slug, lang) for lang in selected_langs if lang in SUPPORTED_LANGS]


def primary_article_url(slug: str) -> str:
    return article_url_for_slug(slug, DEFAULT_ARTICLE_LANG)


def canonicalize_indexable_url(url: str) -> str:
    """Normalize public article URLs before search-engine submission.

    Search engines report legacy /post/<slug> URLs as redirects and will not
    index them. Keep 301 redirects for users, but never submit those URLs.
    """
    raw = str(url or "").strip()
    if not raw:
        return raw

    parts = urlsplit(raw)
    site_parts = urlsplit(SITE_URL)
    if parts.netloc and parts.netloc != site_parts.netloc:
        return raw

    path = parts.path or ""
    if path.startswith("/post/"):
        slug = path[len("/post/") :]
        path = f"/{DEFAULT_ARTICLE_LANG}/post/{quote(_clean_slug(slug), safe='')}"
    elif re_match := re.match(r"^/([a-z]{2})/post/(.+)$", path):
        lang, slug = re_match.groups()
        safe_lang = lang if lang in SUPPORTED_LANGS else DEFAULT_ARTICLE_LANG
        path = f"/{safe_lang}/post/{quote(_clean_slug(slug), safe='')}"
    else:
        return raw

    scheme = parts.scheme or site_parts.scheme or "https"
    netloc = parts.netloc or site_parts.netloc
    return urlunsplit((scheme, netloc, path, parts.query, ""))

def _get_or_create_indexnow_key():
    """Generates a random key for IndexNow if it doesn't exist."""
    configured = os.getenv('INDEXNOW_KEY', '').strip()
    if configured:
        return configured
    key_file_path = os.path.join(BASE_DIR, ".indexnow_key")
    if os.path.exists(key_file_path):
        with open(key_file_path, "r", encoding="utf-8") as f:
            return f.read().strip()
    
    # Generate a new 32-character hex key
    new_key = uuid.uuid4().hex
    with open(key_file_path, "w", encoding="utf-8") as f:
        f.write(new_key)
    
    # Also write it to the public directory so search engines can verify it
    # Must be hosted at https://host/[key].txt
    os.makedirs(PUBLIC_DIR, exist_ok=True)
    public_txt_path = os.path.join(PUBLIC_DIR, f"{new_key}.txt")
    with open(public_txt_path, "w", encoding="utf-8") as f:
        f.write(new_key)

    return new_key

def notify_bing_indexnow(url: str):
    """Submits the URL to IndexNow (Bing & Yandex)."""
    if not enabled("INDEXNOW_ENABLED"):
        L.info("[IndexNow] 跳过推送，INDEXNOW_ENABLED 未开启")
        return False
    try:
        url = canonicalize_indexable_url(url)
        key = _get_or_create_indexnow_key()
        endpoint = "https://api.indexnow.org/indexnow"
        
        payload = {
            "host": HOST,
            "key": key,
            "keyLocation": f"{SITE_URL}/{key}.txt",
            "urlList": [url]
        }
        
        import time
        max_retries = 3
        for attempt in range(max_retries):
            try:
                response = requests.post(
                    endpoint,
                    json=payload,
                    headers={"Content-Type": "application/json; charset=utf-8"},
                    timeout=10,
                    proxies={"http": None, "https": None}
                )

                if response.status_code in (200, 202):
                    L.success(f"[IndexNow] 已成功推送: {url}")
                    return True
                else:
                    L.warn(f"[IndexNow] 推送失败 ({response.status_code}): {response.text}")
                    return False
            except Exception as e:
                L.warn(f"[IndexNow] 第 {attempt + 1} 次尝试异常: {e}")
                if attempt < max_retries - 1:
                    time.sleep(2)
        L.error(f"[IndexNow] 推送彻底失败: {url}")
        return False
    except Exception as e:
        L.error(f"[IndexNow] 意外错误: {e}")
        return False


def notify_baidu_push(url: str) -> bool:
    """提交 URL 到百度主动推送 API。
    需要在 .env 配置 BAIDU_PUSH_TOKEN（百度搜索资源平台获取）。
    """
    from dotenv import load_dotenv
    load_dotenv(override=True)
    token = os.environ.get("BAIDU_PUSH_TOKEN", "")
    if not token:
        L.info("[Baidu Push] 跳过，未配置 BAIDU_PUSH_TOKEN")
        return False
    try:
        endpoint = f"http://data.zz.baidu.com/urls?site={SITE_URL}&token={token}"
        response = requests.post(
            endpoint,
            data=url,
            headers={"Content-Type": "text/plain"},
            timeout=10,
            proxies={"http": None, "https": None}
        )
        if response.status_code == 200:
            result = response.json()
            L.success(f"[Baidu Push] 已成功推送: {url} | 返回: {result}")
            return True
        else:
            L.warn(f"[Baidu Push] 推送失败 ({response.status_code}): {response.text}")
            return False
    except Exception as e:
        L.error(f"[Baidu Push] 推送异常: {e}")
        return False

def _notify_search_engines_sync(article):
    """Synchronous worker to notify all search engines."""
    if isinstance(article, str):
        article = {"slug": article, "indexableLangs": [DEFAULT_ARTICLE_LANG]}
    slug = article.get("slug")
    if not slug:
        return False
    locale_state = article_locale_state(article)
    indexable_langs = article.get("indexableLangs")
    if not isinstance(indexable_langs, list):
        indexable_langs = locale_state["indexableLangs"]
    urls = article_urls_for_slug(slug, indexable_langs)
    if not urls:
        L.info(f"[Indexing] 跳过 {slug}，没有可索引语言")
        return False
    if not enabled("INDEXNOW_ENABLED"):
        L.info("[IndexNow] 跳过推送，INDEXNOW_ENABLED 未开启")
        return False

    # IndexNow accepts batch — send all lang variants at once
    try:
        key = _get_or_create_indexnow_key()
        payload = {
            "host": HOST,
            "key": key,
            "keyLocation": f"{SITE_URL}/{key}.txt",
            "urlList": urls
        }
        resp = requests.post(
            "https://api.indexnow.org/indexnow",
            json=payload,
            headers={"Content-Type": "application/json; charset=utf-8"},
            timeout=10,
            proxies={"http": None, "https": None}
        )
        if resp.status_code in (200, 202):
            L.success(f"[IndexNow] 批量推送 {len(urls)} 个 URL")
        else:
            L.warn(f"[IndexNow] 失败 {resp.status_code}: {resp.text[:100]}")
    except Exception as e:
        L.error(f"[IndexNow] 异常: {e}")
        return False
    return True

def notify_search_engines(article: dict, background_tasks=None, *, wait=False):
    """
    Unified entrypoint to trigger search engine indexing.
    Can be run in a BackgroundTask (FastAPI) or asyncio thread (Publisher).
    """
    if wait:
        _notify_search_engines_sync(article)
    elif background_tasks:
        background_tasks.add_task(_notify_search_engines_sync, article)
    else:
        # If no background task manager is provided, run it in a new thread
        # so it doesn't block the caller.
        import threading
        t = threading.Thread(target=_notify_search_engines_sync, args=(article,), daemon=True)
        t.start()

if __name__ == "__main__":
    # For quick testing
    import sys
    test_slug = sys.argv[1] if len(sys.argv) > 1 else "test-article"
    print(f"Testing manual push for: {SITE_URL}/en/post/{test_slug}")
    _notify_search_engines_sync({"slug": test_slug, "indexableLangs": ["en"]})
