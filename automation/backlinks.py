"""Backlink outreach helpers for AnimePulse.

The module is Chinese-first and safe by default:
- Generate Chinese outreach copy for selected platforms.
- Store platform credentials in a local JSON secret file or read environment variables.
- Never expose saved secrets through admin APIs.
- Only auto-publish when credentials and an explicit adapter are configured.
"""
from __future__ import annotations

import base64
import html
import json
import os
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterable

import requests

from seo_indexer import article_url_for_slug
from feature_flags import enabled


SITE_URL = os.environ.get("SITE_URL", "https://example.com").rstrip("/")
STATE_PATH = Path(os.environ.get(
    "BACKLINK_STATE_PATH",
    str(Path(__file__).with_name("backlink_campaigns.json")),
))
GITHUB_README_START = "<!-- AnimePulse backlink:start -->"
GITHUB_README_END = "<!-- AnimePulse backlink:end -->"


BACKLINK_PLATFORMS = [
    {
        "id": "blogger",
        "name": "Blogger",
        "mode": "auto_post",
        "required_env": ["BLOGGER_CLIENT_ID", "BLOGGER_CLIENT_SECRET", "BLOGGER_BLOG_ID", "BLOGGER_REFRESH_TOKEN"],
        "optional_env": ["BLOGGER_PUBLISH_ADAPTER"],
        "risk": "low",
    },
    {
        "id": "medium",
        "name": "Medium",
        "mode": "auto_post",
        "required_env": ["MEDIUM_INTEGRATION_TOKEN", "MEDIUM_AUTHOR_ID"],
        "optional_env": ["MEDIUM_PUBLISH_ADAPTER"],
        "risk": "medium",
    },
    {
        "id": "x",
        "name": "X / Twitter",
        "mode": "auto_post",
        "required_env": ["X_API_KEY", "X_API_SECRET", "X_ACCESS_TOKEN"],
        "optional_env": ["X_PUBLISH_ADAPTER"],
        "risk": "medium",
    },
    {
        "id": "reddit",
        "name": "Reddit",
        "mode": "draft_only",
        "required_env": ["REDDIT_CLIENT_ID", "REDDIT_CLIENT_SECRET", "REDDIT_USERNAME"],
        "optional_env": [],
        "risk": "high",
    },
    {
        "id": "github",
        "name": "GitHub Profile / README",
        "mode": "auto_post",
        "required_env": ["GITHUB_TOKEN", "GITHUB_BACKLINK_REPO"],
        "optional_env": ["GITHUB_PUBLISH_ADAPTER"],
        "risk": "low",
    },
    {
        "id": "pinterest",
        "name": "Pinterest",
        "mode": "auto_post",
        "required_env": ["PINTEREST_ACCESS_TOKEN", "PINTEREST_BOARD_ID"],
        "optional_env": ["PINTEREST_PUBLISH_ADAPTER"],
        "risk": "medium",
    },
]


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _secret_path() -> Path:
    return Path(os.environ.get(
        "BACKLINK_SECRET_PATH",
        str(Path(__file__).with_name("backlink_secrets.json")),
    ))


def _load_saved_secrets() -> dict:
    path = _secret_path()
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _write_saved_secrets(data: dict) -> None:
    path = _secret_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _config_value(name: str) -> str:
    value = os.environ.get(name)
    if value:
        return value
    saved = _load_saved_secrets()
    value = saved.get(name)
    return str(value or "")


def _safe_text(value, limit=240) -> str:
    text = re.sub(r"\s+", " ", str(value or "")).strip()
    return text[:limit]


def _translation_value(article: dict, key: str, lang="zh") -> str:
    translations = article.get("translations")
    if isinstance(translations, dict):
        preferred = translations.get(lang)
        if isinstance(preferred, dict) and preferred.get(key):
            return _safe_text(preferred.get(key), 260)
        zh = translations.get("zh")
        if isinstance(zh, dict) and zh.get(key):
            return _safe_text(zh.get(key), 260)
        en = translations.get("en")
        if isinstance(en, dict) and en.get(key):
            return _safe_text(en.get(key), 260)
    return ""


def _article_title(article: dict, lang="zh") -> str:
    translated = _translation_value(article, "title", lang=lang)
    if translated:
        return _safe_text(translated, 180)
    return _safe_text(article.get("title") or article.get("slug"), 180)


def _article_excerpt(article: dict, lang="zh") -> str:
    translated = (
        _translation_value(article, "excerpt", lang=lang)
        or _translation_value(article, "meta_description", lang=lang)
    )
    if translated:
        return _safe_text(translated, 260)
    return _safe_text(article.get("excerpt") or article.get("meta_description"), 260)


def _article_url(article: dict, lang="zh") -> str:
    slug = _safe_text(article.get("slug"), 255)
    return article_url_for_slug(slug, lang=lang)


def _platform_by_id(platform_id: str) -> dict | None:
    return next((platform for platform in BACKLINK_PLATFORMS if platform["id"] == platform_id), None)


def _missing_credentials(platform: dict) -> list[str]:
    return [name for name in platform["required_env"] if not _config_value(name)]


def _platform_status(platform: dict) -> dict:
    missing = _missing_credentials(platform)
    fields = []
    for name in platform["required_env"] + platform.get("optional_env", []):
        fields.append({
            "name": name,
            "required": name in platform["required_env"],
            "configured": bool(_config_value(name)),
        })
    return {
        **platform,
        "configured": len(missing) == 0 and platform["mode"] != "draft_only",
        "missing": missing,
        "fields": fields,
    }


def build_backlink_config() -> dict:
    return {
        "success": True,
        "site": SITE_URL,
        "strategy": "chinese_first_compliant_auto_outreach",
        "publishEnabled": enabled("BACKLINK_PUBLISH_ENABLED"),
        "platforms": [_platform_status(platform) for platform in BACKLINK_PLATFORMS],
    }


def save_platform_config(platform_id: str, values: dict) -> dict:
    platform = _platform_by_id(platform_id)
    if not platform:
        raise ValueError("Unknown backlink platform")
    if not isinstance(values, dict):
        raise ValueError("Config values must be an object")

    allowed = set(platform["required_env"] + platform.get("optional_env", []))
    sanitized = {}
    for key, value in values.items():
        if key not in allowed:
            raise ValueError(f"Unsupported config key: {key}")
        text = str(value or "").strip()
        if len(text) > 5000:
            raise ValueError(f"Config value too long: {key}")
        if text:
            sanitized[key] = text

    saved = _load_saved_secrets()
    saved.update(sanitized)
    _write_saved_secrets(saved)
    return _platform_status(platform)


def _candidate_score(article: dict) -> int:
    score = 0
    if article.get("coverImage") or article.get("cover_image"):
        score += 20
    if article.get("date"):
        score += 20
    excerpt = _article_excerpt(article)
    if len(excerpt) >= 80:
        score += 20
    title = _article_title(article)
    if 25 <= len(title) <= 100:
        score += 20
    if article.get("category"):
        score += 10
    if article.get("slug"):
        score += 10
    return score


def pick_backlink_candidates(articles: Iterable[dict], limit=20, lang="zh") -> list[dict]:
    candidates = []
    for article in articles or []:
        slug = article.get("slug")
        if not slug:
            continue
        candidates.append({
            "slug": slug,
            "title": _article_title(article, lang=lang),
            "excerpt": _article_excerpt(article, lang=lang),
            "category": article.get("category") or "News",
            "date": article.get("date") or "",
            "coverImage": article.get("coverImage") or article.get("cover_image") or "",
            "url": _article_url(article, lang=lang),
            "score": _candidate_score(article),
        })
    candidates.sort(key=lambda item: (item["score"], item["date"], item["slug"]), reverse=True)
    return candidates[: max(1, min(int(limit or 20), 100))]


def _draft_for_platform(platform_id: str, article: dict) -> dict:
    title = _article_title(article)
    excerpt = _article_excerpt(article)
    url = article.get("url") or _article_url(article, lang="zh")

    if platform_id == "blogger":
        return {
            "title": f"动漫资讯速递：{title}",
            "body": (
                f"快速看点：{title}\n\n"
                f"{excerpt}\n\n"
                f"阅读全文：{url}\n\n"
                "AnimePulse 会持续整理新番、漫画、预告片和行业动态。"
            ),
        }
    if platform_id == "medium":
        return {
            "title": f"AnimePulse 观察：{title}",
            "body": (
                f"{title}\n\n"
                f"{excerpt}\n\n"
                "这是一条面向动漫读者的简短资讯索引，适合关注新番播出、PV、声优与制作动态的用户继续阅读。\n\n"
                f"原文链接：{url}"
            ),
        }
    if platform_id == "x":
        body = f"{title}\n\n{excerpt[:90]}\n\n{url}\n\n#动漫 #新番 #AnimePulse"
        return {"title": title, "body": body[:280]}
    if platform_id == "reddit":
        return {
            "title": title,
            "body": (
                f"看到一条值得讨论的动漫资讯：{title}\n\n"
                f"{excerpt}\n\n"
                f"你怎么看这个消息？\n\n来源：{url}"
            ),
        }
    if platform_id == "github":
        return {
            "title": title,
            "body": f"- [{title}]({url}) - {excerpt}",
        }
    if platform_id == "pinterest":
        return {
            "title": title[:100],
            "body": f"{excerpt}\n\n更多动漫资讯：{url}",
        }
    return {"title": title, "body": f"{title}\n{url}"}


def build_campaign_draft(article: dict, platforms: list[str] | None = None) -> dict:
    selected = platforms or [platform["id"] for platform in BACKLINK_PLATFORMS]
    allowed = {platform["id"] for platform in BACKLINK_PLATFORMS}
    drafts = {
        platform_id: _draft_for_platform(platform_id, article)
        for platform_id in selected
        if platform_id in allowed
    }
    return {
        "id": f"{_safe_text(article.get('slug'), 180)}-{int(datetime.now().timestamp())}",
        "article": {
            "slug": article.get("slug"),
            "title": _article_title(article),
            "url": article.get("url") or _article_url(article, lang="zh"),
            "category": article.get("category") or "News",
        },
        "drafts": drafts,
        "status": "draft",
        "publish_results": {},
        "created_at": _now_iso(),
        "updated_at": _now_iso(),
    }


def load_campaigns() -> list[dict]:
    if not STATE_PATH.exists():
        return []
    try:
        data = json.loads(STATE_PATH.read_text(encoding="utf-8"))
        if isinstance(data, list):
            return data
    except Exception:
        return []
    return []


def save_campaign(campaign: dict) -> dict:
    campaigns = load_campaigns()
    campaigns.insert(0, campaign)
    STATE_PATH.parent.mkdir(parents=True, exist_ok=True)
    STATE_PATH.write_text(json.dumps(campaigns[:500], ensure_ascii=False, indent=2), encoding="utf-8")
    return campaign


def update_campaign_status(campaign_id: str, status: str) -> dict | None:
    allowed = {"draft", "ready", "approved", "publishing", "published", "partial", "failed", "skipped"}
    if status not in allowed:
        raise ValueError("Invalid backlink campaign status")
    campaigns = load_campaigns()
    for campaign in campaigns:
        if campaign.get("id") == campaign_id:
            campaign["status"] = status
            campaign["updated_at"] = _now_iso()
            STATE_PATH.write_text(json.dumps(campaigns, ensure_ascii=False, indent=2), encoding="utf-8")
            return campaign
    return None


def _github_headers() -> dict:
    return {
        "Authorization": f"Bearer {_config_value('GITHUB_TOKEN')}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "AnimePulse-backlink-outreach",
    }


def _github_readme_api_url(repo: str) -> str:
    return f"https://api.github.com/repos/{repo}/contents/README.md"


def _decode_github_content(content: str) -> str:
    if not content:
        return ""
    return base64.b64decode(content.encode("utf-8")).decode("utf-8", "replace")


def _github_backlink_entry(draft: dict) -> str:
    title = _safe_text(draft.get("title"), 180)
    body = str(draft.get("body") or "")
    match = re.search(r"\[([^\]]+)\]\((https?://[^)]+)\)", body)
    if match:
        title = _safe_text(match.group(1), 180) or title
        url = match.group(2).strip()
        excerpt_source = body.replace(match.group(0), "", 1)
    else:
        urls = re.findall(r"https?://\S+", body)
        url = urls[0].rstrip(").,，。") if urls else SITE_URL
        excerpt_source = body.replace(url, "")
    excerpt_source = re.sub(r"^\s*(?:[-–—|:：]\s*)+", "", excerpt_source.strip())
    excerpt_source = re.sub(r"\s*(?:[-–—|:：]\s*)+$", "", excerpt_source.strip())
    excerpt = _safe_text(excerpt_source, 180)
    suffix = f" - {excerpt}" if excerpt else ""
    return f"- [{title}]({url}){suffix}"


def _blogger_post_content(draft: dict) -> str:
    title = _safe_text(draft.get("title"), 180)
    body = str(draft.get("body") or "")
    url_match = re.search(r"https?://\S+", body)
    article_url = (url_match.group(0).rstrip(").,，。") if url_match else SITE_URL)
    summary = body.replace(article_url, "")
    summary = re.sub(r"^\s*(?:[-–—|:：]\s*)+", "", summary.strip())
    summary = _safe_text(summary, 700)
    return (
        f"<p>{html.escape(summary)}</p>\n"
        f"<p><strong>阅读全文：</strong> "
        f"<a href=\"{html.escape(article_url, quote=True)}\">{html.escape(title)}</a></p>\n"
        "<p>更多动漫资讯、排行榜与预告片整理，请访问 AnimePulse。</p>"
    )

def _blogger_post_content(draft: dict) -> str:
    title = _safe_text(draft.get("title"), 180)
    body = str(draft.get("body") or "")
    url_match = re.search(r"https?://\S+", body)
    article_url = (url_match.group(0).rstrip(").,，。?") if url_match else SITE_URL)
    summary = body.replace(article_url, "")
    summary = re.sub(r"^\s*(?:[-:：\s])+", "", summary.strip())
    summary = _safe_text(summary, 700)
    read_label = "\u9605\u8bfb\u5168\u6587\uff1a"
    more_text = (
        "\u66f4\u591a\u52a8\u6f2b\u8d44\u8baf\u3001\u6392\u884c\u699c"
        "\u4e0e\u9884\u544a\u7247\u6574\u7406\uff0c\u8bf7\u8bbf\u95ee AnimePulse\u3002"
    )
    return (
        f"<p>{html.escape(summary)}</p>\n"
        f"<p><strong>{read_label}</strong> "
        f"<a href=\"{html.escape(article_url, quote=True)}\">{html.escape(title)}</a></p>\n"
        f"<p>{more_text}</p>"
    )


def _request_blogger_access_token() -> tuple[str | None, dict | None]:
    response = requests.post(
        "https://oauth2.googleapis.com/token",
        data={
            "client_id": _config_value("BLOGGER_CLIENT_ID"),
            "client_secret": _config_value("BLOGGER_CLIENT_SECRET"),
            "refresh_token": _config_value("BLOGGER_REFRESH_TOKEN"),
            "grant_type": "refresh_token",
        },
        timeout=20,
    )
    if response.status_code != 200:
        return None, {
            "status": "failed",
            "reason": f"blogger_token_failed:{response.status_code}",
            "message": _safe_text(response.text, 240),
        }
    token = (response.json() or {}).get("access_token")
    if not token:
        return None, {
            "status": "failed",
            "reason": "blogger_token_missing",
            "message": "Google OAuth 没有返回 access_token。",
        }
    return token, None


def _publish_to_blogger_api(draft: dict) -> dict:
    token, error = _request_blogger_access_token()
    if error:
        return error
    blog_id = _config_value("BLOGGER_BLOG_ID")
    response = requests.post(
        f"https://www.googleapis.com/blogger/v3/blogs/{blog_id}/posts/",
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": "application/json",
            "Content-Type": "application/json",
        },
        json={
            "title": _safe_text(draft.get("title"), 180),
            "content": _blogger_post_content(draft),
            "labels": ["AnimePulse", "动漫资讯"],
        },
        timeout=30,
    )
    if response.status_code not in {200, 201}:
        return {
            "status": "failed",
            "reason": f"blogger_post_failed:{response.status_code}",
            "message": _safe_text(response.text, 240),
        }
    data = response.json() or {}
    return {
        "status": "published",
        "reason": "blogger_api",
        "message": "已发布到 Blogger。",
        "url": data.get("url") or data.get("selfLink") or "",
        "title": draft.get("title", ""),
    }


def _merge_github_readme(existing: str, draft: dict, limit=80) -> str:
    entry = _github_backlink_entry(draft)
    managed_body = "## AnimePulse links\n\n" + entry
    if GITHUB_README_START in existing and GITHUB_README_END in existing:
        before, rest = existing.split(GITHUB_README_START, 1)
        block, after = rest.split(GITHUB_README_END, 1)
        old_entries = [
            line.strip()
            for line in block.splitlines()
            if line.strip().startswith("- [") and "](" in line and "[]()" not in line
        ]
        entries = [entry]
        for old in old_entries:
            if old not in entries:
                entries.append(old)
        managed_body = "## AnimePulse links\n\n" + "\n".join(entries[:limit])
        return f"{before.rstrip()}\n\n{GITHUB_README_START}\n{managed_body}\n{GITHUB_README_END}{after}"
    base = existing.strip() or "# AnimePulse Links"
    return f"{base}\n\n{GITHUB_README_START}\n{managed_body}\n{GITHUB_README_END}\n"


def _publish_to_github_readme(draft: dict) -> dict:
    repo = _config_value("GITHUB_BACKLINK_REPO").strip()
    if "/" not in repo:
        return {
            "status": "failed",
            "reason": "invalid_github_repo",
            "message": "GitHub 仓库格式需要是 owner/repo。",
        }
    url = _github_readme_api_url(repo)
    headers = _github_headers()
    try:
        current = requests.get(url, headers=headers, timeout=15)
        sha = None
        existing = ""
        if current.status_code == 200:
            payload = current.json()
            sha = payload.get("sha")
            existing = _decode_github_content(payload.get("content", ""))
        elif current.status_code != 404:
            return {
                "status": "failed",
                "reason": f"github_read_failed:{current.status_code}",
                "message": _safe_text(current.text, 240),
            }

        readme = _merge_github_readme(existing, draft)
        update_payload = {
            "message": "Update AnimePulse backlink links",
            "content": base64.b64encode(readme.encode("utf-8")).decode("ascii"),
        }
        if sha:
            update_payload["sha"] = sha
        updated = requests.put(url, headers=headers, json=update_payload, timeout=20)
        if updated.status_code not in {200, 201}:
            return {
                "status": "failed",
                "reason": f"github_write_failed:{updated.status_code}",
                "message": _safe_text(updated.text, 240),
            }
        data = updated.json()
        return {
            "status": "published",
            "reason": "github_readme",
            "message": "已更新 GitHub README 外链区块。",
            "url": ((data.get("content") or {}).get("html_url") or f"https://github.com/{repo}"),
            "title": draft.get("title", ""),
        }
    except requests.RequestException as exc:
        return {
            "status": "failed",
            "reason": "github_request_error",
            "message": _safe_text(exc, 240),
        }


def _publish_to_configured_platform(platform: dict, draft: dict) -> dict:
    adapter = _config_value(f"{platform['id'].upper()}_PUBLISH_ADAPTER").strip().lower()
    if platform["id"] == "blogger" and adapter == "blogger_api":
        return _publish_to_blogger_api(draft)
    if platform["id"] == "github" and adapter == "github_readme":
        return _publish_to_github_readme(draft)
    if adapter not in {"manual_webhook", "dry_run"}:
        return {
            "status": "skipped",
            "reason": "adapter_not_configured",
            "message": "API 凭据已配置，但还没有启用该平台的发布适配器。",
        }
    if adapter == "dry_run":
        return {
            "status": "dry_run",
            "reason": "dry_run",
            "message": "已模拟自动发布，未向第三方平台提交。",
            "title": draft.get("title", ""),
        }
    return {
        "status": "queued",
        "reason": "manual_webhook",
        "message": "已进入外部发布适配器队列。",
        "title": draft.get("title", ""),
    }


def publish_campaign(campaign: dict, platforms: list[str] | None = None) -> dict:
    if not enabled("BACKLINK_PUBLISH_ENABLED"):
        return {
            "success": False,
            "status": "skipped",
            "reason": "feature_disabled",
            "results": {},
            "updated_at": _now_iso(),
        }
    if campaign.get("status") != "approved":
        return {
            "success": False,
            "status": "skipped",
            "reason": "campaign_not_approved",
            "results": {},
            "updated_at": _now_iso(),
        }
    selected = platforms or list((campaign.get("drafts") or {}).keys())
    results = {}
    for platform_id in selected:
        platform = _platform_by_id(platform_id)
        draft = (campaign.get("drafts") or {}).get(platform_id)
        if not platform or not draft:
            continue
        if platform.get("mode") == "draft_only":
            results[platform_id] = {
                "status": "skipped",
                "reason": "draft_only_platform",
                "message": "该平台不建议自动发帖，请人工选择社区并遵守版规。",
            }
            continue
        missing = _missing_credentials(platform)
        if missing:
            results[platform_id] = {
                "status": "skipped",
                "reason": f"missing_credentials:{','.join(missing)}",
                "message": "缺少 API/账号配置，已跳过。",
            }
            continue
        results[platform_id] = _publish_to_configured_platform(platform, draft)

    success_statuses = {"queued", "published", "dry_run"}
    successful = [item for item in results.values() if item.get("status") in success_statuses]
    skipped = [item for item in results.values() if item.get("status") == "skipped"]
    if successful and skipped:
        status = "partial"
    elif successful:
        status = "published" if any(item.get("status") == "published" for item in successful) else "publishing"
    else:
        status = "partial"
    return {
        "success": bool(successful) and not skipped,
        "status": status,
        "results": results,
        "updated_at": _now_iso(),
    }


def publish_saved_campaign(campaign_id: str, platforms: list[str] | None = None) -> dict | None:
    campaigns = load_campaigns()
    for campaign in campaigns:
        if campaign.get("id") == campaign_id:
            result = publish_campaign(campaign, platforms=platforms)
            campaign["status"] = result["status"]
            campaign["publish_results"] = result["results"]
            campaign["updated_at"] = result["updated_at"]
            STATE_PATH.write_text(json.dumps(campaigns, ensure_ascii=False, indent=2), encoding="utf-8")
            return {"campaign": campaign, **result}
    return None
