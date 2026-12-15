import os
import json
import time
import re
from database import get_connection, release_connection
from logger import log, info, warn, success

def cleanup_orphaned_images(retention_hours=72, base_dir=None):
    """
    清理未在数据库中被引用的废弃图片。
    默认保留 retention_hours 小时内的图片以策安全。
    """
    if base_dir is None:
        base_dir = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        
    uploads_dir = os.path.join(base_dir, "public", "uploads")
    if not os.path.exists(uploads_dir):
        warn(f"Uploads 目录不存在: {uploads_dir}")
        return {"deleted": 0, "freed_bytes": 0}

    # 获取所有图片文件及其创建时间
    all_files = {}
    current_time = time.time()
    for filename in os.listdir(uploads_dir):
        if not os.path.isfile(os.path.join(uploads_dir, filename)):
            continue
        # 忽略非图片文件 (简单判断扩展名)
        if not filename.lower().endswith(('.png', '.jpg', '.jpeg', '.webp', '.gif')):
            continue
            
        file_path = os.path.join(uploads_dir, filename)
        file_age_hours = (current_time - os.path.getctime(file_path)) / 3600
        all_files[filename] = {
            "path": file_path,
            "age": file_age_hours,
            "size": os.path.getsize(file_path)
        }

    info(f"扫描到 {len(all_files)} 个本地图片文件。")

    if not all_files:
        return {"deleted": 0, "freed_bytes": 0}

    # 提取数据库中所有的图片引用
    referenced_images = set()
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # 1. articles 表
            cur.execute("SELECT cover_image, content, translations FROM articles")
            for row in cur.fetchall():
                cover, content, translations = row
                if cover:
                    referenced_images.add(os.path.basename(cover))
                # 从 content 提取
                if content:
                    urls = re.findall(r'src=["\']/uploads/([^"\']+)["\']', content)
                    referenced_images.update(urls)
                # 从 translations 提取
                if translations:
                    if isinstance(translations, str):
                        try:
                            translations = json.loads(translations)
                        except:
                            translations = {}
                    for lang, data in translations.items():
                        html = data.get("html_content", "")
                        if html:
                            urls = re.findall(r'src=["\']/uploads/([^"\']+)["\']', html)
                            referenced_images.update(urls)
            
            # 2. scraped_news 表
            cur.execute("SELECT cover_image, extra_images, html_content FROM scraped_news")
            for row in cur.fetchall():
                cover, extras, html = row
                if cover:
                    referenced_images.add(os.path.basename(cover))
                if extras:
                    if isinstance(extras, str):
                        try:
                            extras = json.loads(extras)
                        except:
                            extras = []
                    for e in extras:
                        referenced_images.add(os.path.basename(e))
                if html:
                    urls = re.findall(r'src=["\']/uploads/([^"\']+)["\']', html)
                    referenced_images.update(urls)
                    
            # 3. anime_series 表
            cur.execute("SELECT cover_image FROM anime_series WHERE cover_image IS NOT NULL")
            for row in cur.fetchall():
                cover = row[0]
                if cover:
                    referenced_images.add(os.path.basename(cover))

    except Exception as e:
        warn(f"读取数据库图片引用时出错: {e}")
        return {"deleted": 0, "freed_bytes": 0}
    finally:
        release_connection(conn)

    info(f"在数据库中发现 {len(referenced_images)} 个被引用的图片。")

    # 对比找出可以删除的图片
    deleted_count = 0
    freed_bytes = 0
    
    for filename, file_info in all_files.items():
        if filename not in referenced_images:
            if file_info["age"] > retention_hours:
                try:
                    os.remove(file_info["path"])
                    deleted_count += 1
                    freed_bytes += file_info["size"]
                    # debug(f"删除废弃图片: {filename}")
                except Exception as e:
                    warn(f"无法删除图片 {filename}: {e}")
            else:
                # debug(f"跳过新生成的未引用图片: {filename}")
                pass

    freed_mb = freed_bytes / (1024 * 1024)
    success(f"清理完成！共删除 {deleted_count} 张废弃图片，释放 {freed_mb:.2f} MB 空间。")
    
    return {
        "deleted": deleted_count,
        "freed_bytes": freed_bytes,
        "freed_mb": round(freed_mb, 2)
    }

if __name__ == "__main__":
    # 手动测试时使用 0 小时
    cleanup_orphaned_images(retention_hours=0)
