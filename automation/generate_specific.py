import asyncio
import os
from dotenv import load_dotenv
load_dotenv()
import logger as L
from database import get_connection, release_connection
from feature_flags import agentic_seo_enabled
from publisher import process_candidate
from source_catalog import StoredCandidate
from editorial_discovery import _ELIGIBLE

def get_item_by_title_keyword(keyword):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT id, slug, title, link, date, author, category,
                       cover_image, html_content, text_content, keywords,operational_metadata
                FROM scraped_news
                WHERE {_ELIGIBLE} AND title ILIKE %s
                LIMIT 1
            """, (f'%{keyword}%',))
            row = cur.fetchone()
            if not row: return None
            return StoredCandidate({
                "id": row[0], "slug": row[1], "title": row[2],
                "link": row[3], "date": row[4], "author": row[5],
                "category": row[6], "cover_image": row[7],
                "html_content": row[8], "text_content": row[9], "keywords": row[10],
                "operational_metadata": row[11] or {},
            })
    finally:
        release_connection(conn)

def get_item_by_category(cat):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(f"""
                SELECT id, slug, title, link, date, author, category,
                       cover_image, html_content, text_content, keywords,operational_metadata
                FROM scraped_news
                WHERE {_ELIGIBLE} AND category = %s
                LIMIT 1
            """, (cat,))
            row = cur.fetchone()
            if not row: return None
            return StoredCandidate({
                "id": row[0], "slug": row[1], "title": row[2],
                "link": row[3], "date": row[4], "author": row[5],
                "category": row[6], "cover_image": row[7],
                "html_content": row[8], "text_content": row[9], "keywords": row[10],
                "operational_metadata": row[11] or {},
            })
    finally:
        release_connection(conn)

async def generate_and_publish(item, force_cat):
    if not agentic_seo_enabled():
        L.warn("Agentic SEO disabled; no generation or database side effects.")
        return None
    L.info(f"Generating: {item['title']} as {force_cat}")
    saved = await process_candidate(item, forced_category=force_cat)
    if saved and saved.get("status") == "published":
        L.success(f"Published: {saved.get('title', item['title'])}")
    elif saved:
        L.info(f"Saved draft: {saved.get('title', item['title'])}")
    return saved

async def main():
    if not agentic_seo_enabled():
        L.warn("Agentic SEO disabled; no candidate lookup or side effects.")
        return []
    # 1. Ranking
    item1 = get_item_by_title_keyword("Ranking")
    if item1:
        await generate_and_publish(item1, "排行榜")
    else:
        L.warn("No Ranking items found")
        
    # 2. Industry News
    item2 = get_item_by_category("Industry")
    if item2:
        await generate_and_publish(item2, "行业动态")
    else:
        L.warn("No Industry items found")

if __name__ == "__main__":
    if agentic_seo_enabled():
        import editorial_runtime
        editorial_runtime.activate()
    asyncio.run(main())
