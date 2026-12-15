import copy
import html
import json
import math
import re
from datetime import date, datetime
from typing import Dict, List, Optional, Tuple
from urllib.parse import unquote, urlparse, urlsplit


SENTENCE_END_RE = re.compile(r"[。！？!?\.](?:[”’\"')\]]*)")


def build_sentence_safe_summary(plain: str, fallback: str = "", limit: int = 220, min_length: int = 50) -> str:
    text = re.sub(r"\s+", " ", plain or "").strip()
    fallback = re.sub(r"\s+", " ", fallback or "").strip()
    if not text:
        return fallback
    if len(text) <= limit:
        return text

    window = text[:limit].strip()
    min_boundary = min(min_length, max(1, len(window) // 2))
    matches = [match for match in SENTENCE_END_RE.finditer(window) if match.end() >= min_boundary]
    if matches:
        return window[: matches[-1].end()].strip()

    if fallback and len(fallback) <= limit:
        return fallback

    return window.rstrip("，,、；;：:") + "..."


class GenerationAuditError(Exception):
    """Raised when generated content is unsafe or incomplete."""


HTML_TAG_RE = re.compile(r"<[^>]+>")
WORD_RE = re.compile(r"[a-z0-9][a-z0-9-]{1,}|[\u4e00-\u9fff]", re.IGNORECASE)
EVENT_STOPWORDS = {
    "a", "an", "and", "at", "by", "for", "from", "in", "into", "is", "of", "on",
    "the", "to", "with", "anime", "animation", "tv", "official", "new", "latest",
    "first", "second", "third", "main", "additional", "details", "news", "update",
    "updates", "announces", "announced", "announcement", "confirms", "confirmed",
    "reveals", "revealed", "unveils", "unveiled", "launch", "launches", "release",
    "released", "premiere", "premieres", "debut", "debuts", "date", "window",
    "trailer", "teaser", "promo", "promotional", "pv", "visual", "cast", "staff",
    "theme", "song", "songs", "streaming", "worldwide", "global", "season",
    "episode", "volume", "part", "january", "february", "march", "april", "may",
    "june", "july", "august", "september", "october", "november", "december",
    "winter", "spring", "summer", "fall", "autumn", "alongside", "massive", "major",
    "huge", "steam", "crunchyroll", "netflix", "development", "collaboration",
}


def _plain_text(value: str) -> str:
    text = HTML_TAG_RE.sub(" ", str(value or " "))
    text = re.sub(r"&[a-z]+;", " ", text)
    return re.sub(r"\s+", " ", text).strip()


def _tokens(text: str) -> List[str]:
    return [token.casefold() for token in WORD_RE.findall(_plain_text(text))]


def select_article_archetype(title: str, category: str = "", source_text: str = "") -> str:
    normalized_category = (category or "").strip()

    if normalized_category == "排行榜":
        return "ranking"
    if normalized_category in {"动漫评测", "经典老番", "彩蛋解析"}:
        return "review_analysis"

    def detect(text: str) -> Optional[str]:
        if re.search(r"\bepisode\s*\d+\b.*\b(preview|synopsis|images?)\b", text):
            return "episode_preview"
        if any(term in text for term in (
            "s.h. figuarts", "sh figuarts", "figuarts", "figure", "merchandise",
            "collection", "where to buy", "price", "pre-order", "preorder",
            "手办", "周边", "售价", "定价", "发售",
        )):
            return "merchandise"
        if re.search(r"\b(top|best)\s+\d+\b|\branked\b", text):
            return "ranking"
        if any(term in text for term in ("review", "analysis", "explained", "comparison", "why ")):
            return "review_analysis"
        if any(term in text for term in (
            "premiere", "premieres", "release date", "launches", "debut",
            "crunchyroll", "netflix", "streaming", "broadcast", "开播", "上线", "定档", "播出",
        )):
            return "release_streaming"
        if any(term in text for term in (
            "trailer", "teaser", " pv", "cast", "staff", "visual",
            "预告", "声优", "制作阵容",
        )):
            return "trailer_cast"
        if re.search(r"\bupdate\b", text) or "最新进展" in text:
            return "update"
        if any(term in text for term in (
            "adaptation", "gets tv anime", "anime announced", "announces", "in development",
            "announced", "confirmed", "动画化", "官宣", "公开",
        )):
            return "announcement"
        return None

    headline_archetype = detect((title or "").casefold())
    if headline_archetype:
        return headline_archetype
    source_archetype = detect((source_text or "").casefold())
    if source_archetype:
        return source_archetype
    return "update"


def _english_article_title(article: dict) -> str:
    translations = article.get("translations") if isinstance(article, dict) else {}
    if isinstance(translations, dict):
        value = (translations.get("en") or {}).get("title")
        if value:
            return str(value)
    return str(article.get("title") or article.get("slug") or "")


def _event_subject_tokens(title: str) -> set:
    tokens = re.findall(r"[a-z0-9]+", (title or "").casefold())
    return {
        token
        for token in tokens
        if token not in EVENT_STOPWORDS
        and not re.fullmatch(r"20\d{2}", token)
    }


def _set_overlap(left: set, right: set) -> float:
    if not left or not right:
        return 0.0
    return len(left & right) / max(1, min(len(left), len(right)))


def _parse_article_date(value) -> Optional[date]:
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    text = str(value or "").strip()
    if not text:
        return None
    try:
        return datetime.fromisoformat(text.replace("Z", "+00:00")).date()
    except ValueError:
        try:
            return datetime.strptime(text[:10], "%Y-%m-%d").date()
        except ValueError:
            return None


def find_existing_event_match(
    candidate: dict,
    existing_articles: Optional[List[dict]] = None,
    *,
    max_date_distance_days: int = 3,
) -> Optional[dict]:
    """Return a high-confidence existing article for the same news event."""
    candidate_title = _english_article_title(candidate)
    candidate_subject = _event_subject_tokens(candidate_title)
    candidate_archetype = select_article_archetype(
        candidate_title,
        candidate.get("category", ""),
        "",
    )
    candidate_date = _parse_article_date(candidate.get("date"))
    best = None

    for existing in existing_articles or []:
        if existing.get("slug") and existing.get("slug") == candidate.get("slug"):
            continue
        existing_title = _english_article_title(existing)
        existing_subject = _event_subject_tokens(existing_title)
        subject_similarity = _set_overlap(candidate_subject, existing_subject)
        title_similarity = _token_similarity(candidate_title, existing_title)
        existing_archetype = select_article_archetype(
            existing_title,
            existing.get("category", ""),
            "",
        )

        existing_date = _parse_article_date(existing.get("date"))
        date_distance = None
        if candidate_date and existing_date:
            date_distance = abs((candidate_date - existing_date).days)
            if date_distance > max_date_distance_days:
                continue

        same_archetype = candidate_archetype == existing_archetype
        is_match = (
            same_archetype
            and subject_similarity >= 0.72
            and title_similarity >= 0.48
        ) or (
            subject_similarity >= 0.86
            and title_similarity >= 0.78
        )
        if not is_match:
            continue

        date_score = 1.0 if date_distance is None else max(
            0.0,
            1.0 - (date_distance / max(1, max_date_distance_days + 1)),
        )
        confidence = min(
            0.99,
            (0.55 * subject_similarity)
            + (0.35 * title_similarity)
            + (0.10 * date_score),
        )
        result = {
            "slug": existing.get("slug"),
            "date": existing.get("date"),
            "title": existing_title,
            "confidence": round(confidence, 3),
            "reason": "same_event_signature",
            "archetype": candidate_archetype,
            "article": existing,
        }
        if best is None or result["confidence"] > best["confidence"]:
            best = result
    return best


def normalize_source_url(source_url: str) -> str:
    value = str(source_url or "").strip()
    if not value or len(value) > 2048:
        return ""
    if re.search(r"[\x00-\x20\x7f<>]", value):
        return ""
    parsed = urlparse(value)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
        return ""
    return parsed.geturl()


def validate_claim_evidence_sources(
    payload: dict,
    source_url: str,
    source_text: str = "",
    *,
    allowed_source_urls: Optional[set] = None,
) -> None:
    """Reject model-invented evidence URLs before article assembly."""

    normalized_source = normalize_source_url(source_url)
    if not normalized_source:
        raise GenerationAuditError("Scraped article has no valid source URL.")

    allowed_urls = {normalized_source}
    if allowed_source_urls is not None:
        allowed_urls = {normalize_source_url(url) for url in allowed_source_urls}
        allowed_urls.discard("")
    for candidate in re.findall(r'''https?://[^\s<>"']+''', source_text or ""):
        normalized = normalize_source_url(candidate.rstrip(".,);]"))
        if normalized and allowed_source_urls is None:
            allowed_urls.add(normalized)
    allowed_hosts = {
        (urlparse(candidate).hostname or "").casefold()
        for candidate in allowed_urls
    }

    claim_evidence = payload.get("claim_evidence", [])
    if allowed_source_urls is not None and not isinstance(claim_evidence, list):
        raise GenerationAuditError("claim_evidence must be a list.")
    for index, item in enumerate(claim_evidence or []):
        if not isinstance(item, dict):
            if allowed_source_urls is not None:
                raise GenerationAuditError(f"claim_evidence item {index} is invalid.")
            continue
        if allowed_source_urls is not None and (
            not isinstance(item.get("claim"), str) or not item["claim"].strip()
            or not isinstance(item.get("status"), str)
            or item.get("status") not in {"confirmed", "unconfirmed"}
            or not isinstance(item.get("evidence", ""), str)
        ):
            raise GenerationAuditError(f"claim_evidence item {index} has invalid typed fields.")
        status = str(item.get("status") or "").strip().casefold()
        raw_evidence = str(item.get("evidence") or "").strip()
        if status == "unconfirmed" and not raw_evidence:
            continue
        evidence = normalize_source_url(raw_evidence)
        evidence_host = (urlparse(evidence).hostname or "").casefold() if evidence else ""
        if not evidence or (
            evidence not in allowed_urls and (
                allowed_source_urls is not None or evidence_host not in allowed_hosts
            )
        ):
            raise GenerationAuditError(
                f"claim_evidence item {index} cites a URL outside the supplied sources."
            )


def ensure_source_attribution(translations: Dict[str, dict], source_url: str) -> None:
    normalized_url = normalize_source_url(source_url)
    if not normalized_url:
        return
    parsed = urlparse(normalized_url)
    safe_url = html.escape(parsed.geturl(), quote=True)
    labels = {
        "en": ("Source", "Original report"),
        "zh": ("来源", "原始报道"),
        "ja": ("出典", "元記事"),
        "ko": ("출처", "원문"),
    }
    for lang, translation in translations.items():
        if not isinstance(translation, dict):
            continue
        current = str(translation.get("html_content") or "")
        if safe_url in current or parsed.geturl() in current:
            continue
        heading, link_text = labels.get(lang, labels["en"])
        translation["html_content"] = (
            current
            + f'<section class="article-sources"><h2>{heading}</h2><p>'
            + f'<a href="{safe_url}" target="_blank" '
            + f'rel="nofollow noopener noreferrer">{link_text}</a>'
            + "</p></section>"
        )


def _token_similarity(left: str, right: str) -> float:
    left_tokens = set(_tokens(left))
    right_tokens = set(_tokens(right))
    if not left_tokens or not right_tokens:
        return 0.0
    overlap = len(left_tokens & right_tokens)
    return overlap / max(1, min(len(left_tokens), len(right_tokens)))


VALID_CATEGORIES = {
    "新番速报",
    "经典老番",
    "漫画资讯",
    "影视情报",
    "游戏资讯",
    "排行榜",
    "行业动态",
    "新闻资讯",
    "彩蛋解析",
    "动漫评测",
}

DEEP_CONTENT_CATEGORIES = {"经典老番", "排行榜", "彩蛋解析", "动漫评测"}
MERCHANDISE_TERMS = ("手办", "模型", "周边", "景品", "黏土人", "figma", "shf", "售价", "定价")
TRAILER_TERMS = ("pv", "trailer", "预告", "先导片", "宣传片", "特报")
MIN_META_DESCRIPTION_LENGTH = {
    "en": 140,
    "zh": 70,
}
MAX_META_DESCRIPTION_LENGTH = {
    "en": 165,
    "zh": 110,
}


def get_seo_content_strategy(category: str) -> Dict[str, str]:
    normalized = category if category in VALID_CATEGORIES else "新闻资讯"
    if normalized == "排行榜":
        return {
            "word_count": "1800 - 3000 words",
            "tier": "深度排行榜：每个条目都有独立理由、事实依据与适用人群。",
        }
    if normalized in DEEP_CONTENT_CATEGORIES:
        return {
            "word_count": "1600 - 2600 words",
            "tier": "深度内容：明确论点、证据边界、反方观点与 FAQ。",
        }
    return {
        "word_count": "900 - 1300 words",
        "tier": "资讯内容：直接回答、关键事实、背景影响与 FAQ。",
    }


def normalize_article_category(category: str, title: str = "") -> str:
    value = (category or "新闻资讯").strip()
    title_lower = (title or "").lower()
    if value == "经典老番" and any(term in title_lower for term in MERCHANDISE_TERMS):
        return "新闻资讯"
    return value if value in VALID_CATEGORIES else "新闻资讯"


def select_article_keywords(
    scraped_keywords: Optional[List[str]],
    ai_keywords: Optional[List[str]],
    title: str,
    category: str,
) -> List[str]:
    selected = []
    seen = set()
    for raw in list(scraped_keywords or []) + list(ai_keywords or []):
        keyword = str(raw or "").strip()
        folded = keyword.casefold()
        if keyword and folded not in seen:
            seen.add(folded)
            selected.append(keyword)

    if not selected:
        for token in re.findall(r"[A-Za-z0-9][A-Za-z0-9-]{2,}", title or ""):
            folded = token.casefold()
            if folded not in seen:
                seen.add(folded)
                selected.append(token)

    normalized_category = normalize_article_category(category, title)
    if normalized_category and normalized_category.casefold() not in seen:
        selected.append(normalized_category)
    return selected[:12]


def _insert_placeholder(html: str, placeholder: str) -> str:
    if not html or placeholder in html:
        return html
    match = re.search(r"<h2\b", html, flags=re.IGNORECASE)
    if match:
        return html[:match.start()] + placeholder + html[match.start():]
    return html + placeholder


def ensure_article_media_plan(
    category: str,
    title: str,
    text_content: str,
    inline_images: Optional[List[dict]],
    translations: Dict[str, dict],
    scraped_extra: Optional[List[str]],
    trailer_keyword: str,
) -> Tuple[List[dict], str]:
    planned = [dict(item) for item in (inline_images or []) if isinstance(item, dict)]
    extras = [item for item in (scraped_extra or []) if item]
    if not planned and extras:
        planned.append({
            "id": "img1",
            "prompt": f"Editorial image for {title}",
            "source_url": extras[0],
        })

    for index, item in enumerate(planned[:2], start=1):
        image_id = str(item.get("id") or f"img{index}")
        item["id"] = image_id
        placeholder = f"[IMAGE_{image_id}]"
        for translation in translations.values():
            if isinstance(translation, dict):
                translation["html_content"] = _insert_placeholder(
                    translation.get("html_content", ""),
                    placeholder,
                )

    source_text = f"{title} {text_content}".lower()
    normalized_category = normalize_article_category(category, title)
    if not trailer_keyword and (
        normalized_category in {"新番速报", "影视情报"}
        or any(term in source_text for term in TRAILER_TERMS)
    ):
        if any(term in source_text for term in TRAILER_TERMS):
            trailer_keyword = f"{title} official trailer PV"

    return planned[:2], trailer_keyword.strip()


def ensure_content_quality_blocks(
    translations: Dict[str, dict],
    category: str,
    title: str,
    date: str,
    keywords: List[str],
) -> None:
    """Keep generated editorial structure intact; never synthesize generic SEO filler."""
    return None


def select_final_cover_image(
    generated_cover: str,
    local_raw_cover: str,
    raw_cover: str,
) -> str:
    return generated_cover or local_raw_cover or raw_cover or ""


def select_text_model(category: str, text_content: str, settings: dict) -> Tuple[str, str]:
    flash_model = settings.get("text_flash_model") or "deepseek-ai/DeepSeek-V4-Flash"
    pro_model = (
        settings.get("text_pro_model")
        or settings.get("text_model")
        or "deepseek-ai/DeepSeek-V4-Pro"
    )
    normalized = normalize_article_category(category)
    if normalized in DEEP_CONTENT_CATEGORIES:
        return pro_model, f"deep-category:{normalized}"
    if len(text_content or "") >= 6000:
        return flash_model, "long-factual-content"
    return flash_model, "short-factual-content"


def _writer_json_date(value):
    """Encode database dates without silently stringifying invalid context."""
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serializable")


def _writer_peer_context(recent_articles, dossier):
    """Compatibility adapter; a selected slug never authorizes raw legacy bodies."""
    from article_history import build_history_context
    context = build_history_context(recent_articles)
    return context["related_articles"], context["related_articles_context"]


def writer_dossier_context(dossier):
    """Keep editorial evidence intact; omit redundant research execution traces."""
    fields = ("decision", "topic", "primary_search_intent", "audience", "confirmed_facts",
              "uncertainties", "sources", "unique_angle", "existing_article_slug",
              "reasoning_summary", "prompt_version", "model_version", "research_model", "model_name")
    projected = {key: dossier[key] for key in fields if key in dossier}
    json.dumps(projected, ensure_ascii=False, allow_nan=False, default=_writer_json_date)
    return copy.deepcopy(projected)


def build_generation_prompts(
    title: str,
    category: str,
    text_content: str,
    settings: dict,
    recent_articles: Optional[List[dict]] = None,
    source_url: str = "",
    generation_feedback: str = "",
    research_dossier: Optional[dict] = None,
    candidate_context: Optional[dict] = None,
    now=None,
    history_context: Optional[dict] = None,
    update_target: Optional[dict] = None,
    editorial_prompt=None,
) -> Tuple[str, str]:
    if research_dossier is None:
        raise GenerationAuditError("Writer requires research_dossier; legacy generation is retired.")
    from agent_prompts import resolve_editorial_prompt
    bundle = editorial_prompt or resolve_editorial_prompt("writing", dossier=research_dossier)
    if bundle.role != "writing":
        raise ValueError("writing prompt role required")
    from agent_runtime_context import candidate_date, trusted_server_context
    from article_history import build_history_context
    # Legacy recent_articles is bounded transport only, never lookup proof.
    source = history_context if history_context is not None else {}
    if not isinstance(source, dict):
        raise TypeError("history context must be an object")
    history = build_history_context(source.get("articles", source.get("related_articles", []))
                                    if history_context is not None else recent_articles,
                                    target=update_target)
    peer_context = history["related_articles_context"]
    status = source.get("status", "not_searched")
    count = source.get("search_count", 0)
    if not isinstance(status, str) or status not in {"not_searched", "ok", "no_terms", "unavailable"}:
        raise ValueError("history status is invalid")
    if type(count) is not int or not 0 <= count <= 1000000:
        raise ValueError("history search count is invalid")
    peer_context.update(status=status, search_count=count)
    terms = source.get("terms", [])
    if not isinstance(terms, list) or any(not isinstance(term, str) for term in terms[:8]):
        raise TypeError("history terms must be text")
    peer_context["terms"] = [term[:80] for term in terms[:8]]
    peer_context["terms_omitted_count"] = len(terms) - len(peer_context["terms"])
    while len(json.dumps(history, ensure_ascii=False, allow_nan=False)) > 24000 and peer_context["terms"]:
        peer_context["terms"].pop()
        peer_context["terms_omitted_count"] += 1
    if len(json.dumps(history, ensure_ascii=False, allow_nan=False)) > 24000:
        raise ValueError("history context exceeds its serialized budget")
    request = {
        "trusted_server_context": trusted_server_context(now),
        "research_dossier": writer_dossier_context(research_dossier),
        "seed_clue": {"title": title, "source_url": normalize_source_url(source_url),
                      "text_content": text_content},
        "category_hint": normalize_article_category(category, research_dossier.get("topic", title)),
        "preferences": {key: settings.get(key, "") for key in (
            "text_system_prompt", "prompt_en", "prompt_zh", "prompt_new_anime", "prompt_old_anime")},
        "related_articles": history["related_articles"],
        "related_articles_context": peer_context,
        "generation_feedback": generation_feedback,
    }
    if "update_target" in history:
        request["update_target"] = history["update_target"]
    if candidate_context is not None:
        request["seed_clue"]["date"] = candidate_date(candidate_context.get("date"))
        request["seed_clue"]["category"] = candidate_context.get("category")
    user = json.dumps(request, ensure_ascii=False, default=_writer_json_date)
    return bundle.system, bundle.with_skills(user)


def _strip_code_fence(value: str) -> str:
    text = (value or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text, flags=re.IGNORECASE)
    text = re.sub(r"\s*```$", "", text)
    match = re.search(r"\{[\s\S]*\}", text)
    return match.group(0) if match else text


def _normalize_generated_meta_description(
    description: str,
    lang: str,
    context: str = "",
    *,
    allow_fallback: bool = True,
) -> str:
    text = re.sub(r"\s+", " ", description or "").strip()
    context = re.sub(r"\s+", " ", context or "").strip()
    max_length = MAX_META_DESCRIPTION_LENGTH[lang]
    min_length = MIN_META_DESCRIPTION_LENGTH[lang]
    if len(text) < min_length and context:
        summary = build_sentence_safe_summary(
            context,
            fallback="",
            limit=max_length,
            min_length=min_length,
        ).strip()
        if len(summary) >= min_length:
            text = summary
        else:
            suffix = "..." if lang == "en" else "…"
            window = context[: max(1, max_length - len(suffix))].strip()
            if len(window) >= min_length:
                text = window.rstrip(" ,;，、；。.!?！？") + suffix
    if len(text) < min_length and not allow_fallback:
        return text
    if len(text) < min_length:
        fallback = (
            "AnimePulse explains the official anime update, including release context, "
            "cast or production notes, fan takeaways, and what viewers should watch next today."
            if lang == "en"
            else (
                "AnimePulse covers the anime update, release context, production notes, "
                "fan takeaways, and next confirmed details."
            )
        )
        text = f"{text} {fallback}".strip() if text else fallback
        if len(text) > max_length:
            text = text[:max_length].rstrip(" ,;，、；。.!?！？")
    if len(text) <= max_length:
        return text

    summary = build_sentence_safe_summary(
        text,
        limit=max_length,
        min_length=min_length,
    ).strip()
    if len(summary) <= max_length:
        if len(summary) >= min_length:
            return summary
        suffix = "..." if lang == "en" else "…"
        hard_cut = text[: max(1, max_length - len(suffix))].rstrip(" ,;，、；。.!?！？")
        if len(hard_cut) >= min_length:
            return hard_cut + suffix
        fallback = (
            "AnimePulse explains the official anime update, including release context, "
            "cast or production notes, fan takeaways, and what viewers should watch next today."
            if lang == "en"
            else (
                "AnimePulse covers the anime update, release context, production notes, "
                "fan takeaways, and next confirmed details."
            )
        )
        return fallback[:max_length].rstrip(" ,;，、；。.!?！？")

    suffix = "..." if lang == "en" else "…"
    return summary[: max(1, max_length - len(suffix))].rstrip(" ,;，、；。.!?！？") + suffix


def decode_generated_payload(raw_text: str) -> dict:
    """Use one writer JSON extraction rule for validation and draft recovery."""
    try:
        payload = json.loads(_strip_code_fence(raw_text))
    except (TypeError, ValueError) as exc:
        raise GenerationAuditError("Generated article is not valid JSON.") from exc
    if not isinstance(payload, dict):
        raise GenerationAuditError("Generated article must be a JSON object.")
    return payload


def recover_optional_json(value):
    """Return strict JSON and an objective repair flag, never an editorial score.

    Used only to retain real drafts after invalid formatting. Callers must mark
    repaired content unavailable for publication and obtain a fresh review.
    """
    changed = [False]
    seen = set()
    def visit(item):
        if item is None or isinstance(item, (str, bool, int)):
            return item
        if isinstance(item, float) and math.isfinite(item):
            return item
        if isinstance(item, (dict, list)) and id(item) not in seen:
            seen.add(id(item))
            if isinstance(item, dict):
                result = {}
                for key, val in item.items():
                    if isinstance(key, str):
                        result[key] = visit(val)
                    else:
                        changed[0] = True
            else:
                result = [visit(val) for val in item]
            seen.remove(id(item))
            return result
        changed[0] = True
        return None
    return visit(value), changed[0]


def recover_locale_text(translations):
    """Keep only actual typed public locale text, never arbitrary metadata objects."""
    from technical_publish_gate import _BODY_KEYS
    fields = ("title", "html", *_BODY_KEYS, "description",
              "meta_description", "metaDescription", "excerpt")
    if not isinstance(translations, dict):
        return {}
    return {language: {key: locale[key] for key in fields
                       if isinstance(locale.get(key), str)}
            for language, locale in translations.items()
            if isinstance(language, str) and isinstance(locale, dict)}


def validate_agentic_locale(translation, language, *, require_complete=True):
    """Screen all actual public text before deciding whether structure needs repair."""
    from technical_publish_gate import _BODY_KEYS, _parse_body
    if not isinstance(translation, dict):
        if require_complete:
            raise GenerationAuditError(f"Generated article is missing {language}.")
        return
    for key in ("title", "html", *_BODY_KEYS, "description",
                "meta_description", "metaDescription", "excerpt"):
        if key in translation and not isinstance(translation[key], str):
            raise GenerationAuditError("Generated public locale fields must be text.")
    for key in (*_BODY_KEYS, "html"):
        body = translation.get(key, "")
        if _parse_body(body).unsafe or re.search(r"<\s*iframe\b", body, re.I):
            raise GenerationAuditError(f"Generated {language} article contains unsafe HTML.")
    if require_complete and (
        not all(isinstance(translation.get(key), str) and translation[key].strip()
                for key in ("title", "html_content", "meta_description"))
        or not _parse_body(translation.get("html_content", "")).has_visible_text
    ):
        raise GenerationAuditError(f"Generated {language} article is incomplete.")


def resolve_media_placeholders(translations, inline_images, inline_map, trailer_html):
    """Resolve writer markers using only the caller's verified local media map."""
    known_ids = {str(image.get("id") or f"img{index + 1}").lower()
                 for index, image in enumerate(inline_images) if isinstance(image, dict)}
    marker = re.compile(r"\[\s*image(?:(?:\s*[_-]\s*|\s+)([^\]]*))?\s*\]", re.I)

    def local_path(value):
        if not isinstance(value, str) or not value.startswith("/uploads/"):
            return ""
        parts = urlsplit(value)
        decoded = parts.path
        while unquote(decoded) != decoded:
            decoded = unquote(decoded)
        if (parts.scheme or parts.netloc or parts.query or parts.fragment
                or "\\" in decoded or re.search(r"[\x00-\x20\x7f]", decoded)
                or any(part in {"", ".", ".."} for part in decoded[len("/uploads/"):].split("/"))):
            return ""
        return value

    for translation in translations.values():
        if not isinstance(translation, dict):
            continue
        body = translation.get("html_content", "")
        if not isinstance(body, str):
            raise GenerationAuditError("Translation body must be text.")
        alt = re.sub(r"\bimg[1-9][0-9]*\b|image_placeholder", "", str(translation.get("title") or ""), flags=re.I).strip()
        alt = html.escape(alt or "Article image", quote=True)

        def replace(match):
            image_id = (match.group(1) or "").strip().lower()
            if image_id not in known_ids or not re.fullmatch(r"img[1-9][0-9]*", image_id):
                return ""
            local = local_path(inline_map.get(image_id))
            if not local:
                return ""
            return (f'<figure class="article-inline-image"><img src="{html.escape(local, quote=True)}" '
                    f'alt="{alt}" loading="lazy" decoding="async"></figure>')

        body = marker.sub(replace, body)
        body = re.sub(r"\[\s*trailer\s*\]", lambda _: trailer_html, body, flags=re.I)
        # Match residual internal identifiers only in visible prose, not img1.jpg URLs.
        plain = HTML_TAG_RE.sub(" ", body)
        if re.search(r"\bimage_placeholder\b|(?<![\w/.-])img[1-9][0-9]*(?![\w/.-])", plain, re.I):
            raise GenerationAuditError("Translation contains an unresolved internal media identifier.")
        translation["html_content"] = body
    return translations


def parse_generated_payload(
    raw_text: str,
    *,
    require_editorial_fields: bool = False,
    agentic: bool = False,
    required_locales=None,
) -> dict:
    if not raw_text or "AI 生成失败" in raw_text or raw_text.startswith("错误:"):
        raise GenerationAuditError("Text model returned an error instead of an article.")
    payload = decode_generated_payload(raw_text)
    if agentic:
        _, repaired = recover_optional_json(payload)
        if repaired:
            raise GenerationAuditError("Generated article contains non-JSON optional data.")
        if payload.get("schema_data") is not None and not isinstance(payload["schema_data"], dict):
            raise GenerationAuditError("Generated schema_data must be an object.")
        for language, locale in (payload.get("translations") or {}).items() if isinstance(payload.get("translations"), dict) else []:
            validate_agentic_locale(locale, language, require_complete=False)
        if payload.get("category") is not None and not isinstance(payload["category"], str):
            raise GenerationAuditError("Generated category must be text.")
        keywords = payload.get("keywords")
        if keywords is not None and (
            not isinstance(keywords, list) or not all(isinstance(item, str) for item in keywords)
        ):
            raise GenerationAuditError("Generated keywords must be a list of text.")
    translations = payload.get("translations")
    if not isinstance(translations, dict):
        raise GenerationAuditError("Generated article has no translations object.")

    for lang in (("en", "zh") if required_locales is None or not agentic else required_locales):
        translation = translations.get(lang)
        if not isinstance(translation, dict):
            raise GenerationAuditError(f"Generated article is missing {lang}.")
        if agentic:
            validate_agentic_locale(translation, lang)
            continue
        title = str(translation.get("title") or "").strip()
        html = str(translation.get("html_content") or "").strip()
        plain_html = re.sub(r"<[^>]+>", " ", html)
        description = _normalize_generated_meta_description(
            str(translation.get("meta_description") or ""),
            lang,
            f"{title}. {plain_html}",
            allow_fallback=not require_editorial_fields,
        )
        translation["meta_description"] = description
        if not title or not description or len(re.sub(r"<[^>]+>", "", html)) < 80:
            raise GenerationAuditError(f"Generated {lang} article is incomplete.")
        if len(description) < MIN_META_DESCRIPTION_LENGTH[lang]:
            raise GenerationAuditError(
                f"Generated {lang} meta description is too short."
            )
        if len(description) > MAX_META_DESCRIPTION_LENGTH[lang]:
            raise GenerationAuditError(
                f"Generated {lang} meta description is too long."
            )
        if re.search(r"<\s*(script|style|iframe|object|embed|form)\b", html, re.IGNORECASE):
            raise GenerationAuditError(f"Generated {lang} article contains unsafe HTML.")

    if require_editorial_fields and not agentic:
        claim_evidence = payload.get("claim_evidence")
        unique_value = str(payload.get("unique_value") or "").strip()
        self_check = payload.get("self_check")
        if not isinstance(claim_evidence, list):
            raise GenerationAuditError("Generated article is missing claim_evidence.")
        if not unique_value:
            raise GenerationAuditError("Generated article is missing unique_value.")
        if not isinstance(self_check, dict) or not isinstance(self_check.get("passed"), bool):
            raise GenerationAuditError("Generated article is missing self_check.")
        if "needs_editor_review" not in payload or not isinstance(
            payload.get("needs_editor_review"), bool
        ):
            raise GenerationAuditError("Generated article has invalid needs_editor_review.")
        for index, item in enumerate(claim_evidence):
            if not isinstance(item, dict):
                raise GenerationAuditError(f"claim_evidence item {index} is invalid.")
            if not str(item.get("claim") or "").strip():
                raise GenerationAuditError(f"claim_evidence item {index} has no claim.")
            status = str(item.get("status") or "").strip().lower()
            if status not in {"confirmed", "unconfirmed"}:
                raise GenerationAuditError(f"claim_evidence item {index} has invalid status.")
            if status == "confirmed":
                evidence_url = normalize_source_url(item.get("evidence"))
                if not evidence_url:
                    raise GenerationAuditError(
                        f"claim_evidence item {index} has no valid evidence URL."
                    )
                item["evidence"] = evidence_url

    category_locale = next((translations[lang] for lang in ("zh", "en")
                            if isinstance(translations.get(lang), dict)), {})
    payload["category"] = normalize_article_category(
        payload.get("category"),
        category_locale.get("title", ""),
    )
    return payload


def normalize_usage_metrics(usage: Optional[dict]) -> dict:
    usage = usage or {}
    prompt_tokens = int(usage.get("prompt_tokens") or usage.get("input_tokens") or 0)
    completion_tokens = int(
        usage.get("completion_tokens") or usage.get("output_tokens") or 0
    )
    total_tokens = int(
        usage.get("total_tokens") or (prompt_tokens + completion_tokens)
    )
    details = usage.get("prompt_tokens_details") or {}
    cached_tokens = int(
        details.get("cached_tokens")
        or usage.get("cached_tokens")
        or usage.get("cache_read_input_tokens")
        or usage.get("prompt_cache_hit_tokens")
        or 0
    )
    return {
        "prompt_tokens": prompt_tokens,
        "completion_tokens": completion_tokens,
        "total_tokens": total_tokens,
        "cached_tokens": cached_tokens,
    }
