import os
import sys

# Add current directory to path so we can import database
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from database import get_connection, release_connection

conn = get_connection()
try:
    with conn.cursor() as cur:
        # Update articles table
        cur.execute("UPDATE articles SET author = 'AnimePulse' WHERE author = 'AI 自动化小编'")
        articles_updated = cur.rowcount
        
        conn.commit()
        print(f"Updated {articles_updated} articles.")
finally:
    release_connection(conn)
