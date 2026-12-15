"""
Scrapes latest anime news from various RSS feeds.
Returns a list of dictionaries containing raw article data, intended for the AI Generator pipeline.
"""
import os
import re
import sys
import io
import uuid
import feedparser
import psycopg2
import requests
from urllib.parse import urlparse
from bs4 import BeautifulSoup
from dotenv import load_dotenv

from database import get_connection, release_connection
from image_quality import is_usable_image
import random
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

load_dotenv()

import logger as L

import logger as L
import time
from fake_useragent import UserAgent

try:
    ua = UserAgent()
except Exception as e:
    L.warn(f"Failed to load fake_useragent, falling back: {e}")
    ua = None

def get_random_ua():
    if ua:
        try:
            return ua.random
        except:
            pass
    return "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/114.0.0.0 Safari/537.36"

def safe_delay():
    delay = random.uniform(2.0, 5.0)
    L.debug(f"  [安全机制] 随机休眠 {delay:.2f} 秒防封锁...")
    time.sleep(delay)

def safe_get(session, url, **kwargs):
    """每次请求动态生成 User-Agent 并强制随机延时防封锁"""
    safe_delay()
    headers = kwargs.pop('headers', {})
    headers['User-Agent'] = get_random_ua()
    return session.get(url, headers=headers, **kwargs)

def get_requests_session():
    """Returns a requests Session with retry logic and random User-Agent."""
    session = requests.Session()
    retry = Retry(
        total=3,
        read=3,
        connect=3,
        backoff_factor=1,
        status_forcelist=[429, 500, 502, 503, 504]
    )
    adapter = HTTPAdapter(max_retries=retry)
    session.mount('http://', adapter)
    session.mount('https://', adapter)
    session.headers.update({
        'Accept': 'text/html,application/xhtml+xml,application/xml;q=0.9,image/webp,*/*;q=0.8',
        'Accept-Language': 'en-US,en;q=0.5'
    })
    return session

def download_and_save_image(image_url, slug, session=None):
    """Downloads an external image and saves it to the local public/uploads directory."""
    if not image_url or not image_url.startswith('http'):
        return ''
    try:
        ext = '.jpg'
        parsed_url = urlparse(image_url)
        if '.' in parsed_url.path:
            possible_ext = '.' + parsed_url.path.split('.')[-1].lower()
            if possible_ext in ['.jpg', '.jpeg', '.png', '.webp', '.gif']:
                ext = possible_ext

        base_dir   = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        upload_dir = os.path.join(base_dir, 'public', 'uploads')
        os.makedirs(upload_dir, exist_ok=True)

        filename = f"{slug}-{uuid.uuid4().hex[:8]}{ext}"
        filepath = os.path.join(upload_dir, filename)

        if not session:
            session = get_requests_session()
            
        session.headers.update({'Referer': 'https://www.google.com/'})
        res = safe_get(session, image_url, stream=True, timeout=15, verify=False, proxies={'http': None, 'https': None})
        if res.status_code == 200:
            content_type = res.headers.get('Content-Type', '')
            if 'text/html' in content_type.lower():
                L.warn(f"图片下载失败(返回了HTML防盗链页面): {image_url[:60]}")
                return ''
            with open(filepath, 'wb') as f:
                for chunk in res.iter_content(1024):
                    f.write(chunk)
                    
            if not is_usable_image(filepath):
                L.warn(f"图片下载失败(文件太小、破损或黑屏失败图): {image_url[:60]}")
                os.remove(filepath)
                return ''
                
            log_msg = f"⬇  封面图/插图已下载: /uploads/{filename}"
            L.info(log_msg)
            L.db_log("INFO", "Scraper", "下载文章图片成功", {"image_url": f"/uploads/{filename}", "slug": slug})
            return f"/uploads/{filename}"
        else:
            L.warn(f"封面图下载失败，HTTP {res.status_code}: {image_url[:60]}")
            return ''
    except Exception as e:
        L.warn(f"封面图下载异常: {e}")
        return ''


def extract_article_images(article_soup, cover_url, title, slug, session, max_extra=2):
    """
    双路并行提取文章内插图，与封面图同级优先：
      路线 A：从文章正文 HTML 中过滤高清大图（含 data-src 懒加载兼容）
      路线 B：DuckDuckGo 图片搜索补充
    两路候选合并去重后下载，返回本地路径列表（最多 max_extra 张）。
    """
    SKIP_KEYWORDS = ['gravatar', '1x1', 'icon', 'logo', 'avatar', 'ad', 'banner',
                     'pixel', 'spinner', 'loading', 'placeholder', 'emoji']

    # ── 路线 A：正文 img 筛选 ──────────────────────────────────
    candidates_a = []
    # 优先在语义化容器内查找
    containers = (article_soup.select('article, main, [class*="content"], [class*="entry"], [class*="post"]')
                  or [article_soup])
    seen_srcs = set()
    for container in containers:
        for img in container.find_all('img'):
            # 同时检查 src 和 data-src（懒加载）
            src = img.get('src', '') or img.get('data-src', '') or img.get('data-lazy-src', '')
            if not src or src.startswith('data:'):
                continue
            src = src.strip()
            if src in seen_srcs:
                continue
            seen_srcs.add(src)

            # 跳过封面图
            if cover_url and src == cover_url:
                continue

            # 过滤无效图（关键字黑名单）
            src_lower = src.lower()
            if any(kw in src_lower for kw in SKIP_KEYWORDS):
                continue

            # 过滤明确小图（width/height 属性 < 300）
            try:
                w = int(img.get('width', 0))
                h = int(img.get('height', 0))
                if (w > 0 and w < 300) or (h > 0 and h < 150):
                    continue
            except (ValueError, TypeError):
                pass

            if src.startswith('http'):
                candidates_a.append(src)

    L.debug(f"  [IMG路线A] 正文图候选 {len(candidates_a)} 张")

    # ── 路线 B：网络矩阵图片搜索 (DDG -> Bing -> 360) ───────────
    candidates_b = []
    try:
        candidates_b = search_web_image_matrix(title, session, max_results=5)
        L.debug(f"  [IMG路线B] 矩阵搜图候选 {len(candidates_b)} 张")
    except Exception as e:
        L.warn(f"  [IMG路线B] 矩阵搜图失败: {e}")

    # ── 合并去重下载 ─────────────────────────────────────────────
    # A 优先排前，B 补充；跳过与封面相同的 URL
    all_candidates = []
    seen_merge = {cover_url} if cover_url else set()
    for url in (candidates_a + candidates_b):
        if url and url not in seen_merge:
            seen_merge.add(url)
            all_candidates.append(url)

    extra_images = []
    for img_url in all_candidates:
        if len(extra_images) >= max_extra:
            break
        local_path = download_and_save_image(img_url, f"{slug}-extra{len(extra_images)+1}", session)
        if local_path:
            L.info(f"  [IMG内插图] 已下载内插图 {len(extra_images)+1}: {local_path}")
            extra_images.append(local_path)

    L.info(f"  [IMG内插图] 共获取 {len(extra_images)}/{max_extra} 张内插图")
    return extra_images

def search_web_image_matrix(title, session, max_results=1):
    """使用四大引擎矩阵搜索高清原图 (DDG -> Bing -> 360 -> Baidu)"""
    stopwords = r'\b(the|a|an|is|are|was|were|in|of|to|and|for|with|on|at|by|from|as|gets|new|tv|reveals|season|episode|manga|anime|series)\b'
    topic_clean = re.sub(stopwords, '', title.lower())
    topic_clean = re.sub(r'\s+', ' ', topic_clean).strip()[:50]
    query = f"{topic_clean} anime wallpaper"
    
    candidates = []

    # 1. DuckDuckGo
    try:
        safe_delay()
        from duckduckgo_search import DDGS
        L.debug(f"  [矩阵搜图] 尝试 DuckDuckGo: {query}")
        with DDGS() as ddgs:
            results = list(ddgs.images(
                keywords=query,
                region="wt-wt",
                safesearch="off",
                size="Wallpaper" if max_results == 1 else "Large",
                max_results=max_results,
            ))
        candidates.extend([r.get('image') for r in results if r.get('image', '').startswith('http')])
        if len(candidates) >= max_results:
            return candidates[:max_results]
    except Exception as e:
        L.warn(f"  [矩阵搜图] DuckDuckGo 失败: {e}")

    # 2. Bing
    try:
        import urllib.parse
        import json
        from bs4 import BeautifulSoup
        L.debug(f"  [矩阵搜图] 尝试 Bing: {query}")
        url = f"https://www.bing.com/images/search?q={urllib.parse.quote(query)}&qft=+filterui:imagesize-large"
        res = safe_get(session, url, timeout=10)
        soup = BeautifulSoup(res.text, "html.parser")
        for a in soup.find_all("a", class_="iusc"):
            m = a.get("m")
            if m:
                data = json.loads(m)
                if data.get("murl") and data.get("murl").startswith("http"):
                    candidates.append(data.get("murl"))
                    if len(candidates) >= max_results:
                        return candidates[:max_results]
    except Exception as e:
        L.warn(f"  [矩阵搜图] Bing 失败: {e}")

    # 3. 360
    try:
        import urllib.parse
        L.debug(f"  [矩阵搜图] 尝试 360图片: {query}")
        url = f"https://image.so.com/j?q={urllib.parse.quote(query)}&src=srp&sn=0&pn={max_results}"
        res = safe_get(session, url, timeout=10)
        data = res.json()
        for item in data.get("list", []):
            if item.get("img") and item.get("img").startswith("http"):
                candidates.append(item.get("img"))
                if len(candidates) >= max_results:
                    return candidates[:max_results]
    except Exception as e:
        L.warn(f"  [矩阵搜图] 360图片 失败: {e}")

    # 4. Baidu (Fallback regex)
    try:
        import urllib.parse
        import re
        L.debug(f"  [矩阵搜图] 尝试 百度图片: {query}")
        url = f"https://image.baidu.com/search/index?tn=baiduimage&word={urllib.parse.quote(query)}"
        res = safe_get(session, url, timeout=10)
        matches = re.findall(r'"thumbURL":"(https?[^"]+)"', res.text)
        for m in matches:
            candidates.append(m.replace('\\/', '/'))
            if len(candidates) >= max_results:
                return candidates[:max_results]
    except Exception as e:
        L.warn(f"  [矩阵搜图] 百度图片 失败: {e}")

    return candidates[:max_results]

# RSS 数据源
FEEDS = [
    {"name": "Crunchyroll News",   "url": "https://www.crunchyroll.com/news/rss"},
    {"name": "AnimeGeek",          "url": "https://www.animegeek.com/feed/"},
    {"name": "Anime News Network", "url": "https://www.animenewsnetwork.com/all/rss.xml"},
    {"name": "MyAnimeList News",   "url": "https://myanimelist.net/rss/news.xml"},
    {"name": "Anime Corner",       "url": "https://animecorner.me/feed/"},
    {"name": "CBR Anime",          "url": "https://www.cbr.com/feed/category/anime/"},
    {"name": "ComicBook Anime",    "url": "https://comicbook.com/anime/feed/"},
    {"name": "Siliconera Anime",   "url": "https://www.siliconera.com/category/anime/feed/"},
]

def get_db_connection():
    return get_connection()


def slugify(text):
    text = text.lower()
    text = re.sub(r'[^a-z0-9]+', '-', text)
    text = re.sub(r'(^-|-$)+', '', text)
    return text


def auto_classify(title_text):
    t = title_text.lower()
    if any(k in t for k in ['figure', 'figuarts', 's.h.figuarts', 'shf', 'merch', 'merchandise',
                              'collectible', 'pre-order', 'preorder', 'price', 'usd', 'dollar',
                              '手办', '周边', '模型', '预购', '定价', '售价', '美元', '日元']):
        return '新闻资讯'
    if any(k in t for k in ['easter egg', 'hidden detail', '彩蛋', '细节', '考究', '伏笔', 'easter eggs']):
        return '彩蛋解析'
    if any(k in t for k in ['season', 'episode', 'premiere', 'trailer', 'pv', 'teaser',
                              'debuts', 'cast', 'reveals', '2nd season', '3rd season',
                              'new series', 'simulcast', 'airs']):
        return '新番速报'
    if any(k in t for k in ['manga', 'chapter', 'volume', 'serialization', 'one shot',
                              'hiatus', 'webcomic', 'webtoon', 'comic']):
        return '漫画资讯'
    if any(k in t for k in ['live action', 'live-action', 'film', 'movie', 'box office', 'theatrical']):
        return '影视情报'
    if any(k in t for k in ['game', 'dlc', 'collab', 'collaboration', 'gacha', 'mobile game']):
        return '游戏资讯'
    if any(k in t for k in ['ranking', 'top 10', 'best', 'worst', 'most popular', 'chart']):
        return '排行榜'
    if any(k in t for k in ['award', 'studio', 'director', 'producer', 'wins',
                              'voice actor', 'industry', 'company']):
        return '行业动态'
    return '新闻资讯'


def scrape_all_news():
    """Rediscover feed leads; verified article reads belong to the shared processor."""
    from editorial_discovery import store_lead
    from source_catalog import entry_slug
    scraped_items = []
    session = get_requests_session()
    for source in FEEDS:
        try:
            response = safe_get(session, source['url'], timeout=20)
            if response.status_code != 200: continue
            for entry in feedparser.parse(response.content).entries:
                raw = entry.get('summary', '') or entry.get('description', '')
                soup = BeautifulSoup(raw, 'html.parser')
                image = soup.find('img', src=True)
                lead = dict(title=entry.get('title',''),link=entry.get('link',''),
                    date=entry.get('updated') or entry.get('published') or '',
                    category=auto_classify(entry.get('title','')),
                    text_content=soup.get_text(' ',strip=True)[:2000],
                    cover_image=image['src'] if image else '')
                if store_lead(lead, source['name']):
                    scraped_items.append(dict(title=lead['title'],slug=entry_slug(lead['link'])))
        except Exception as exc:
            L.warn(f"Feed discovery unavailable ({source['name']}): {type(exc).__name__}")
    return scraped_items


if __name__ == "__main__":
    items = scrape_all_news()
    if items:
        L.info(f"测试运行完成，共提取 {len(items)} 条。首条: {items[0]['title']}")
