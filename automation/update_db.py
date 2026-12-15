import sqlite3
import os

db_path = os.path.join(os.path.dirname(__file__), 'seo_data.db')
conn = sqlite3.connect(db_path)
cursor = conn.cursor()

# Update articles table
cursor.execute("UPDATE articles SET author = 'AnimePulse' WHERE author = 'AI 自动化小编'")
articles_updated = cursor.rowcount

# Update drafts table just in case there are drafts with this author
cursor.execute("UPDATE drafts SET author = 'AnimePulse' WHERE author = 'AI 自动化小编'")
drafts_updated = cursor.rowcount

conn.commit()
print(f"Updated {articles_updated} articles and {drafts_updated} drafts.")
conn.close()
