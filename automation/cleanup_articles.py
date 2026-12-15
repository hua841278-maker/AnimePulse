import os
import sys
import io
sys.stdout = io.TextIOWrapper(sys.stdout.buffer, encoding='utf-8')
import json
import re
from database import get_connection, release_connection

def clean_html(html_str):
    if not html_str:
        return html_str
    # Remove markdown code blocks if AI accidentally output them
    clean = re.sub(r'```html\n?', '', html_str)
    clean = re.sub(r'```json\n?', '', clean)
    clean = re.sub(r'```\n?', '', clean)
    return clean.strip()

def run_cleanup():
    conn = get_connection()
    stats = {"deleted": 0, "fixed": 0, "total_checked": 0}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT id, slug, title, content, translations FROM articles")
            articles = cur.fetchall()
            
            for row in articles:
                a_id, slug, title, content, translations_str = row
                stats["total_checked"] += 1
                
                needs_delete = False
                needs_update = False
                
                # Check 1: FAILED in title
                if "[FAILED]" in title or "失败" in title:
                    needs_delete = True
                
                # Check 2: Content is too short or empty
                if not content or len(content.strip()) < 50:
                    needs_delete = True
                    
                # Check 3: Markdown tags in content
                if content and ("```" in content):
                    content = clean_html(content)
                    needs_update = True
                    
                # Check 4: Translations missing or broken
                try:
                    # Sometimes translations_str is already a dict if using certain psycopg2 versions, sometimes string
                    if isinstance(translations_str, str):
                        translations = json.loads(translations_str)
                    else:
                        translations = translations_str
                        
                    if not translations or not isinstance(translations, dict):
                        needs_delete = True
                    elif "en" not in translations or "zh" not in translations:
                        needs_delete = True
                    else:
                        # Fix markdown in translations
                        for lang, trans in translations.items():
                            if isinstance(trans, dict) and "html_content" in trans:
                                if "```" in trans["html_content"]:
                                    trans["html_content"] = clean_html(trans["html_content"])
                                    needs_update = True
                                    
                        # Check if any translation is ridiculously short
                        zh_len = len(translations.get("zh", {}).get("html_content", ""))
                        if zh_len < 50:
                            needs_delete = True
                            
                except Exception as e:
                    needs_delete = True

                if needs_delete:
                    print(f"DELETING: {slug} (Title: {title})")
                    cur.execute("DELETE FROM articles WHERE id = %s", (a_id,))
                    stats["deleted"] += 1
                elif needs_update:
                    print(f"FIXING: {slug} (Title: {title})")
                    cur.execute("UPDATE articles SET content = %s, translations = %s WHERE id = %s", 
                                (content, json.dumps(translations), a_id))
                    stats["fixed"] += 1
                    
            conn.commit()
            print("\n--- Cleanup Summary ---")
            print(f"Total Checked: {stats['total_checked']}")
            print(f"Deleted:       {stats['deleted']}")
            print(f"Fixed/Cleaned: {stats['fixed']}")
            
    except Exception as e:
        print(f"Error during cleanup: {e}")
        conn.rollback()
    finally:
        release_connection(conn)

if __name__ == "__main__":
    run_cleanup()
