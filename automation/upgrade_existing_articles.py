import asyncio
import os
import json
from dotenv import load_dotenv
load_dotenv()

import logger as L
from database import get_connection, release_connection
from generator import AIGenerator

def get_articles_without_translations():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT slug, title, excerpt, content 
                FROM articles 
                WHERE translations IS NULL OR translations::text = '{}'::text
                ORDER BY created_at DESC
            """)
            rows = cur.fetchall()
            return [{"slug": r[0], "title": r[1], "excerpt": r[2], "content": r[3]} for r in rows]
    finally:
        release_connection(conn)

def update_article_translations(slug, translations):
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE articles 
                SET translations = %s
                WHERE slug = %s
            """, (json.dumps(translations, ensure_ascii=False), slug))
            conn.commit()
    finally:
        release_connection(conn)

async def process_article(gen: AIGenerator, article):
    L.info(f"Translating article: {article['title']}")
    
    prompt = f"""
    你是一个专业的动漫新闻多语言翻译器。
    请将以下中文文章翻译为 英文(en)、日文(ja)、韩文(ko)，并输出为严格的 JSON 格式。
    注意：必须保留原来的中文(zh)内容作为基准，只补充另外三种语言的翻译。保留原文的 Markdown 排版。

    【输入原文】
    标题: {article['title']}
    摘要: {article['excerpt']}
    正文: 
    {article['content']}

    【输出要求】
    务必返回一个纯 JSON 对象，格式严格如下：
    {{
      "zh": {{"title": "原文标题", "excerpt": "原文摘要", "content": "原文正文"}},
      "en": {{"title": "英文标题", "excerpt": "英文摘要", "content": "英文正文"}},
      "ja": {{"title": "日文标题", "excerpt": "日文摘要", "content": "日文正文"}},
      "ko": {{"title": "韩文标题", "excerpt": "韩文摘要", "content": "韩文正文"}}
    }}
    直接输出合法的 JSON 文本，不要在前后加 markdown codeblock (如 ```json) !
    """
    
    max_retries = 3
    for attempt in range(max_retries):
        try:
            resp = await gen._call_text_model(prompt)
            # 清理可能的代码块包裹
            resp = resp.strip()
            if resp.startswith("```json"):
                resp = resp[7:]
            elif resp.startswith("```"):
                resp = resp[3:]
            if resp.endswith("```"):
                resp = resp[:-3]
            
            translations = json.loads(resp.strip())
            
            # 校验包含四种语言
            if all(k in translations for k in ['zh', 'en', 'ja', 'ko']):
                update_article_translations(article['slug'], translations)
                L.success(f"Successfully upgraded: {article['title']}")
                return
            else:
                L.warn("JSON missing required language keys. Retrying...")
                
        except json.JSONDecodeError as e:
            L.warn(f"JSON 解析失败 ({attempt+1}/{max_retries}): {e}")
        except Exception as e:
            L.error(f"翻译生成失败 ({attempt+1}/{max_retries}): {e}")
            
    L.error(f"Failed to upgrade article: {article['title']} after {max_retries} attempts.")

async def main():
    L.section("🚀 开始批量改造存量文章（生成多语言）")
    articles = get_articles_without_translations()
    L.info(f"找到 {len(articles)} 篇需要改造的文章。")
    
    if not articles:
        L.info("所有文章均已完成多语言改造！")
        return
        
    gen = AIGenerator()
    for i, art in enumerate(articles):
        L.info(f"--- 进度: {i+1}/{len(articles)} ---")
        await process_article(gen, art)
        # 等待以避免触发 API 速率限制
        await asyncio.sleep(2)
        
    L.success("批量改造完成！")

if __name__ == "__main__":
    asyncio.run(main())
