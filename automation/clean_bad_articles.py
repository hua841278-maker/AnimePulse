import os
import sys
import sqlite3
import psycopg2

sys.path.append(os.path.dirname(os.path.abspath(__file__)))
import logger as L
from database import get_connection, release_connection

def clean_bad_articles():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            # 查找在 excerpt 或 content 中包含常见报错特征或未解析 json 的文章
            query = """
                UPDATE articles
                SET status = 'draft', updated_at = CURRENT_TIMESTAMP
                WHERE status = 'published'
                  AND (
                      excerpt LIKE '%AI 生成失败%' OR
                      excerpt LIKE '%429%' OR
                      excerpt LIKE '%Client Error%' OR
                      excerpt LIKE '%Too Many Requests%' OR
                      excerpt LIKE '%{ "slug":%' OR
                      excerpt LIKE '%{"slug":%' OR
                      content LIKE '%AI 生成失败%' OR
                      content LIKE '%429 Client Error%'
                  )
                RETURNING slug, title;
            """
            cur.execute(query)
            updated_rows = cur.fetchall()
            conn.commit()

            if updated_rows:
                L.warn(f"🚀 清理完毕！共下架 {len(updated_rows)} 篇已发布的垃圾/报错文章 (转入草稿箱)")
                for row in updated_rows:
                    L.info(f"   -> 下架: {row[0]} | {row[1][:40]}")
            else:
                L.success("✅ 扫描完毕！没有发现在前端展示的脏文章。")
    except Exception as e:
        L.error(f"清理脚本执行失败: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

if __name__ == "__main__":
    L.section("开始清理前端展示的垃圾/报错文章")
    clean_bad_articles()
