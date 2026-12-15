"""
fix_missing_images.py
---------------------
为数据库中封面图缺失或使用外链的文章，
用 SiliconFlow Kolors 等模型重新生成封面图并写回数据库。

用法：
    python automation/fix_missing_images.py                # 处理 cover_image 为空的文章
    python automation/fix_missing_images.py --mode empty   # 同上
    python automation/fix_missing_images.py --mode external # 处理用外链图（非 /uploads/）的文章
    python automation/fix_missing_images.py --limit 10     # 只处理前 N 篇
    python automation/fix_missing_images.py --dry-run      # 只列出，不生成
"""
import sys
import os
import asyncio
import argparse
import time
from typing import Optional

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv
load_dotenv()

from database import get_connection
from generator import AIGenerator
import logger as L


def fetch_articles(mode: str = "empty", limit: Optional[int] = None):
    """
    mode='empty'    → cover_image 为 NULL 或空字符串
    mode='external' → cover_image 不以 /uploads/ 开头（外链）
    """
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            if mode == "external":
                sql = """
                    SELECT slug, title, cover_image
                    FROM   articles
                    WHERE  status = 'published'
                      AND  cover_image IS NOT NULL
                      AND  TRIM(cover_image) <> ''
                      AND  cover_image NOT LIKE '/uploads/%'
                    ORDER BY created_at DESC
                """
            else:
                sql = """
                    SELECT slug, title, cover_image
                    FROM   articles
                    WHERE  status = 'published'
                      AND  (cover_image IS NULL OR TRIM(cover_image) = '')
                    ORDER BY created_at DESC
                """
            if limit:
                sql += f" LIMIT {limit}"
            cur.execute(sql)
            rows = cur.fetchall()
            return [{"slug": r[0], "title": r[1], "cover_image": r[2] or ""} for r in rows]
    finally:
        conn.close()


def update_cover_image(slug: str, image_path: str):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE articles SET cover_image = %s, updated_at = NOW() WHERE slug = %s",
                (image_path, slug)
            )
            conn.commit()
    finally:
        conn.close()


async def run(mode="empty", limit=None, dry_run=False, interval=8):
    articles = fetch_articles(mode, limit)

    if not articles:
        L.success("所有已发布文章均已有封面图，无需处理。")
        return

    mode_label = "外链图（将用 AI 重新生图）" if mode == "external" else "无封面图"
    L.section(f"封面图修复任务（{mode_label}）")
    L.info(f"共发现 {len(articles)} 篇文章需要处理")
    for a in articles:
        img_preview = (a["cover_image"] or "")[:60]
        L.debug(f"  [{a['slug'][:30]}] {a['title'][:45]}")
        if img_preview:
            L.debug(f"    旧图: {img_preview}")

    if dry_run:
        L.warn("--dry-run 模式，仅列出，不执行生图。")
        return

    gen = AIGenerator()
    if not gen.settings.get("image_api_key"):
        L.error("未配置图像模型 API Key，请先在后台 AI 设置页面填写 SiliconFlow API Key。")
        return

    L.info(f"开始生图（模型: {gen.settings['image_model']}，间隔: {interval}秒）")

    ok = fail = 0
    for i, art in enumerate(articles, 1):
        slug    = art["slug"]
        title   = art["title"]
        old_img = art["cover_image"]

        L.info(f"[{i}/{len(articles)}] 《{title[:55]}》")

        # 自动重试：遇到 429 时指数退避
        for attempt in range(1, 4):
            try:
                image_path = await gen._call_image_model(
                    article_title=title,
                    existing_image_url=old_img,
                    slug=slug
                )
                if image_path:
                    update_cover_image(slug, image_path)
                    L.success(f"  ✓ 封面已更新: {image_path}")
                    ok += 1
                else:
                    L.warn(f"  生成失败（返回空），保留原图")
                    fail += 1
                break  # 成功则跳出重试
            except Exception as e:
                err_str = str(e)
                if "429" in err_str and attempt < 3:
                    wait = interval * (2 ** attempt)   # 指数退避: interval*2, interval*4
                    L.warn(f"  429 限速，第 {attempt} 次重试，等待 {wait}秒...")
                    await asyncio.sleep(wait)
                else:
                    L.error(f"  异常（第 {attempt} 次）: {err_str[:80]}")
                    fail += 1
                    break

        # 每篇间隔，避免连续触发限速
        await asyncio.sleep(interval)

    L.section("封面图一键生成完毕")
    L.success(f"成功: {ok}  |  失败/跳过: {fail}  |  总计: {len(articles)}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="批量为文章重新生成 AI 封面图")
    parser.add_argument("--mode",     choices=["empty", "external"], default="empty",
                        help="empty=无封面, external=外链封面用AI替换(默认empty)")
    parser.add_argument("--limit",    type=int, default=None,  help="最多处理 N 篇")
    parser.add_argument("--interval", type=int, default=8,     help="每张图间隔秒数（默认8，防限速）")
    parser.add_argument("--dry-run",  action="store_true",     help="只列出，不执行")
    args = parser.parse_args()

    asyncio.run(run(mode=args.mode, limit=args.limit, dry_run=args.dry_run, interval=args.interval))
