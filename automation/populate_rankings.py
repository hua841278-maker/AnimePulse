import os
import sys
import json
from database import get_connection, release_connection

dummy_articles = [
    {
        "slug": "top-10-anime-spring-2026",
        "title": "2026年春季新番最终热度排行 Top 10！神作预定？",
        "content": "<p class='lead'>春季档即将结束，霸权争夺战终于落下帷幕！来看看本季最受瞩目的十部动漫吧！</p><h2>1. 霸权之王</h2><p>本作凭借着极其精良的制作和出色的剧情拿下了第一。</p>",
        "excerpt": "春季档即将结束，霸权争夺战终于落下帷幕！来看看本季最受瞩目的十部动漫吧！",
        "category": "排行榜",
        "status": "published",
        "author": "AnimePulse",
        "cover_image": "https://images.unsplash.com/photo-1541562232579-512a21360020?q=80&w=800&auto=format&fit=crop",
        "date": "2026-05-28",
        "read_time": 5,
        "meta_description": "2026年春季新番最终热度排行 Top 10！",
        "translations": json.dumps({
            "en": {"title": "Top 10 Spring Anime 2026", "html_content": "<p class='lead'>Spring 2026 Anime Rankings</p>"},
            "ja": {"title": "2026年春アニメランキングトップ10", "html_content": "<p class='lead'>春アニメランキング</p>"},
            "ko": {"title": "2026년 봄 애니메이션 랭킹 TOP 10", "html_content": "<p class='lead'>봄 애니메이션 랭킹</p>"},
            "zh": {"title": "2026年春季新番最终热度排行 Top 10！神作预定？", "html_content": "<p class='lead'>春季档即将结束，霸权争夺战终于落下帷幕！来看看本季最受瞩目的十部动漫吧！</p>"}
        })
    },
    {
        "slug": "best-isekai-anime-of-all-time",
        "title": "史上最强异世界动漫排行榜！穿越迷必看",
        "content": "<p class='lead'>异世界题材层出不穷，但哪些才是真正的经典？本文为你盘点十部不可错过的异世界神作。</p><h2>异世界天花板</h2><p>从剧情到世界观都无可挑剔。</p>",
        "excerpt": "异世界题材层出不穷，但哪些才是真正的经典？本文为你盘点十部不可错过的异世界神作。",
        "category": "排行榜",
        "status": "published",
        "author": "AnimePulse",
        "cover_image": "https://images.unsplash.com/photo-1580477659154-081498bae3c4?q=80&w=800&auto=format&fit=crop",
        "date": "2026-05-27",
        "read_time": 6,
        "meta_description": "史上最强异世界动漫排行榜！穿越迷必看",
        "translations": json.dumps({
            "en": {"title": "Best Isekai Anime of All Time", "html_content": "<p class='lead'>Best Isekai Rankings</p>"},
            "ja": {"title": "歴代最強異世界アニメランキング", "html_content": "<p class='lead'>異世界アニメランキング</p>"},
            "ko": {"title": "역대 최고 이세계 애니메이션 랭킹", "html_content": "<p class='lead'>이세계 랭킹</p>"},
            "zh": {"title": "史上最强异世界动漫排行榜！穿越迷必看", "html_content": "<p class='lead'>异世界题材层出不穷，但哪些才是真正的经典？本文为你盘点十部不可错过的异世界神作。</p>"}
        })
    },
    {
        "slug": "top-shounen-anime-battles",
        "title": "燃烧经费！动漫史上最燃的热血战斗场面 TOP 5",
        "content": "<p class='lead'>每一帧都在燃烧经费！这五场战斗绝对让你热血沸腾，反复观看无数遍！</p><h2>极致的动作演出</h2><p>让人目瞪口呆的分镜与作画。</p>",
        "excerpt": "每一帧都在燃烧经费！这五场战斗绝对让你热血沸腾，反复观看无数遍！",
        "category": "排行榜",
        "status": "published",
        "author": "AnimePulse",
        "cover_image": "https://images.unsplash.com/photo-1612438214708-f428a707dd4e?q=80&w=800&auto=format&fit=crop",
        "date": "2026-05-26",
        "read_time": 4,
        "meta_description": "动漫史上最燃的热血战斗场面 TOP 5",
        "translations": json.dumps({
            "en": {"title": "Top 5 Shounen Anime Battles", "html_content": "<p class='lead'>Top Anime Battles</p>"},
            "ja": {"title": "アニメ史上最も熱いバトルシーンTOP5", "html_content": "<p class='lead'>熱血バトルランキング</p>"},
            "ko": {"title": "애니메이션 역사상 가장 뜨거운 배틀 장면 TOP 5", "html_content": "<p class='lead'>배틀 랭킹</p>"},
            "zh": {"title": "燃烧经费！动漫史上最燃的热血战斗场面 TOP 5", "html_content": "<p class='lead'>每一帧都在燃烧经费！这五场战斗绝对让你热血沸腾，反复观看无数遍！</p>"}
        })
    },
    {
        "slug": "best-romance-anime-2025",
        "title": "甜到掉牙！年度最佳恋爱番排行榜推荐",
        "content": "<p class='lead'>想谈恋爱了？这几部恋爱番绝对让你姨母笑不停！</p><h2>甜度爆表</h2><p>全程高甜无刀，放心食用。</p>",
        "excerpt": "想谈恋爱了？这几部恋爱番绝对让你姨母笑不停！",
        "category": "排行榜",
        "status": "published",
        "author": "AnimePulse",
        "cover_image": "https://images.unsplash.com/photo-1518621736915-f3b1c41bfd00?q=80&w=800&auto=format&fit=crop",
        "date": "2026-05-25",
        "read_time": 3,
        "meta_description": "年度最佳恋爱番排行榜推荐",
        "translations": json.dumps({
            "en": {"title": "Best Romance Anime", "html_content": "<p class='lead'>Romance Rankings</p>"},
            "ja": {"title": "おすすめ恋愛アニメランキング", "html_content": "<p class='lead'>恋愛アニメランキング</p>"},
            "ko": {"title": "최고의 로맨스 애니메이션 랭킹", "html_content": "<p class='lead'>로맨스 랭킹</p>"},
            "zh": {"title": "甜到掉牙！年度最佳恋爱番排行榜推荐", "html_content": "<p class='lead'>想谈恋爱了？这几部恋爱番绝对让你姨母笑不停！</p>"}
        })
    }
]

def populate():
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            for a in dummy_articles:
                cur.execute('''
                    INSERT INTO articles (slug, title, content, excerpt, category, status, author, cover_image, date, read_time, meta_description, translations)
                    VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                    ON CONFLICT (slug) DO NOTHING
                ''', (
                    a['slug'], a['title'], a['content'], a['excerpt'], a['category'], a['status'],
                    a['author'], a['cover_image'], a['date'], a['read_time'], a['meta_description'], a['translations']
                ))
            conn.commit()
            print("Successfully inserted dummy ranking articles!")
    except Exception as e:
        print(f"Error: {e}")
    finally:
        release_connection(conn)

if __name__ == "__main__":
    populate()
