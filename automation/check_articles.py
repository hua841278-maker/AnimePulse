import sys
import os
sys.path.append(os.path.dirname(os.path.abspath(__file__)))
from database import get_connection, release_connection

conn = get_connection()
cur = conn.cursor()
cur.execute("SELECT slug, title, status, cover_image FROM articles ORDER BY id DESC LIMIT 10")
rows = cur.fetchall()
for r in rows:
    print(r)
release_connection(conn)
