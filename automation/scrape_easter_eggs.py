"""
Active Web Crawler for Anime Easter Eggs and Hidden Details.
Targets long-tail SEO queries by searching for episode-specific deep dives.
"""
import os
import re
import sys
import io
import time
import random
import uuid
import psycopg2
import requests
from bs4 import BeautifulSoup
from datetime import datetime
from duckduckgo_search import DDGS
from dotenv import load_dotenv

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')

load_dotenv()

import logger as L
from database import get_connection, release_connection

# Re-use helpers from scrape_news
from scrape_news import get_requests_session, safe_get, safe_delay, download_and_save_image, extract_article_images, search_web_image_matrix

def slugify(text):
    text = text.lower()
    text = re.sub(r'[^a-z0-9]+', '-', text)
    text = re.sub(r'(^-|-$)+', '', text)
    return text

def get_top_anime(limit=5):
    """Retrieve top trending or currently airing anime to use as search seeds."""
    conn = get_connection()
    animes = []
    try:
        with conn.cursor() as cur:
            # We want popular shows that people are talking about right now
            cur.execute("""
                SELECT title 
                FROM anime_series 
                WHERE status ILIKE '%airing%' OR status ILIKE '%放送中%' OR score > 8.0
                ORDER BY score DESC NULLS LAST 
                LIMIT %s
            """, (limit,))
            rows = cur.fetchall()
            animes = [r[0] for r in rows]
    except Exception as e:
        L.error(f"Failed to fetch top anime: {e}")
        # Fallback list if DB query fails
        animes = ["Jujutsu Kaisen", "Frieren", "Demon Slayer", "Attack on Titan"]
    finally:
        release_connection(conn)
    return animes

def scrape_easter_eggs():
    """Actively search for and scrape easter egg articles."""
    L.section("主动抓取: 动漫彩蛋与隐藏细节 (Easter Eggs)")
    
    animes = get_top_anime(limit=8)
    L.info(f"选取了 {len(animes)} 部高分/热播番剧作为种子: {', '.join(animes)}")
    
    conn = None
    scraped_items = []
    
    try:
        conn = get_connection()
        cur = conn.cursor()
        session = get_requests_session()
        proxies = {"http": None, "https": None}
        
        for anime in animes:
            query = f'"{anime}" anime (episode easter eggs OR hidden details OR ending explained)'
            L.info(f"正在全网检索: {query}")
            
            try:
                safe_delay()
                ddgs = DDGS()
                results = list(ddgs.text(query, region='wt-wt', safesearch='moderate', max_results=3))
                
                for r in results:
                    title = r.get('title', '')
                    link = r.get('href', '')
                    snippet = r.get('body', '')
                    
                    if not title or not link:
                        continue
                        
                    # Skip some standard database sites that don't have deep articles
                    if any(domain in link for domain in ['myanimelist.net', 'anilist.co', 'imdb.com', 'wikipedia.org']):
                        continue
                        
                    slug = slugify(title)
                    
                    # Deduplication
                    cur.execute("SELECT 1 FROM scraped_news WHERE slug = %s", (slug,))
                    if cur.fetchone():
                        continue
                    cur.execute("SELECT 1 FROM articles WHERE slug = %s", (slug,))
                    if cur.fetchone():
                        continue
                        
                    L.info(f"[新彩蛋文章] {title[:60]}")
                    
                    # Scrape full article content
                    article_res = safe_get(session, link, proxies=proxies, timeout=15, verify=False)
                    if article_res.status_code != 200:
                        continue
                        
                    article_soup = BeautifulSoup(article_res.text, 'html.parser')
                    
                    # Extract text content
                    containers = article_soup.select('article, main, .post-content, .entry-content, .article-content, [itemprop="articleBody"]')
                    main_area = containers[0] if containers else article_soup
                    
                    for junk in main_area.select('aside, nav, footer, header, .comments, #comments, .sidebar, .related, .share, [class*="comment"]'):
                        junk.decompose()
                        
                    paragraphs = main_area.find_all('p')
                    text_content = '\\n'.join([
                        p.get_text(strip=True) for p in paragraphs
                        if len(p.get_text(strip=True)) > 20
                    ])
                    
                    if len(text_content) < 500:
                        L.debug("  -> 正文太短，可能不是优质长篇分析，跳过。")
                        continue
                        
                    # Extract cover image
                    cover_image = ""
                    og_img = article_soup.find("meta", property="og:image")
                    if og_img and og_img.get("content"):
                        cover_image = og_img["content"]
                        
                    local_cover_path = ""
                    if cover_image:
                        local_cover_path = download_and_save_image(cover_image, slug, session)
                        
                    if not local_cover_path:
                        # Fallback to web search
                        matrix_imgs = search_web_image_matrix(title, session, max_results=1)
                        if matrix_imgs:
                            local_cover_path = download_and_save_image(matrix_imgs[0], slug, session)
                            
                    if not local_cover_path:
                        L.warn(f"  [拦截] 无有效封面图，丢弃文章: {title[:50]}")
                        continue
                        
                    cover_image = local_cover_path
                    
                    # Extract extra images
                    extra_images = extract_article_images(article_soup, cover_image, title, slug, session, max_extra=2)
                    
                    # Clean html content
                    for tag in article_soup(['script', 'iframe', 'style']):
                        tag.decompose()
                    full_content = str(article_soup)
                    
                    keywords = [w for w in title.split() if len(w) > 3][:5]
                    category = "彩蛋解析"
                    date = datetime.now().isoformat()
                    author = "EasterEgg Hunter"
                    
                    cur.execute("""
                        INSERT INTO scraped_news
                        (slug, title, link, date, author, category, cover_image,
                         extra_images, html_content, text_content, keywords)
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    """, (slug, title, link, date, author, category,
                          cover_image, extra_images, full_content, text_content, keywords))
                    conn.commit()
                    
                    scraped_items.append({"title": title, "slug": slug})
                    L.success(f"✓ 彩蛋入库成功: {title[:50]}")
                    L.db_log("SUCCESS", "EasterEggScraper", f"抓取到彩蛋解析: {title}", {
                        "slug": slug, "anime": anime
                    })
                    
            except Exception as search_err:
                L.warn(f"搜索 {anime} 失败: {search_err}")
                
        L.section("主动彩蛋抓取完成")
        L.success(f"共新增彩蛋文章 {len(scraped_items)} 篇")
        cur.close()
        return scraped_items
        
    except Exception as e:
        L.error(f"彩蛋抓取全局错误: {e}")
        return scraped_items
    finally:
        if conn is not None:
            release_connection(conn)

if __name__ == "__main__":
    items = scrape_easter_eggs()
    if items:
        L.info(f"测试运行完成，共提取 {len(items)} 条彩蛋。")
