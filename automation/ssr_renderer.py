"""
SSR (Server-Side Rendering) module for Anime SEO Site.
Injects full HTML content + SEO meta tags into the built index.html
so that search engine crawlers see complete content on first load.

Usage: In production, FastAPI serves built dist/ files and uses these
functions to inject content into the HTML shell for public page routes.
"""
import os
import re
import json
import time
from html import escape as html_escape
from html.parser import HTMLParser
from typing import Optional
from database import get_connection, release_connection
from publisher import load_articles, load_article_summaries, load_indexing_article_summaries, get_article
from article_locale_policy import indexable_article_langs
from section_index_policy import (
    ANIME_ROUTE_LANGS,
    SECTION_CATEGORY_ALIASES,
    filter_section_articles,
    indexable_section_langs,
)

# Path to the built index.html (populated by `npm run build`)
DIST_DIR = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dist")
INDEX_HTML_PATH = os.path.join(DIST_DIR, "index.html")

SITE_URL = os.environ.get("SITE_URL", "https://example.com")
SSR_POST_CACHE_TTL = int(os.environ.get("SSR_POST_CACHE_TTL", "3600"))
SSR_POST_CACHE_MAX = int(os.environ.get("SSR_POST_CACHE_MAX", "256"))
SSR_HOME_CACHE_TTL = int(os.environ.get("SSR_HOME_CACHE_TTL", "300"))
SUPPORTED_LANGS = ("en", "zh", "ja", "ko")
HREFLANGS = {"en": "en", "zh": "zh-CN", "ja": "ja", "ko": "ko"}
OG_LOCALES = {"en": "en_US", "zh": "zh_CN", "ja": "ja_JP", "ko": "ko_KR"}
HTML_LANGS = {"en": "en", "zh": "zh-CN", "ja": "ja", "ko": "ko"}
SSR_SEO_ATTR = 'data-ssr-seo="true"'
MAX_META_TITLE_LENGTH = 68
HOME_SEO = {
    "en": {
        "title": "Verified Anime Release Dates & Watch Guides | AnimePulse",
        "description": (
            "Track anime release dates, streaming platforms, verified sources, episode updates "
            "and practical watch guides with AnimePulse."
        ),
        "h1": "Verified Anime Release Dates & Watch Guides",
        "latest": "Latest anime release updates",
    },
    "zh": {
        "title": "动漫播出时间与观看指南｜AnimePulse",
        "description": (
            "通过 AnimePulse 查询动漫播出时间、播放平台、集数更新和来源核验信息，"
            "获得清晰可靠的追番与观看指南。"
        ),
        "h1": "可核验的动漫播出与观看指南",
        "latest": "最新动漫播出更新",
    },
    "ja": {
        "title": "検証済みアニメ放送日と視聴ガイド｜AnimePulse",
        "description": (
            "AnimePulseでは、アニメの放送日、配信プラットフォーム、エピソード更新、"
            "公式発表などの確認済み情報を整理し、地域別の配信状況や次回更新の目安、"
            "見逃しを防ぐ視聴順まで、初めて見る人にもわかりやすい実用的な視聴ガイドとして詳しく紹介します。"
        ),
        "h1": "検証済みアニメ放送日と視聴ガイド",
        "latest": "最新アニメ放送日・配信情報",
    },
    "ko": {
        "title": "검증된 애니 방영일 및 시청 가이드 | AnimePulse",
        "description": (
            "AnimePulse에서는 애니메이션 방영일, 스트리밍 플랫폼, 에피소드 업데이트, "
            "공식 발표 등 검증된 정보를 정리하고, 지역별 시청 가능 여부와 다음 회차 일정을 "
            "확인할 수 있는 실용적인 시청 가이드를 제공합니다."
        ),
        "h1": "검증된 애니 방영일 및 시청 가이드",
        "latest": "최신 애니 방영일 및 스트리밍 업데이트",
    },
}
_ssr_post_cache = {}
_ssr_home_cache = {}
_SENTENCE_END_RE = re.compile(r"[。！？!?\.](?:[”’\"')\]]*)")

_ALLOWED_ARTICLE_TAGS = {
    "p", "br", "h2", "h3", "h4", "ul", "ol", "li", "strong", "em",
    "blockquote", "a", "figure", "figcaption", "img", "section", "nav",
    "div", "span", "time",
}
_VOID_TAGS = {"br", "img"}
_DROP_CONTENT_TAGS = {"script", "style", "iframe", "object", "embed", "form", "svg", "math"}
_GLOBAL_ARTICLE_ATTRS = {"class", "id", "title", "aria-label"}
_TAG_ARTICLE_ATTRS = {
    "a": {"href", "rel"},
    "img": {"src", "alt", "width", "height", "loading", "decoding"},
    "time": {"datetime"},
}


def _sentence_safe_summary(text: str, min_length: int = 50) -> str:
    normalized = re.sub(r"\s+", " ", text or "").strip()
    if not normalized or _SENTENCE_END_RE.search(normalized[-4:]):
        return text

    boundary_end = -1
    for match in _SENTENCE_END_RE.finditer(normalized):
        if match.end() >= min_length:
            boundary_end = match.end()

    return normalized[:boundary_end].strip() if boundary_end > 0 else text


def _repair_dangling_seo_answer_block(html: str) -> str:
    def repl(match):
        open_tag, body, close_tag = match.groups()
        if re.search(r"<[a-z][\s\S]*>", body, flags=re.I):
            return match.group(0)
        return f"{open_tag}{_sentence_safe_summary(body)}{close_tag}"

    return re.sub(
        r'(<section\b[^>]*class=["\'][^"\']*\bseo-answer-block\b[^"\']*["\'][^>]*>[\s\S]*?<p\b[^>]*>)([\s\S]*?)(</p>[\s\S]*?</section>)',
        repl,
        html or "",
        count=1,
        flags=re.I,
    )


def _repair_nested_image_fragments(html: str) -> str:
    return re.sub(
        r'<figure>\s*<img\s+src=(["\'])(<figure\b[\s\S]*?</figure>)\1\s+alt=(["\'])[^"\']*\3\s*>\s*</figure>',
        r"\2",
        html or "",
        flags=re.I,
    )


def _safe_url(value: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if value.lower().startswith(("javascript:", "data:", "vbscript:", "file:")):
        return ""
    if value.startswith(("/", "#", "http://", "https://", "mailto:")):
        return value
    return ""


class _ArticleHTMLSanitizer(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=False)
        self.parts = []
        self.drop_depth = 0

    def handle_starttag(self, tag, attrs):
        tag = tag.lower()
        if tag in _DROP_CONTENT_TAGS:
            self.drop_depth += 1
            return
        if self.drop_depth or tag not in _ALLOWED_ARTICLE_TAGS:
            return
        allowed = _GLOBAL_ARTICLE_ATTRS | _TAG_ARTICLE_ATTRS.get(tag, set())
        clean_attrs = []
        for name, value in attrs:
            name = name.lower()
            if name.startswith("on") or name not in allowed:
                continue
            if name in {"href", "src"}:
                value = _safe_url(value)
                if not value:
                    continue
            clean_attrs.append(f'{name}="{html_escape(str(value or ""), quote=True)}"')
        suffix = (" " + " ".join(clean_attrs)) if clean_attrs else ""
        self.parts.append(f"<{tag}{suffix}>")

    def handle_startendtag(self, tag, attrs):
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag):
        tag = tag.lower()
        if tag in _DROP_CONTENT_TAGS:
            if self.drop_depth:
                self.drop_depth -= 1
            return
        if not self.drop_depth and tag in _ALLOWED_ARTICLE_TAGS and tag not in _VOID_TAGS:
            self.parts.append(f"</{tag}>")

    def handle_data(self, data):
        if not self.drop_depth:
            self.parts.append(html_escape(data))

    def handle_entityref(self, name):
        if not self.drop_depth:
            self.parts.append(f"&{name};")

    def handle_charref(self, name):
        if not self.drop_depth:
            self.parts.append(f"&#{name};")


def _sanitize_article_html(value: str) -> str:
    sanitizer = _ArticleHTMLSanitizer()
    sanitizer.feed(value or "")
    sanitizer.close()
    return "".join(sanitizer.parts)


def _clean_article_content(value: str) -> str:
    return _sanitize_article_html(
        _repair_dangling_seo_answer_block(_repair_nested_image_fragments(value or ""))
    )


def _initial_single_article_payload(article: dict, title: str, excerpt: str, content: str) -> dict:
    payload = dict(article or {})
    payload["title"] = title
    payload["excerpt"] = excerpt
    payload["content"] = content
    if "html_content" in payload:
        payload["html_content"] = content

    translations = payload.get("translations")
    if isinstance(translations, dict):
        clean_translations = {}
        for lang_code, data in translations.items():
            if not isinstance(data, dict):
                clean_translations[lang_code] = data
                continue
            clean_data = dict(data)
            if "content" in clean_data:
                clean_data["content"] = _clean_article_content(clean_data.get("content", ""))
            if "html_content" in clean_data:
                clean_data["html_content"] = _clean_article_content(clean_data.get("html_content", ""))
            clean_translations[lang_code] = clean_data
        payload["translations"] = clean_translations

    return payload


def _safe_script_json(value) -> str:
    return (
        json.dumps(value, ensure_ascii=False)
        .replace("<", "\\u003c")
        .replace(">", "\\u003e")
        .replace("&", "\\u0026")
        .replace("\u2028", "\\u2028")
        .replace("\u2029", "\\u2029")
    )


def _absolute_url(value: str) -> str:
    if not value:
        return ""
    if value.startswith(("http://", "https://")):
        return value
    if value.startswith("/"):
        return f"{SITE_URL}{value}"
    return f"{SITE_URL}/{value}"


def clear_ssr_cache():
    _ssr_post_cache.clear()
    _ssr_home_cache.clear()


def _get_cached_home(lang):
    cached = _ssr_home_cache.get(lang)
    if not cached:
        return None
    ts, html = cached
    if time.monotonic() - ts > SSR_HOME_CACHE_TTL:
        _ssr_home_cache.pop(lang, None)
        return None
    return html


def _set_cached_home(lang, html):
    _ssr_home_cache[lang] = (time.monotonic(), html)


def _get_cached_post(key):
    cached = _ssr_post_cache.get(key)
    if not cached:
        return None
    ts, html = cached
    if time.monotonic() - ts > SSR_POST_CACHE_TTL:
        _ssr_post_cache.pop(key, None)
        return None
    return html


def _set_cached_post(key, html):
    if len(_ssr_post_cache) >= SSR_POST_CACHE_MAX:
        oldest_key = min(_ssr_post_cache, key=lambda k: _ssr_post_cache[k][0])
        _ssr_post_cache.pop(oldest_key, None)
    _ssr_post_cache[key] = (time.monotonic(), html)


def _template_version():
    try:
        stat = os.stat(INDEX_HTML_PATH)
        return stat.st_mtime_ns, stat.st_size
    except OSError:
        return None


def _get_html_template():
    """Read the built index.html template."""
    try:
        with open(INDEX_HTML_PATH, "r", encoding="utf-8") as f:
            return f.read()
    except FileNotFoundError:
        return None


def _strip_html_tags(html: str) -> str:
    """Remove HTML tags for generating plain text excerpts."""
    return re.sub(r"<[^>]+>", "", html or "").strip()


def _generic_lang_path(url: str) -> str:
    generic = re.sub(r"^/(en|zh|ja|ko)(/|$)", "/", url or "/")
    generic = re.sub(r"/+$", "", generic)
    return generic or "/"


def _build_hreflang_tags(url: str, langs=None, default_lang: str = "en") -> str:
    generic = _generic_lang_path(url)
    suffix = "" if generic == "/" else generic
    selected = tuple(lang for lang in (langs or SUPPORTED_LANGS) if lang in HREFLANGS)
    if not selected:
        return ""
    lines = []
    for lang in selected:
        lines.append(
            f'    <link {SSR_SEO_ATTR} rel="alternate" hreflang="{HREFLANGS[lang]}" href="{SITE_URL}/{lang}{suffix}" />'
        )
    fallback_lang = default_lang if default_lang in selected else selected[0]
    lines.append(
        f'    <link {SSR_SEO_ATTR} rel="alternate" hreflang="x-default" href="{SITE_URL}/{fallback_lang}{suffix}" />'
    )
    return "\n".join(lines) + "\n"


def _strip_template_seo_tags(html: str) -> str:
    """Remove template-level SEO tags before SSR writes the canonical set."""
    meta_pattern = (
        r'\s*<meta\b(?=[^>]*(?:name|property)=["\']'
        r'(?:description|keywords|robots|twitter:[^"\']+|og:[^"\']+)["\'])[^>]*>\s*'
    )
    link_pattern = (
        r'\s*<link\b(?=[^>]*rel=["\'](?:canonical|alternate)["\'])[^>]*>\s*'
    )
    html = re.sub(meta_pattern, "\n", html, flags=re.IGNORECASE)
    html = re.sub(link_pattern, "\n", html, flags=re.IGNORECASE)
    return html


def _normalize_meta_description(description: str, title: str = "", fallback_text: str = "", category: str = "") -> str:
    def clean(value: str) -> str:
        return re.sub(r"\s+", " ", _strip_html_tags(value or "")).strip()

    base = clean(description)
    fallback = clean(fallback_text)
    if re.search(r"[\u4e00-\u9fff]", " ".join([base, title or "", fallback, category or ""])):
        parts = []
        if base:
            parts.append(base)
        if len(base) < 120 and title:
            parts.append(f"本文聚焦{title}。")
        if len(base) < 120 and category:
            parts.append(f"所属栏目：{category}。")
        if len(base) < 120 and fallback:
            parts.append(fallback)
        if not parts:
            parts.append("AnimePulse 提供动漫新闻、预告片更新、排行榜、作品评测和观看指南，帮助粉丝快速了解最新动画企划与行业动态。")
        value = clean(" ".join(parts))
        if len(value) < 120:
            value = clean(value + " 获取动画开播日期、制作阵容、官方视觉图、剧情看点、行业消息和粉丝讨论重点。")
        if len(value) <= 160:
            return value
        snippet = value[:161]
        boundary = max(snippet.rfind(mark) for mark in ("。", "；", "，"))
        if boundary >= 120:
            return snippet[:boundary + 1].strip()
        return value[:159].strip() + "…"

    parts = []
    if base:
        parts.append(base)
    if len(base) < 120 and title:
        parts.append(f"This AnimePulse article covers {title}.")
    if len(base) < 120 and category:
        parts.append(f"Category: {category}.")
    if len(base) < 120 and fallback:
        parts.append(fallback)
    if not parts:
        parts.append(
            "AnimePulse provides anime news, trailer updates, rankings, reviews and viewing guides for fans following the latest industry stories."
        )

    value = clean(" ".join(parts))
    if len(value) < 120:
        value = clean(
            value
            + " Get concise context on anime releases, trailers, production updates, rankings and fan discussion from AnimePulse."
        )
    if len(value) <= 160:
        return value
    snippet = value[:161]
    boundaries = [snippet.rfind(mark) for mark in (". ", "! ", "? ", "。", "！", "？")]
    boundary = max(boundaries)
    if boundary >= 120:
        return snippet[:boundary + 1].strip()
    return value[:159].strip() + "…"


def _normalize_meta_title(title: str, max_length: int = MAX_META_TITLE_LENGTH) -> str:
    clean = re.sub(r"\s+", " ", _strip_html_tags(title or "")).strip()
    if len(clean) <= max_length:
        return clean

    suffix = " | AnimePulse" if clean.endswith(" | AnimePulse") else ""
    body = clean[: -len(suffix)] if suffix else clean
    target = max(24, max_length - len(suffix) - 1)
    snippet = body[: target + 1]
    boundary = max(snippet.rfind(" "), snippet.rfind(" - "), snippet.rfind(": "))
    trimmed = snippet[:boundary].strip() if boundary >= 30 else body[:target].strip()
    return f"{trimmed}…{suffix}"


def _category_seo_meta(category: str, display_title: str, lang: str = "en") -> tuple:
    if lang == "zh":
        zh_copy = {
            "新闻资讯": (
                f"{display_title} - 动漫资讯与专题更新 | AnimePulse",
                "AnimePulse 新闻资讯频道持续追踪动画企划、声优阵容、制作公司、预告片、档期变动、漫画改编、活动发布和行业动态，为动漫粉丝提供清晰可靠的每日资讯摘要与背景说明，并整理播出平台、作品看点和后续更新脉络，方便读者快速判断哪些消息值得继续关注。",
            ),
            "新闻": (
                f"{display_title} - 动漫资讯与专题更新 | AnimePulse",
                "AnimePulse 新闻资讯频道持续追踪动画企划、声优阵容、制作公司、预告片、档期变动、漫画改编、活动发布和行业动态，为动漫粉丝提供清晰可靠的每日资讯摘要与背景说明，并整理播出平台、作品看点和后续更新脉络，方便读者快速判断哪些消息值得继续关注。",
            ),
            "动漫排行榜": (
                f"{display_title} - 人气作品与趋势榜单 | AnimePulse",
                "AnimePulse 排行榜整理热门动画、人气角色、季度新番、粉丝讨论、作品趋势和榜单变化，以清晰排名与背景说明帮助读者发现值得关注的动漫内容，并补充热度来源、讨论焦点、上榜原因和后续观察方向。",
            ),
            "排行榜": (
                f"{display_title} - 人气作品与趋势榜单 | AnimePulse",
                "AnimePulse 排行榜整理热门动画、人气角色、季度新番、粉丝讨论、作品趋势和榜单变化，以清晰排名与背景说明帮助读者发现值得关注的动漫内容，并补充热度来源、讨论焦点、上榜原因和后续观察方向。",
            ),
            "深度评测": (
                f"{display_title} - 剧情解析与观看建议 | AnimePulse",
                "AnimePulse 深度评测提供动画剧情分析、角色表现、制作水准、观看建议、演出亮点和作品背景说明，帮助读者判断新番与经典作品是否值得追看。",
            ),
        }
        if display_title in zh_copy:
            return zh_copy[display_title]
        if category in zh_copy:
            return zh_copy[category]
        return (
            f"{display_title} - 动漫资讯与专题更新 | AnimePulse",
            _normalize_meta_description(
                "",
                title=display_title,
                category=display_title,
                fallback_text=f"浏览 AnimePulse 关于{display_title}的报道，包括动漫新闻、预告片、排行榜、评测、发售日期和粉丝关注的背景信息。",
            ),
        )

    en_copy = {
        "News": (
            "Latest Anime News - Industry Updates | AnimePulse",
            "Read the latest anime news, production updates, casting reveals, trailer releases and industry coverage from AnimePulse, updated for global fans.",
        ),
        "Rankings": (
            "Anime Rankings - Popular Series and Charts | AnimePulse",
            "Explore AnimePulse rankings for trending anime, character popularity, seasonal charts and fan discussion topics with clear editorial context.",
        ),
        "Reviews": (
            "Anime Reviews - Analysis and Watch Guides | AnimePulse",
            "Read AnimePulse reviews, story analysis, viewing guides and production notes for new anime releases and fan-favorite series.",
        ),
    }
    if display_title in en_copy:
        return en_copy[display_title]

    english = {
        "新闻": (
            "Latest Anime News - Industry Updates | AnimePulse",
            "Read the latest anime news, production updates, casting reveals, trailer releases and industry coverage from AnimePulse, updated for global fans.",
        ),
        "新闻资讯": (
            "Latest Anime News - Industry Updates | AnimePulse",
            "Read the latest anime news, production updates, casting reveals, trailer releases and industry coverage from AnimePulse, updated for global fans.",
        ),
        "新番速报": (
            "New Anime Seasons - Premieres and Trailers | AnimePulse",
            "Track new anime seasons, premiere dates, key visuals, official trailers, episode previews and streaming updates in one AnimePulse news hub.",
        ),
        "排行榜": (
            "Anime Rankings - Popular Series and Charts | AnimePulse",
            "Explore AnimePulse rankings for trending anime, character popularity, seasonal charts and fan discussion topics with clear editorial context.",
        ),
        "评测": (
            "Anime Reviews - Analysis and Watch Guides | AnimePulse",
            "Read AnimePulse reviews, story analysis, viewing guides and production notes for new anime releases and fan-favorite series.",
        ),
    }
    if lang != "zh" and category in english:
        return english[category]
    title = f"{display_title} - 动漫资讯与专题更新 | AnimePulse" if lang == "zh" else f"{display_title} - Anime News and Updates | AnimePulse"
    desc = _normalize_meta_description(
        "",
        title=display_title,
        category=display_title,
        fallback_text=(
            f"Browse AnimePulse coverage for {display_title}, including anime news, trailers, rankings, reviews, release dates and fan-focused context."
        ),
    )
    return title, desc


def _initial_article_payload(articles):
    fields = (
        "id",
        "slug",
        "title",
        "excerpt",
        "category",
        "coverImage",
        "date",
        "readTime",
        "translations",
        "views",
        "availableLangs",
        "canonicalLang",
    )
    return [
        {key: article[key] for key in fields if key in article}
        for article in articles
    ]


def _inject_meta(html: str, title: str, description: str, og_image: str = "",
                 url: str = "", content_html: str = "", jsonld: dict = None,
                 initial_articles: list = None, lang: str = "en",
                 robots: str = "max-image-preview:large", initial_article: dict = None,
                 alternate_langs=None, og_type: str = "article") -> str:
    """
    Inject SEO meta tags and pre-rendered content into the HTML template.
    
    - Replaces the <title> tag
    - Adds Open Graph, Twitter Card, canonical tags
    - Injects article content into a hidden <noscript> block for crawlers
    - Adds JSON-LD structured data
    """
    # 1. Replace template SEO tags with the SSR-owned Helmet-compatible set.
    html = _strip_template_seo_tags(html)
    html_lang = HTML_LANGS.get(lang, "en")
    if re.search(r"<html\b[^>]*\blang\s*=", html, flags=re.IGNORECASE):
        html = re.sub(
            r'(<html\b[^>]*\blang\s*=\s*["\'])[^"\']+(["\'])',
            rf"\g<1>{html_lang}\g<2>",
            html,
            count=1,
            flags=re.IGNORECASE,
        )
    else:
        html = re.sub(
            r"<html\b",
            f'<html lang="{html_lang}"',
            html,
            count=1,
            flags=re.IGNORECASE,
        )
    meta_title = _normalize_meta_title(title or "")
    safe_title = html_escape(meta_title)
    normalized_description = _normalize_meta_description(description, meta_title)
    safe_description = html_escape(normalized_description, quote=True)
    safe_url = html_escape(f"{SITE_URL}{url}", quote=True)
    safe_robots = html_escape(robots or "max-image-preview:large", quote=True)
    og_locale = OG_LOCALES.get(lang, "en_US")
    safe_og_type = "website" if og_type == "website" else "article"
    html = re.sub(
        r"<title[^>]*>[^<]*</title>",
        f'<title {SSR_SEO_ATTR}>{safe_title}</title>',
        html,
        flags=re.IGNORECASE,
    )
    
    # 2. Build meta tags string
    meta_tags = f"""
    <meta name="description" content="{description[:160]}" />
    <meta name="keywords" content="动漫, anime, 新番, 评测, 排行榜, {title}" />
    <meta property="og:type" content="article" />
    <meta property="og:title" content="{title}" />
    <meta property="og:description" content="{description[:160]}" />
    <meta property="og:url" content="{SITE_URL}{url}" />
    <meta property="og:site_name" content="AnimePulse" />
    <meta name="twitter:card" content="summary_large_image" />
    <meta name="twitter:title" content="{title}" />
    <meta name="twitter:description" content="{description[:160]}" />
    <link rel="canonical" href="{SITE_URL}{url}" />
    """
    meta_tags = f"""
    <meta {SSR_SEO_ATTR} name="description" content="{safe_description}" />
    <meta {SSR_SEO_ATTR} name="keywords" content="anime, anime news, AnimePulse, {safe_title}" />
    <meta {SSR_SEO_ATTR} name="robots" content="{safe_robots}" />
    <meta {SSR_SEO_ATTR} property="og:type" content="{safe_og_type}" />
    <meta {SSR_SEO_ATTR} property="og:title" content="{safe_title}" />
    <meta {SSR_SEO_ATTR} property="og:description" content="{safe_description}" />
    <meta {SSR_SEO_ATTR} property="og:url" content="{safe_url}" />
    <meta {SSR_SEO_ATTR} property="og:site_name" content="AnimePulse" />
    <meta {SSR_SEO_ATTR} property="og:locale" content="{og_locale}" />
    <meta {SSR_SEO_ATTR} name="twitter:card" content="summary_large_image" />
    <meta {SSR_SEO_ATTR} name="twitter:title" content="{safe_title}" />
    <meta {SSR_SEO_ATTR} name="twitter:description" content="{safe_description}" />
    """
    noindex = str(robots or "").strip().lower().startswith("noindex")
    if not noindex:
        meta_tags += f'    <link {SSR_SEO_ATTR} rel="canonical" href="{safe_url}" />\n'
        meta_tags += _build_hreflang_tags(url, langs=alternate_langs)
    
    if og_image:
        absolute_image = html_escape(_absolute_url(og_image), quote=True)
        meta_tags += f'    <meta {SSR_SEO_ATTR} property="og:image" content="{absolute_image}" />\n'
        meta_tags += f'    <meta {SSR_SEO_ATTR} name="twitter:image" content="{absolute_image}" />\n'
    
    # 3. JSON-LD
    if jsonld:
        meta_tags += f'    <script type="application/ld+json" {SSR_SEO_ATTR}>{_safe_script_json(jsonld)}</script>\n'

    if initial_articles is not None:
        payload = _safe_script_json(_initial_article_payload(initial_articles))
        meta_tags += f'    <script>window.__ANIMEPULSE_INITIAL_ARTICLES__ = {payload};</script>\n'

    if initial_article is not None:
        payload = _safe_script_json(initial_article)
        meta_tags += f'    <script>window.__ANIMEPULSE_INITIAL_ARTICLE__ = {payload};</script>\n'
    
    # Replace the <!-- SSR_META --> placeholder
    html = html.replace("<!-- SSR_META -->", meta_tags)
    
    # 4. Inject content for non-JS crawlers without duplicating headings in rendered DOM audits.
    if content_html:
        ssr_content = f"""
    <noscript>
      <div style="max-width:800px;margin:0 auto;padding:20px;">
        {content_html}
      </div>
    </noscript>
    """
        html = html.replace("<!-- SSR_CONTENT -->", ssr_content)
    else:
        html = html.replace("<!-- SSR_CONTENT -->", "")
    
    return html


def render_home_page(lang: str = "en", articles: list = None) -> Optional[str]:
    """Render the home page with article listing for crawlers."""
    explicit_articles = articles is not None
    home_cache_key = (lang, _template_version())
    use_local_cache = not explicit_articles and not os.getenv('PUBLIC_CACHE_REDIS_URL')
    if use_local_cache:
        cached = _get_cached_home(home_cache_key)
        if cached:
            return cached

    html = _get_html_template()
    if not html:
        return None
    
    if articles is None:
        articles = load_article_summaries()
    
    seo = HOME_SEO.get(lang, HOME_SEO["en"])

    # Build a crawler-friendly article listing with the page's verified-viewing
    # positioning as the first semantic content.
    articles_html = (
        f"<h1>{html_escape(seo['h1'])}</h1>\n"
        f"<p>{html_escape(seo['description'])}</p>\n"
        f"<h2>{html_escape(seo['latest'])}</h2>\n<ul>\n"
    )
    for article in articles[:20]:
        slug = html_escape(str(article.get("slug", "")), quote=True)
        item_title = html_escape(str(article.get("title", "")))
        item_excerpt = html_escape(str(article.get("excerpt", ""))[:100])
        articles_html += f'  <li><a href="/{lang}/post/{slug}">{item_title}</a> - {item_excerpt}</li>\n'
    articles_html += "</ul>"
    
    jsonld = {
        "@context": "https://schema.org",
        "@type": "WebSite",
        "name": "AnimePulse",
        "url": SITE_URL,
        "description": seo["description"],
        "inLanguage": lang,
        "potentialAction": {
            "@type": "SearchAction",
            "target": f"{SITE_URL}/{lang}/search?q={{search_term_string}}",
            "query-input": "required name=search_term_string"
        }
    }
    
    url_path = f"/{lang}" if lang else "/"
    rendered = _inject_meta(
        html,
        title=seo["title"],
        description=seo["description"],
        url=url_path,
        content_html=articles_html,
        jsonld=jsonld,
        initial_articles=articles[:20],
        lang=lang,
        og_type="website",
    )
    if use_local_cache:
        _set_cached_home(home_cache_key, rendered)
    return rendered


def render_post_page(
    slug: str,
    lang: str = "en",
    article: Optional[dict] = None,
    locale_state: Optional[dict] = None,
) -> Optional[str]:
    """Render a single article page with full content for crawlers."""
    locale_signature = tuple((locale_state or {}).get("indexableLangs", ()))
    cache_key = (_template_version(), slug, lang, locale_signature)
    use_local_cache = not os.getenv('PUBLIC_CACHE_REDIS_URL')
    if use_local_cache:
        cached = _get_cached_post(cache_key)
        if cached:
            return cached

    html = _get_html_template()
    if not html:
        return None
    
    if article is None:
        article = get_article(slug, track_view=False)
    if not article:
        url_path = f"/{lang}/post/{slug}" if lang else f"/en/post/{slug}"
        missing_html = f"""
        <article>
          <h1>404 Not Found</h1>
          <p>Article not found: {html_escape(str(slug))}</p>
        </article>
        """
        return _inject_meta(
            html,
            title="404 Not Found | AnimePulse",
            description="This AnimePulse article could not be found.",
            url=url_path,
            content_html=missing_html,
            jsonld=None,
            lang=lang,
            robots="noindex, nofollow",
        )
    
    title = article.get("title", "")
    excerpt = article.get("excerpt") or article.get("metaDescription", "")
    content = article.get("content", "")
    cover = article.get("coverImage", "")
    absolute_cover = _absolute_url(cover)
    date = article.get("date", "")
    author = article.get("author", "AnimePulse")
    
    # Override with translation if requested language is available.
    if lang != "zh" and article.get("translations") and lang in article["translations"]:
        t_data = article["translations"][lang]
        title = t_data.get("title", title)
        excerpt = t_data.get("meta_description") or t_data.get("excerpt", excerpt)
        content = t_data.get("html_content") or t_data.get("content", content)

    clean_content = _clean_article_content(content)
    
    # Build article HTML for crawlers
    article_html = f"""
    <article>
      <h1>{html_escape(str(title))}</h1>
      <p><time>{html_escape(str(date))}</time> · {html_escape(str(author))}</p>
      {clean_content}
    </article>
    """
    
    keywords = article.get("keywords") or []
    if isinstance(keywords, str):
        keywords = [kw.strip() for kw in re.split(r"[,，;；\n]+", keywords) if kw.strip()]
    date_modified = article.get("updatedAt") or article.get("updated_at") or article.get("createdAt") or date
    word_count = len(_strip_html_tags(content))

    # JSON-LD NewsArticle
    jsonld = {
        "@context": "https://schema.org",
        "@type": "NewsArticle",
        "headline": title,
        "description": excerpt[:160],
        "image": absolute_cover,
        "datePublished": date,
        "dateModified": date_modified,
        "inLanguage": lang,
        "articleSection": article.get("category", ""),
        "keywords": keywords[:10],
        "wordCount": word_count,
        "isAccessibleForFree": True,
        "author": {
            "@type": "Person",
            "name": author
        },
        "publisher": {
            "@type": "Organization",
            "name": "AnimePulse",
            "url": SITE_URL,
            "logo": {
                "@type": "ImageObject",
                "url": f"{SITE_URL}/logo.png"
            }
        },
        "mainEntityOfPage": {
            "@type": "WebPage",
            "@id": f"{SITE_URL}/{lang}/post/{slug}" if lang else f"{SITE_URL}/en/post/{slug}"
        }
    }
    
    url_path = f"/{lang}/post/{slug}" if lang else f"/en/post/{slug}"
    
    indexable_langs = None
    robots = "max-image-preview:large"
    if locale_state is not None:
        indexable_langs = locale_state.get("indexableLangs") or []
        if lang not in indexable_langs:
            robots = "noindex, follow"

    rendered = _inject_meta(
        html,
        title=f"{title} | AnimePulse",
        description=excerpt,
        og_image=absolute_cover,
        url=url_path,
        content_html=article_html,
        jsonld=jsonld,
        lang=lang,
        robots=robots,
        alternate_langs=indexable_langs,
        initial_article=_initial_single_article_payload(article, title, excerpt, clean_content),
    )
    if use_local_cache:
        _set_cached_post(cache_key, rendered)
    return rendered


def render_category_page(category: str, display_title: str, lang: str = "en", url_slug: str = "") -> Optional[str]:
    """Render a category listing page for crawlers."""
    html = _get_html_template()
    if not html:
        return None
    
    articles = load_indexing_article_summaries()
    section_slug = {"anime-news": "anime-news"}.get(
        url_slug,
        url_slug if url_slug in SECTION_CATEGORY_ALIASES else None,
    )
    if section_slug is None:
        section_slug = next(
            (
                slug
                for slug, aliases in SECTION_CATEGORY_ALIASES.items()
                if category in aliases
            ),
            None,
        )
    filtered = filter_section_articles(articles, section_slug) if section_slug else []
    indexable_filtered = [
        article
        for article in filtered
        if lang
        in (
            article.get("indexableLangs")
            if isinstance(article.get("indexableLangs"), list)
            else indexable_article_langs(article)
        )
    ]
    has_indexable_content = bool(indexable_filtered)
    
    listing_html = f"<h1>{display_title}</h1>\n<ul>\n"
    for article in indexable_filtered[:20]:
        listing_html += f'  <li><a href="/{lang}/post/{article["slug"]}">{article["title"]}</a></li>\n'
    listing_html += "</ul>"
    
    descriptions = {
        "新闻": "为您带来最新鲜、最前沿的动漫界新闻资讯。",
        "评测": "深度的剧情分析、角色剖析以及制作水准测评。",
        "排行榜": "各类热门动漫、角色、音乐的最权威排行榜。",
        "指南": "从入坑到骨灰级粉丝，为您提供全方位的观看指南。",
        "彩蛋解析": "深挖热门动漫每一集隐藏的彩蛋、伏笔与细节分析。"
    }
    # We should map category names too if possible, but keeping it simple
    desc = descriptions.get(category, f"探索更多关于{category}的精彩内容。")
    
    category_slug = url_slug or {
        "新闻": "news", "评测": "reviews", "排行榜": "rankings", "指南": "guide", "彩蛋解析": "easter-eggs"
    }.get(category, "news")
    url_path = f"/{lang}/{category_slug}" if lang else f"/{category_slug}"
    seo_title, seo_description = _category_seo_meta(category, display_title, lang)
    
    return _inject_meta(
        html,
        title=seo_title,
        description=seo_description or desc,
        url=url_path,
        content_html=listing_html,
        lang=lang,
        robots="" if has_indexable_content else "noindex, follow",
        alternate_langs=(
            indexable_section_langs(articles).get(section_slug)
            if has_indexable_content and section_slug
            else None
        ),
    )


def render_static_page(page: str, lang: str = "en") -> Optional[str]:
    """Render lightweight public SPA pages with unique SEO tags for crawlers."""
    html = _get_html_template()
    if not html:
        return None

    zh_pages = {
        "about": {
            "title": "关于 AnimePulse - 动漫资讯平台介绍 | AnimePulse",
            "description": "了解 AnimePulse 的内容定位、动漫资讯覆盖范围、编辑方向和网站使命。我们专注动画新闻、新番速报、排行榜、评测和观看指南，为全球动漫粉丝提供清晰可靠的信息入口。",
            "h1": "关于 AnimePulse",
            "body": "AnimePulse 是面向动漫粉丝的资讯平台，整理动画新闻、新番情报、排行榜、作品评测和观看指南。",
        },
        "contact": {
            "title": "联系 AnimePulse - 投稿与合作邮箱 | AnimePulse",
            "description": "通过 AnimePulse 联系页面获取网站邮箱、内容合作、投稿反馈和问题咨询入口。欢迎动漫发行方、创作者、读者和合作伙伴与我们沟通相关资讯。",
            "h1": "联系 AnimePulse",
            "body": "欢迎联系 AnimePulse，进行内容合作、新闻线索提交、问题反馈或商务沟通。",
        },
        "privacy": {
            "title": "隐私政策 - AnimePulse 用户数据说明 | AnimePulse",
            "description": "阅读 AnimePulse 隐私政策，了解我们如何处理访问统计、订阅邮箱、登录信息和基础站点数据，以及用户在浏览动漫资讯页面时享有的数据权利。",
            "h1": "隐私政策",
            "body": "本页面说明 AnimePulse 如何处理基础访问数据、订阅信息和用户隐私。",
        },
        "search": {
            "title": "搜索动漫资讯 - AnimePulse",
            "description": "使用 AnimePulse 搜索功能查找动漫新闻、新番速报、排行榜、评测、漫画资讯和游戏资讯。搜索页用于站内导航，帮助读者快速找到相关内容。",
            "h1": "搜索动漫资讯",
            "body": "通过关键词搜索 AnimePulse 的动漫新闻、新番速报、排行榜和专题文章。",
            "robots": "noindex, follow",
        },
    }
    en_pages = {
        "about": {
            "title": "About AnimePulse - Anime News Platform | AnimePulse",
            "description": "Learn about AnimePulse, an anime news platform covering industry updates, new season reports, rankings, reviews and viewing guides for global anime fans.",
            "h1": "About AnimePulse",
            "body": "AnimePulse organizes anime news, new season updates, rankings, reviews and viewing guides for anime fans.",
        },
        "contact": {
            "title": "Contact AnimePulse - Tips, Feedback and Partnerships | AnimePulse",
            "description": "Contact AnimePulse for anime news tips, editorial feedback, partnership requests and website questions. We welcome messages from readers, creators and anime industry partners.",
            "h1": "Contact AnimePulse",
            "body": "Reach AnimePulse for content partnerships, news tips, reader feedback and website questions.",
        },
        "privacy": {
            "title": "Privacy Policy - AnimePulse User Data Notice | AnimePulse",
            "description": "Read the AnimePulse privacy policy to understand how basic analytics, newsletter emails, login details and site data are handled while readers browse anime news pages.",
            "h1": "Privacy Policy",
            "body": "This page explains how AnimePulse handles basic analytics, subscription information and user privacy.",
        },
        "search": {
            "title": "Search Anime News - AnimePulse",
            "description": "Use AnimePulse search to find anime news, new season reports, rankings, reviews, manga updates and game stories across the site.",
            "h1": "Search Anime News",
            "body": "Search AnimePulse articles by keyword across anime news, rankings, reviews and topic pages.",
            "robots": "noindex, follow",
        },
    }
    meta = (zh_pages if lang == "zh" else en_pages).get(page)
    if not meta:
        return None

    content_html = f"<h1>{html_escape(meta['h1'])}</h1>\n<p>{html_escape(meta['body'])}</p>"
    url_path = f"/{lang}/{page}" if lang else f"/{page}"
    return _inject_meta(
        html,
        title=meta["title"],
        description=meta["description"],
        url=url_path,
        content_html=content_html,
        lang=lang,
        robots=meta.get("robots", "max-image-preview:large"),
    )


def render_anime_page(lang: str = "en") -> Optional[str]:
    """Render the anime listing page for crawlers."""
    html = _get_html_template()
    if not html:
        return None
    
    conn = get_connection()
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SELECT title, synopsis, score, type, status
                FROM anime_series
                ORDER BY score DESC NULLS LAST
                LIMIT 50
            """)
            rows = cur.fetchall()
    except Exception:
        rows = []
    finally:
        release_connection(conn)
    
    anime_html = "<h1>热播番剧</h1>\n<ul>\n"
    for title, synopsis, score, atype, status in rows:
        short_synopsis = (synopsis or "")[:100]
        anime_html += f"  <li><strong>{title}</strong> ({atype}) - ⭐{score} - {short_synopsis}</li>\n"
    anime_html += "</ul>"
    
    url_path = f"/{lang}/anime" if lang else "/anime"
    return _inject_meta(
        html,
        title="热播番剧 - AnimePulse" if lang == "zh" else "Anime Shows - AnimePulse",
        description="发现当季最热门的动漫番剧，获取全网正版播放链接，包括 Crunchyroll、Netflix、Bilibili 等平台。" if lang == "zh" else "Discover top anime shows and official streaming links.",
        url=url_path,
        content_html=anime_html,
        lang=lang,
        robots="" if rows else "noindex, follow",
        alternate_langs=ANIME_ROUTE_LANGS if rows else None,
    )
