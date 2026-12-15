import psycopg2
import json

conn = psycopg2.connect(dbname='anime_seo', user='postgres', password='123', host='localhost')
cur = conn.cursor()
cur.execute("SELECT level, message, details FROM system_logs WHERE module='Scraper' ORDER BY created_at DESC LIMIT 20;")
for row in cur.fetchall():
    print(row)
