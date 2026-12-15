"""Generate real agent-reviewed drafts without publishing side effects."""
import asyncio
import os
import sys

sys.path.append(os.path.dirname(os.path.abspath(__file__)))

from database import get_connection, release_connection
from feature_flags import agentic_seo_enabled
from publisher import process_candidate
from source_catalog import StoredCandidate
from editorial_discovery import _ELIGIBLE


def load_items(limit=5):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                f"""SELECT id, slug, title, link, date, author, category, cover_image,
                          html_content, text_content, keywords,operational_metadata
                   FROM scraped_news
                   WHERE {_ELIGIBLE}
                   ORDER BY created_at DESC
                   LIMIT %s""",
                (limit,),
            )
            rows = cur.fetchall()
            return [
                StoredCandidate({
                    "id": row[0], "slug": row[1], "title": row[2], "link": row[3],
                    "date": row[4], "author": row[5], "category": row[6],
                    "cover_image": row[7], "html_content": row[8],
                    "text_content": row[9], "keywords": row[10],
                    "operational_metadata": row[11] or {},
                })
                for row in rows
            ]
    finally:
        # No connection survives into model/network awaits.
        release_connection(conn)


async def generate_items(items, *, generator_factory=None):
    if not agentic_seo_enabled():
        return []
    saved = []
    for item in items:
        result = await process_candidate(
            item,
            generator_factory=generator_factory,
            force_draft=True,
            mark_processed=False,
        )
        if result:
            saved.append(result)
    return saved


async def main():
    if not agentic_seo_enabled():
        print("Agentic SEO disabled; no database or model side effects.")
        return []
    items = load_items()
    if not items:
        print("No unprocessed scraped items found.")
        return []
    results = await generate_items(items)
    for result in results:
        print(f"Saved draft: {result.get('slug', '')}")
    return results


if __name__ == "__main__":
    if agentic_seo_enabled():
        import editorial_runtime
        editorial_runtime.activate()
    asyncio.run(main())
