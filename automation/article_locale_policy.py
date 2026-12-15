import json
import re
from html import unescape
from typing import Any, Dict, List, Optional, Tuple


SUPPORTED_LANGS = ("en", "zh", "ja", "ko")
LANG_PRIORITY = ("en", "zh", "ja", "ko")
SEO_REVIEW_REQUIRED_LANGS = frozenset({"ja", "ko"})

_BODY_MINIMUMS = {"zh": 600, "en": 800, "ja": 400, "ko": 400}
_DESCRIPTION_MINIMUMS = {"zh": 70, "en": 120, "ja": 0, "ko": 0}
_FAILURE_MARKERS = (
    "ai generated failed",
    "ai 生成失败",
    "generation failed",
    "image generation failed",
    "name 'wait_sec' is not defined",
    "已重试",
)


def _plain(value: Any) -> str:
    without_tags = re.sub(r"<[^>]+>", " ", str(value or ""))
    return re.sub(r"\s+", " ", unescape(without_tags)).strip()


def _translation(article: Dict[str, Any], lang: str) -> Dict[str, Any]:
    translations = article.get("translations") or {}
    if isinstance(translations, str):
        try:
            translations = json.loads(translations)
        except (TypeError, ValueError):
            translations = {}
    value = translations.get(lang) if isinstance(translations, dict) else {}
    return value if isinstance(value, dict) else {}


def _is_seo_reviewed(article: Dict[str, Any], lang: str) -> bool:
    if lang not in SEO_REVIEW_REQUIRED_LANGS:
        return True
    return _translation(article, lang).get("seo_reviewed") is True


def _locale_fields(article: Dict[str, Any], lang: str) -> Tuple[str, str, str]:
    source = article if lang == "zh" else _translation(article, lang)
    def text(*keys):
        value = next((source.get(key) for key in keys if source.get(key)), None)
        return _plain(value) if isinstance(value, str) else ""
    title = text("title")
    body = text("html_content", "content", "body")
    description = text("meta_description", "metaDescription", "description", "excerpt")
    return title, body, description


def _valid_title_body(title: str, body: str, body_min: int) -> bool:
    return len(title) >= 4 and len(body) >= body_min


def _has_failure_marker(article: Dict[str, Any]) -> bool:
    # Review explanations and private research are not rendered article content.
    fields = ("title", "content", "excerpt", "meta_description", "metaDescription",
              "translations", "_policy_failure_marker")
    public = {key: article[key] for key in fields if key in article}
    haystack = _plain(json.dumps(public, ensure_ascii=False, default=str)).lower()
    return any(marker in haystack for marker in _FAILURE_MARKERS)


def _has_cover(article: Dict[str, Any]) -> bool:
    for key in ("cover_image", "coverImage", "cover_url", "cover"):
        if _plain(article.get(key)):
            return True
    return False


def available_article_langs(article: Dict[str, Any]) -> List[str]:
    available = []
    for lang in SUPPORTED_LANGS:
        title, body, _ = _locale_fields(article, lang)
        reviewed = _translation(article, lang).get("seo_reviewed")
        if (lang in ("en", "zh") and isinstance(reviewed, bool)):
            valid = bool(title and body)
        else:
            valid = _valid_title_body(title, body, 80)
        if valid:
            available.append(lang)
    return available


def indexable_article_langs(article: Dict[str, Any]) -> List[str]:
    if article.get("status") != "published" or not _has_cover(article):
        return []
    if _has_failure_marker(article):
        return []

    indexable = []
    for lang in available_article_langs(article):
        reviewed = _translation(article, lang).get("seo_reviewed")
        if lang in ("en", "zh") and isinstance(reviewed, bool):
            title, body, description = _locale_fields(article, lang)
            if reviewed and title and body and description:
                indexable.append(lang)
            continue
        if not _is_seo_reviewed(article, lang):
            continue
        title, body, description = _locale_fields(article, lang)
        if not _valid_title_body(title, body, _BODY_MINIMUMS[lang]):
            continue
        if len(description) < _DESCRIPTION_MINIMUMS[lang]:
            continue
        indexable.append(lang)
    return indexable


def canonical_article_lang(article: Dict[str, Any]) -> Optional[str]:
    indexable = indexable_article_langs(article)
    available = available_article_langs(article)
    candidates = indexable or available
    return next((lang for lang in LANG_PRIORITY if lang in candidates), None)


def article_locale_state(article: Dict[str, Any]) -> Dict[str, Any]:
    return {
        "availableLangs": available_article_langs(article),
        "indexableLangs": indexable_article_langs(article),
        "canonicalLang": canonical_article_lang(article),
    }
