"""
Scrape latest anime streaming info from Jikan (MyAnimeList) API 
and store it directly in our Supabase DB.
Requirements: pip install requests psycopg2-binary python-dotenv 
"""
import os
import sys
import io

sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
import time
import requests
import psycopg2
import json
from dotenv import load_dotenv

load_dotenv()

def get_db_connection():
    db_url = os.environ.get("DATABASE_URL")
    if not db_url:
        raise ValueError("DATABASE_URL not found in environment.")
    return psycopg2.connect(db_url, connect_timeout=30)

def init_db(conn):
    with conn.cursor() as cur:
        cur.execute("""
            CREATE TABLE IF NOT EXISTS anime_series (
                id SERIAL PRIMARY KEY,
                mal_id INTEGER UNIQUE NOT NULL,
                title TEXT NOT NULL,
                synopsis TEXT,
                cover_image TEXT,
                score DECIMAL,
                status VARCHAR(50),
                episodes INTEGER,
                streaming_links JSONB DEFAULT '[]',
                trailer_url TEXT,
                type VARCHAR(50),
                genres TEXT[],
                created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                updated_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
            );
        """)
    conn.commit()

def scrape_anime_streaming_links():
    print(f"📺 Fetching anime from multiple categories via Jikan API...")
    
    conn = None
    try:
        conn = get_db_connection()
        print('🛠 Creating anime_series table on Supabase (if not exists)...')
        init_db(conn)
        
        proxies = {"http": "", "https": ""}
        
        # Multiple API endpoints to get a comprehensive collection
        api_sources = [
            ('https://api.jikan.moe/v4/top/anime?filter=airing&limit=25&page=1', '当季热播 (第1页)'),
            ('https://api.jikan.moe/v4/top/anime?filter=airing&limit=25&page=2', '当季热播 (第2页)'),
            ('https://api.jikan.moe/v4/top/anime?filter=upcoming&limit=25&page=1', '即将上映 (第1页)'),
            ('https://api.jikan.moe/v4/top/anime?filter=bypopularity&limit=25&page=1', '最受欢迎 (第1页)'),
            ('https://api.jikan.moe/v4/top/anime?filter=bypopularity&limit=25&page=2', '最受欢迎 (第2页)'),
            ('https://api.jikan.moe/v4/top/anime?type=tv&limit=25&page=1', '最高评分TV (第1页)'),
            ('https://api.jikan.moe/v4/top/anime?type=tv&limit=25&page=2', '最高评分TV (第2页)'),
            ('https://api.jikan.moe/v4/top/anime?type=movie&limit=25&page=1', '最高评分剧场版 (第1页)'),
            ('https://api.jikan.moe/v4/top/anime?type=movie&limit=25&page=2', '最高评分剧场版 (第2页)'),
            ('https://api.jikan.moe/v4/top/anime?type=movie&limit=25&page=3', '最高评分剧场版 (第3页)'),
            ('https://api.jikan.moe/v4/top/anime?type=movie&bypopularity&limit=25&page=1', '最受欢迎剧场版 (第1页)'),
            ('https://api.jikan.moe/v4/top/anime?type=movie&bypopularity&limit=25&page=2', '最受欢迎剧场版 (第2页)'),
            ('https://api.jikan.moe/v4/top/anime?type=movie&bypopularity&limit=25&page=3', '最受欢迎剧场版 (第3页)'),
        ]
        
        all_anime = []
        seen_ids = set()
        
        for url, label in api_sources:
            print(f"\n📡 Fetching: {label}...")
            try:
                time.sleep(1)  # Respect Jikan rate limit (3 req/sec)
                response = requests.get(url, proxies=proxies, timeout=15)
                response.raise_for_status()
                data = response.json().get('data', [])
                new_count = 0
                for anime in data:
                    mal_id = anime.get('mal_id')
                    if mal_id not in seen_ids:
                        seen_ids.add(mal_id)
                        all_anime.append(anime)
                        new_count += 1
                print(f"   ✅ Got {len(data)} results, {new_count} new unique anime")
            except Exception as e:
                print(f"   ⚠️ Failed to fetch {label}: {e}")
        
        print(f"\n📊 Total unique anime collected: {len(all_anime)}")
        
        inserted_count = 0
        cur = conn.cursor()
        
        for anime in all_anime:
            mal_id = anime.get('mal_id')
            title = anime.get('title_english') or anime.get('title')
            
            print(f"📥 Processing: {title} (MAL ID: {mal_id})")
            
            cur.execute('SELECT 1 FROM anime_series WHERE mal_id = %s', (mal_id,))
            if cur.fetchone() is None:
                streaming_links = []
                try:
                    time.sleep(0.5) # Be polite to the Jikan API
                    stream_res = requests.get(f'https://api.jikan.moe/v4/anime/{mal_id}/streaming', proxies=proxies)
                    stream_res.raise_for_status()
                    for link in stream_res.json().get('data', []):
                        streaming_links.append({
                            'name': link.get('name'),
                            'url': link.get('url')
                        })
                except Exception as e:
                    print(f"⚠️ Could not fetch streaming links for {title}: {e}")
                
                synopsis = anime.get('synopsis', '')
                
                cover_image = None
                if anime.get('images') and anime['images'].get('jpg'):
                    cover_image = anime['images']['jpg'].get('large_image_url') or anime['images']['jpg'].get('image_url')
                    
                score = anime.get('score') or 0
                status = anime.get('status', 'Unknown')
                episodes = anime.get('episodes') or 0
                
                trailer_url = None
                if anime.get('trailer'):
                    trailer_url = anime['trailer'].get('embed_url')
                    
                type_ = anime.get('type', 'TV')
                genres = [g.get('name') for g in anime.get('genres', [])]
                
                cur.execute("""
                    INSERT INTO anime_series (
                        mal_id, title, synopsis, cover_image, score, status, episodes, streaming_links, trailer_url, type, genres
                    ) VALUES (
                        %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s
                    ) ON CONFLICT (mal_id) DO UPDATE SET 
                        streaming_links = EXCLUDED.streaming_links,
                        score = EXCLUDED.score,
                        status = EXCLUDED.status,
                        episodes = EXCLUDED.episodes,
                        updated_at = CURRENT_TIMESTAMP
                """, (
                    mal_id, title, synopsis, cover_image, score, status, episodes, 
                    json.dumps(streaming_links), trailer_url, type_, genres
                ))
                
                conn.commit()
                inserted_count += 1
                
        print(f"🎉 Streaming Scraper finished! Inserted/Updated {inserted_count} anime series with official streaming links.")
        
        cur.close()
        
    except Exception as e:
        print(f"❌ Scraper error: {e}")
    finally:
        if conn is not None:
            conn.close()

if __name__ == "__main__":
    scrape_anime_streaming_links()
