"""
fix_missing_translations.py
------------------------------------------------------
对数据库中缺少英文(en)翻译，或 en.excerpt 缺失的文章，
自动补全 en 翻译。

直接复用 AIGenerator._call_text_model()，
确保 API key、base_url、timeout、proxy 配置与主流程完全一致。

运行: ./venv/bin/python automation/fix_missing_translations.py
"""
import sys, os, re, json, asyncio
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
os.chdir('/var/www/anime_seo')
from dotenv import load_dotenv
load_dotenv()

from database import get_connection, release_connection
from generator import AIGenerator
import logger as L


def extract_json(raw: str) -> dict:
    match = re.search(r"\{[\s\S]*\}", (raw or "").strip())
    if not match:
        raise ValueError(f"No JSON found in response: {raw[:200]}")
    return json.loads(match.group(0))


async def fix_article(slug: str, zh_title: str, zh_content: str, zh_meta: str,
                      existing_trans: dict, gen: AIGenerator) -> dict:
    """返回补全后的 translations dict"""
    trans = dict(existing_trans or {})

    # 补全 zh 的 excerpt / title / meta_description
    if "zh" not in trans:
        trans["zh"] = {}
    if not trans["zh"].get("title"):
        trans["zh"]["title"] = zh_title
    if not trans["zh"].get("meta_description"):
        trans["zh"]["meta_description"] = zh_meta or zh_title[:120]
    if not trans["zh"].get("excerpt"):
        trans["zh"]["excerpt"] = zh_meta or zh_title[:120]

    en = trans.get("en", {})
    needs_en = (
        not en.get("title") or
        not en.get("html_content") or
        (not en.get("excerpt") and not en.get("meta_description"))
    )

    if needs_en:
        L.info(f"  [{slug}] 调用 AIGenerator 补全英文翻译...")
        zh_html_short = (zh_content or "")[:6000] or zh_meta

        system = (
            "You are an expert anime content translator. "
            "Translate the given Chinese anime article into natural English. "
            "Return ONLY a single valid JSON object with this exact shape:\n"
            '{"title":"...","meta_description":"...","excerpt":"...","html_content":"..."}\n'
            "Preserve safe HTML tags (h2, p, ul, li, strong, em, figure, img). "
            "Do NOT add facts not in the original. "
            "meta_description and excerpt: 100-160 chars each."
        )
        prompt = json.dumps({
            "zh_title": zh_title,
            "zh_meta":  zh_meta,
            "zh_html":  zh_html_short,
        }, ensure_ascii=False)

        # 直接用 AIGenerator._call_text_model —— 与主流程完全相同的调用路径
        flash_model = gen.settings.get("text_flash_model", "deepseek-ai/DeepSeek-V4-Flash")
        raw = await gen._call_text_model(
            prompt=prompt,
            system_override=system,
            model_override=flash_model,
        )

        data = extract_json(raw)
        trans["en"] = {
            "title":            data.get("title", "") or zh_title,
            "meta_description": data.get("meta_description", "") or data.get("excerpt", ""),
            "excerpt":          data.get("excerpt", "") or data.get("meta_description", ""),
            "html_content":     data.get("html_content", "") or zh_content,
        }
        L.info(f"  [{slug}] ✅ 英文标题: {trans['en']['title'][:50]}")
    else:
        # en 已有正文，只补 excerpt
        if not trans["en"].get("excerpt"):
            trans["en"]["excerpt"] = (trans["en"].get("meta_description", "") or "")[:160]
            L.info(f"  [{slug}] 仅补全 en.excerpt")

    return trans


async def main():
    gen = AIGenerator()   # 读取数据库里的 AI 设置（api_key、base_url、model 等）
    conn = get_connection()
    cur = conn.cursor()

    cur.execute("""
        SELECT slug, title, content, meta_description, translations
        FROM articles
        WHERE status = 'published'
          AND (
            translations IS NULL
            OR translations = '{}'::jsonb
            OR translations->'en' IS NULL
            OR (
              translations->'en'->>'excerpt' IS NULL
              AND translations->'en'->>'meta_description' IS NULL
            )
          )
        ORDER BY created_at DESC
    """)
    rows = cur.fetchall()
    L.info(f"需要修复的文章数: {len(rows)}")

    fixed = 0
    for slug, title, content, meta, trans in rows:
        L.info(f"\n处理: [{slug}] {(title or '')[:40]}")
        try:
            new_trans = await fix_article(
                slug=slug,
                zh_title=title or "",
                zh_content=content or "",
                zh_meta=meta or "",
                existing_trans=trans or {},
                gen=gen,
            )
            cur.execute(
                "UPDATE articles SET translations = %s WHERE slug = %s",
                (json.dumps(new_trans, ensure_ascii=False), slug)
            )
            conn.commit()
            fixed += 1
            L.info(f"  [{slug}] ✅ 已更新数据库")
        except Exception as e:
            L.error(f"  [{slug}] 处理失败: {e}")
            conn.rollback()

    cur.close()
    release_connection(conn)
    L.info(f"\n完成！成功修复 {fixed}/{len(rows)} 篇文章的翻译。")

if __name__ == "__main__":
    asyncio.run(main())
