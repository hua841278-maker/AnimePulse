from bs4 import BeautifulSoup
import requests
import feedparser
FEED_URL = "https://www.animegeek.com/feed/"


def scrape_anime_geek():
    print(f"正在从 {FEED_URL} 获取 AnimeGeek RSS Feed...")
    #这里的requests.get()返回的是一个response对象
    headers = {
        "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/58.0.3029.110 Safari/537.3"
    }
    proxies  = {
        "https":"",
        "http":"",
    }
    res = requests.get(FEED_URL,headers=headers,proxies=proxies )
    res.raise_for_status()
    #res.content是rss内容
    print(res)
    feed = feedparser.parse(res.content)
    print(feed)    
    print(f"一共有{len(feed.entries)}个项目")
    return feed
if __name__ == "__main__":
    feed = scrape_anime_geek()
    # print(feed)
