import sys, os
sys.path.insert(0, 'automation')
from dotenv import load_dotenv; load_dotenv()
from database import get_connection

conn = get_connection()
cur = conn.cursor()

cur.execute("""
  SELECT
    COUNT(*) FILTER (WHERE cover_image IS NULL OR TRIM(cover_image) = '') as empty_img,
    COUNT(*) FILTER (WHERE cover_image NOT LIKE '/uploads/%'
                     AND cover_image IS NOT NULL AND TRIM(cover_image) != '') as external_img,
    COUNT(*) FILTER (WHERE cover_image LIKE '/uploads/%') as local_img,
    COUNT(*) as total
  FROM articles
  WHERE status = 'published'
""")
r = cur.fetchone()
print(f"完全无图 (empty):    {r[0]} 篇")
print(f"外链图 (external):   {r[1]} 篇")
print(f"本地图 (local):      {r[2]} 篇")
print(f"总计 (total):        {r[3]} 篇")

cur.close(); conn.close()
