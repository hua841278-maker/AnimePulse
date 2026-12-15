"""
Tier 1 Fast Crawler (High-Frequency News Monitor)
Scrapes breaking news from top anime portals and official YouTube channels.
Target frequency: Every 30 minutes.
"""
import os
import sys
import io
import uuid
import time
import random
import feedparser
from datetime import datetime
from bs4 import BeautifulSoup

from database import get_connection, release_connection
import logger as L
from scrape_news import get_requests_session, safe_get

TIER1_SOURCES = [
    # Top News Portals
    {'url': 'https://www.animenewsnetwork.com/news/rss.xml', 'category': '新番速报'},
    {'url': 'https://www.crunchyroll.com/news/rss', 'category': '新番速报'},
    {'url': 'https://myanimelist.net/rss/news.xml', 'category': '新番速报'},
    {'url': 'https://animecorner.me/feed/', 'category': '新番速报'},
    {'url': 'https://www.siliconera.com/category/anime/feed/', 'category': '行业动态'},
    {'url': 'https://comicbook.com/anime/feed/', 'category': '新闻资讯'},
    # Official YouTube Channels
    {'url': 'https://www.youtube.com/feeds/videos.xml?channel_id=UC6P2i4T4MEuvFjK5xXq-xog', 'category': '新番速报'}, # TOHO animation
    {'url': 'https://www.youtube.com/feeds/videos.xml?channel_id=UCZnbjsZPaUIfN43B7Zg2kDQ', 'category': '新番速报'}, # Aniplex
]

BREAKING_KEYWORDS = ["announced", "season", "premiere", "trailer", "pv", "cast", "release date", "teaser"]

def is_breaking_news(title: str) -> bool:
    title_lower = title.lower()
    for kw in BREAKING_KEYWORDS:
        if kw in title_lower:
            return True
    return False

def scrape_tier1():
    """Fast-feed leads use the same normalized rediscovery and body-version rules."""
    from editorial_discovery import store_lead
    session = get_requests_session()
    new_count = 0
    for source in TIER1_SOURCES:
        try:
            response = safe_get(session, source['url'], timeout=15)
            for entry in feedparser.parse(response.content).entries[:5]:
                title = entry.get('title','')
                if not is_breaking_news(title): continue
                soup = BeautifulSoup(entry.get('summary','') or entry.get('description',''),'html.parser')
                media = entry.get('media_thumbnail') or []
                image = soup.find('img',src=True)
                lead = dict(title=title,link=entry.get('link',''),
                    date=entry.get('updated') or entry.get('published') or '',
                    category=source['category'],text_content=soup.get_text(' ',strip=True)[:2000],
                    cover_image=media[0].get('url','') if media else (image['src'] if image else ''))
                if store_lead(lead, source['url']): new_count += 1
        except Exception as exc:
            L.warn(f"Tier1 discovery unavailable: {type(exc).__name__}")
    return new_count

if __name__ == '__main__':
    scrape_tier1()
