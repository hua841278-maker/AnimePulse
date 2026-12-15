import time
import os
import requests
from database import get_connection, release_connection
import logger as L

def fetch_top_airing():
    url = "https://api.jikan.moe/v4/top/anime?filter=airing&limit=10"
    L.info(f"正在从 Jikan API 获取当季最热动漫: {url}")
    
    # Disable proxy temporarily to fix the ProxyError on Windows
    original_no_proxy = os.environ.get('NO_PROXY', '')
    os.environ['NO_PROXY'] = '*'
    
    try:
        # 注意：Jikan API 限制请求频率，使用适当延迟
        time.sleep(1) 
        resp = requests.get(url, timeout=15)
        resp.raise_for_status()
        data = resp.json()
        return data.get("data", [])
    finally:
        os.environ['NO_PROXY'] = original_no_proxy

def update_trailers():
    L.section("开始更新动漫预告片")
    conn = get_connection()
    try:
        anime_list = fetch_top_airing()
        
        with conn.cursor() as cur:
            count = 0
            for item in anime_list:
                mal_id = item.get("mal_id")
                title = item.get("title_english") or item.get("title")
                synopsis = item.get("synopsis", "")
                score = item.get("score")
                status = item.get("status")
                episodes = item.get("episodes")
                type_ = item.get("type")
                
                trailer_url = None
                cover_image = None
                
                trailer_data = item.get("trailer")
                if trailer_data and trailer_data.get("embed_url"):
                    trailer_url = trailer_data.get("embed_url")
                
                images_data = item.get("images", {})
                if "webp" in images_data:
                    cover_image = images_data["webp"].get("large_image_url") or images_data["webp"].get("image_url")
                elif "jpg" in images_data:
                    cover_image = images_data["jpg"].get("large_image_url") or images_data["jpg"].get("image_url")
                
                if trailer_url:
                    L.info(f"保存预告片: {title}")
                    cur.execute("""
                        INSERT INTO anime_series 
                        (mal_id, title, synopsis, cover_image, score, status, episodes, trailer_url, type) 
                        VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
                        ON CONFLICT (mal_id) DO UPDATE SET 
                            trailer_url = EXCLUDED.trailer_url,
                            score = EXCLUDED.score,
                            status = EXCLUDED.status,
                            cover_image = EXCLUDED.cover_image,
                            updated_at = CURRENT_TIMESTAMP
                    """, (
                        mal_id, title, synopsis, cover_image, score, 
                        status, episodes, trailer_url, type_
                    ))
                    count += 1
            
            conn.commit()
            L.section("预告片库更新完成")
            L.info(f"成功更新了 {count} 个最新动漫预告片。")
            
    except Exception as e:
        L.error(f"更新预告片失败: {e}")
        if conn:
            conn.rollback()
    finally:
        release_connection(conn)

if __name__ == "__main__":
    update_trailers()
