import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from database import get_connection, release_connection

conn = get_connection()
conn.autocommit = True
cur = conn.cursor()

# Get the latest 5 slugs
cur.execute("SELECT slug FROM scraped_news ORDER BY id DESC LIMIT 5")
slugs = [row[0] for row in cur.fetchall()]

if slugs:
    for slug in slugs:
        cur.execute("DELETE FROM scraped_news WHERE slug = %s", (slug,))
        cur.execute("DELETE FROM articles WHERE slug = %s", (slug,))
    print(f"Deleted {len(slugs)} articles to force rescrape.")
else:
    print("No articles found.")
