"""

FastAPI Server for Anime SEO Admin Dashboard.

Replaces api-server.js (Express).



Run with:  python automation/api_server.py

"""

import sys

import os

import math

import html

import json

import re

from datetime import datetime, timezone
from email.utils import formataddr
from urllib.parse import quote



# Ensure the automation directory is on sys.path so sibling modules resolve

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))



import requests

from fastapi import FastAPI, HTTPException, Request, Depends, Header, BackgroundTasks, Query

from fastapi.middleware.cors import CORSMiddleware

from fastapi.staticfiles import StaticFiles

from fastapi.responses import PlainTextResponse, Response, HTMLResponse, JSONResponse, RedirectResponse, StreamingResponse

from slowapi import Limiter, _rate_limit_exceeded_handler

from slowapi.util import get_remote_address

from slowapi.errors import RateLimitExceeded

import uvicorn



from database import get_connection, release_connection, init_db

from publisher import (

    load_articles, load_article_summaries, load_indexing_article_summaries,
    clear_indexing_article_summaries_cache, load_articles_by_slugs, save_draft, publish_article,

    unpublish_article, delete_article, get_drafts, get_article,

    increment_article_views, search_articles,
    publish_draft_fresh, public_article_payload, update_article_fields,
    publish_scheduler_loop,
)
from article_locale_policy import SUPPORTED_LANGS, article_locale_state
from section_index_policy import (
    ANIME_ROUTE_LANGS,
    SECTION_DEFINITIONS,
    indexable_section_langs,
)

from generator import AIGenerator

from auth import (

    admin_login as auth_admin_login,

    verify_jwt,

    create_user_session_jwt,

    verify_user_session,

    verify_google_token,

)

from security import is_disallowed_public_path



from dotenv import load_dotenv

load_dotenv(override=True)



app = FastAPI(title="Anime SEO API")


@app.get('/healthz', include_in_schema=False)
def healthz():
    return {'status': 'ok'}





@app.middleware("http")

async def block_sensitive_public_paths(request: Request, call_next):

    if is_disallowed_public_path(request.url.path):

        return PlainTextResponse("Not found", status_code=404, headers={"Cache-Control": "no-store"})

    return await call_next(request)



# ==================== Rate Limiter ====================

limiter = Limiter(key_func=get_remote_address)

app.state.limiter = limiter

app.add_exception_handler(RateLimitExceeded, _rate_limit_exceeded_handler)



# CORS — read allowed origins from environment variable

ALLOWED_ORIGINS = os.environ.get("ALLOWED_ORIGINS", "http://localhost:5173,http://localhost:3001").split(",")

ALLOWED_ORIGINS = [o.strip() for o in ALLOWED_ORIGINS if o.strip()]



app.add_middleware(

    CORSMiddleware,

    allow_origins=ALLOWED_ORIGINS,

    allow_credentials=True,

    allow_methods=["*"],

    allow_headers=["*"],

)



PORT = int(os.environ.get("PORT", 3001))

API_HOST = os.environ.get("API_HOST", "127.0.0.1")

SITE_URL = os.environ.get("SITE_URL", "https://example.com")

APP_ENV = os.environ.get("APP_ENV", "development")
_PUBLIC_DIR = os.path.realpath(
    os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "public")
)


def _resolve_public_txt_path(filename: str):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,128}", filename or ""):
        return None
    filepath = os.path.realpath(os.path.join(_PUBLIC_DIR, f"{filename}.txt"))
    try:
        if os.path.commonpath((_PUBLIC_DIR, filepath)) != _PUBLIC_DIR:
            return None
    except ValueError:
        return None
    return filepath
EMAIL_FROM_NAME = os.environ.get("EMAIL_FROM_NAME", "AnimePulse")

EMAIL_FROM_ADDRESS = os.environ.get("EMAIL_FROM_ADDRESS", "info@example.com")

CONTACT_TO_ADDRESS = os.environ.get("CONTACT_TO_ADDRESS", EMAIL_FROM_ADDRESS)

RESEND_API_KEY = os.environ.get("RESEND_API_KEY", "")

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")





def get_email_from_header():

    return formataddr((EMAIL_FROM_NAME, EMAIL_FROM_ADDRESS))





def _normalize_email(value):

    email = str(value or "").strip().lower()

    if not EMAIL_RE.match(email):

        raise HTTPException(status_code=400, detail="Invalid email address")

    return email





def _plain_to_html(text):

    return html.escape(text or "").replace("\n", "<br>")





def build_subscription_email_payload(email):

    return {

        "from": get_email_from_header(),

        "to": [email],

        "subject": "Welcome to AnimePulse",

        "html": (

            "<p>Thanks for subscribing to AnimePulse.</p>"

            f'<p>You will receive anime news, reviews and rankings from <a href="{SITE_URL}">{SITE_URL}</a>.</p>'

        ),

        "text": f"Thanks for subscribing to AnimePulse.\n\nVisit: {SITE_URL}",

    }





def build_contact_email_payload(name, email, message_type, message):

    safe_name = str(name or "Reader").strip()[:80]

    safe_type = str(message_type or "General").strip()[:80]

    safe_message = str(message or "").strip()[:4000]

    subject = f"AnimePulse contact: {safe_type}"

    text = (

        f"Name: {safe_name}\n"

        f"Email: {email}\n"

        f"Type: {safe_type}\n\n"

        f"{safe_message}"

    )

    return {

        "from": get_email_from_header(),

        "to": [CONTACT_TO_ADDRESS],

        "reply_to": [email],

        "subject": subject,

        "html": (

            f"<p><strong>Name:</strong> {_plain_to_html(safe_name)}</p>"

            f"<p><strong>Email:</strong> {_plain_to_html(email)}</p>"

            f"<p><strong>Type:</strong> {_plain_to_html(safe_type)}</p>"

            f"<p>{_plain_to_html(safe_message)}</p>"

        ),

        "text": text,

    }





def send_resend_email(payload):

    if not RESEND_API_KEY:

        print("Resend API key is not configured; email was not sent.")

        return False



    try:

        resp = requests.post(

            "https://api.resend.com/emails",

            json=payload,

            headers={

                "Authorization": f"Bearer {RESEND_API_KEY}",

                "Content-Type": "application/json",

            },

            timeout=15,

        )

        if resp.status_code >= 400:

            print(f"Resend email failed: {resp.status_code} {resp.text[:500]}")

            return False

        return True

    except Exception as e:

        print(f"Resend email failed: {e}")

        return False





# ==================== Admin Auth Dependency ====================



async def require_admin(authorization: str = Header(None)):

    """FastAPI 依赖注入：验证请求的 JWT Token，拒绝非管理员"""

    if not authorization:

        raise HTTPException(status_code=401, detail="未提供认证令牌")



    token = authorization

    if token.startswith("Bearer "):

        token = token[7:]



    payload = verify_jwt(token)

    if payload is None:

        raise HTTPException(status_code=401, detail="令牌无效或已过期，请重新登录")



    if payload.get("role") != "admin":

        raise HTTPException(status_code=403, detail="权限不足：需要管理员角色")



    return payload





async def require_user(authorization: str = Header(None)):

    """验证普通用户的 session JWT，返回用户信息包括真实的 user_id"""

    if not authorization:

        raise HTTPException(status_code=401, detail="请先登录")



    token = authorization

    if token.startswith("Bearer "):

        token = token[7:]



    payload = verify_user_session(token)

    if payload is None:

        raise HTTPException(status_code=401, detail="登录已过期，请重新登录")



    return payload







# ==================== 启动阶段 (Startup) ====================

@app.on_event("startup")

def on_startup():

    """服务器启动时自动初始化数据库表结构"""

    import asyncio

    async def run_init_db():

        try:

            await asyncio.to_thread(init_db)

        except Exception as e:

            print(f"初始化数据库失败: {e}")



    if os.environ.get("ENABLE_STARTUP_DB_INIT", "0") == "1":

        asyncio.create_task(run_init_db())



    # 启动定时清理任务 (后台运行)

    import asyncio

    async def scheduled_cleanup():

        from cleanup_images import cleanup_orphaned_images

        while True:

            # 每天执行一次 (24小时)

            await asyncio.sleep(86400)

            try:

                print("Running automated image cleanup...")

                cleanup_orphaned_images(retention_hours=72)

            except Exception as e:

                print(f"Automated cleanup failed: {e}")

                

    asyncio.create_task(scheduled_cleanup())

    scheduler_task = getattr(app.state, "publish_scheduler_task", None)
    if os.getenv('ENABLE_PUBLISH_SCHEDULER', '1') == '1' and (scheduler_task is None or scheduler_task.done()):
        async def start_editorial_runtime():
            import editorial_runtime as runtime
            try:
                await asyncio.to_thread(runtime.activate)
            except Exception as exc:
                print('Editorial migration/readiness check failed ('+type(exc).__name__+'); publisher disabled')
                return
            from editorial_discovery import maintenance_loop
            app.state.editorial_maintenance_task = asyncio.create_task(maintenance_loop())
            await publish_scheduler_loop()
        app.state.publish_scheduler_task = asyncio.create_task(start_editorial_runtime())

    if os.environ.get("ENABLE_IN_APP_CACHE_WARM", "0") == "1":

        asyncio.create_task(_warm_public_memory_caches_after_startup())



@app.on_event("shutdown")
async def on_shutdown():
    import asyncio
    maintenance = getattr(app.state,'editorial_maintenance_task',None)
    if maintenance is not None:
        maintenance.cancel()
        try: await maintenance
        except asyncio.CancelledError: pass
        app.state.editorial_maintenance_task = None
    task = getattr(app.state, "publish_scheduler_task", None)
    if task is not None:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass
        finally:
            app.state.publish_scheduler_task = None


# ==================== 文章管理相关 API (Articles API) ====================



# ── Server-side short-TTL cache to avoid hammering the DB on every request ──

import time as _time

# Public article list cache.
_articles_cache: dict = {"data": None, "ts": 0.0}
_ARTICLES_TTL = int(os.environ.get("ARTICLES_CACHE_TTL", "300"))

_article_detail_cache = {}

_ARTICLE_DETAIL_TTL = int(os.environ.get("ARTICLE_DETAIL_CACHE_TTL", "300"))

_ARTICLE_DETAIL_CACHE_MAX = int(os.environ.get("ARTICLE_DETAIL_CACHE_MAX", "256"))

_ARTICLE_DETAIL_WARM_LIMIT = int(os.environ.get("ARTICLE_DETAIL_WARM_LIMIT", "12"))

_public_endpoint_cache = {}

_PUBLIC_ENDPOINT_TTL = 300  # seconds

_SITEMAP_TTL = 600  # seconds

_SITEMAP_CACHE_CONTROL = "public, max-age=300, s-maxage=3600, stale-while-revalidate=86400"

_SITEMAP_LANGS = ("en", "zh", "ja", "ko")
_SITEMAP_HREFLANGS = {"en": "en", "zh": "zh-CN", "ja": "ja", "ko": "ko"}

_PUBLIC_ARTICLE_CACHE_CONTROL = "public, max-age=300, s-maxage=900, stale-while-revalidate=1800"


def _content_cache_control(default):
    return 'no-store' if os.getenv('PUBLIC_CACHE_REDIS_URL') else default




def _cached_public_payload(key, ttl, factory):

    now = _time.monotonic()

    cached = _public_endpoint_cache.get(key)

    if cached and now - cached["ts"] <= ttl:

        return cached["data"]



    data = factory()

    _public_endpoint_cache[key] = {"data": data, "ts": now}

    return data





def _get_cached_article_detail(slug):

    cached = _article_detail_cache.get(slug)

    if not cached:

        return None

    if _time.monotonic() - cached["ts"] > _ARTICLE_DETAIL_TTL:

        _article_detail_cache.pop(slug, None)

        return None

    return cached["data"]





def _set_cached_article_detail(slug, article):

    if len(_article_detail_cache) >= _ARTICLE_DETAIL_CACHE_MAX:

        oldest_slug = min(_article_detail_cache, key=lambda key: _article_detail_cache[key]["ts"])

        _article_detail_cache.pop(oldest_slug, None)

    _article_detail_cache[slug] = {"data": article, "ts": _time.monotonic()}





def _schedule_article_view_increment(slug, background_tasks=None):

    if background_tasks:

        background_tasks.add_task(increment_article_views, slug)

    else:

        increment_article_views(slug)





def _warm_public_memory_caches():

    """Prime the hottest public caches so the first real visitor avoids cold DB work."""

    warmed = {"articles": 0, "article_details": 0, "home": 0, "endpoints": 0}

    summaries = []

    try:

        summaries = load_article_summaries()

        _articles_cache["data"] = summaries

        _articles_cache["ts"] = _time.monotonic()

        warmed["articles"] = len(summaries or [])

    except Exception as e:

        print(f"Article summary warm failed: {e}")



    warm_slugs = []

    for summary in (summaries or [])[:_ARTICLE_DETAIL_WARM_LIMIT]:

        slug = summary.get("slug") if isinstance(summary, dict) else None

        if not slug:

            continue

        warm_slugs.append(slug)



    try:

        for article in load_articles_by_slugs(warm_slugs):

            slug = article.get("slug") if isinstance(article, dict) else None

            if slug:

                _set_cached_article_detail(slug, article)

                warmed["article_details"] += 1

    except Exception as e:

        print(f"Article detail batch warm failed: {e}")



    for slug in warm_slugs:

        if _get_cached_article_detail(slug):

            continue

        try:

            article = get_article(slug, track_view=False)

            if article:

                _set_cached_article_detail(slug, article)

                warmed["article_details"] += 1

        except Exception as e:

            print(f"Article detail warm failed [{slug}]: {e}")



    try:

        from ssr_renderer import render_home_page

        for lang in ("zh", "en", "ja", "ko"):

            if render_home_page(lang, summaries):

                warmed["home"] += 1

    except Exception as e:

        print(f"Home SSR warm failed: {e}")



    for name, fn in (

        ("trending", api_get_trending),

        ("featured-videos", api_get_featured_videos),

    ):

        try:

            fn()

            warmed["endpoints"] += 1

        except Exception as e:

            print(f"{name} warm failed: {e}")



    print(f"Public memory caches warmed: {warmed}")

    return warmed





async def _warm_public_memory_caches_after_startup(delay=1.0):

    import asyncio

    await asyncio.sleep(delay)

    await asyncio.to_thread(_warm_public_memory_caches)





def _clear_articles_cache():

    _articles_cache["data"] = None

    _articles_cache["ts"] = 0.0

    _article_detail_cache.clear()

    _public_endpoint_cache.clear()

    clear_indexing_article_summaries_cache()

    try:

        from ssr_renderer import clear_ssr_cache

        clear_ssr_cache()

    except Exception:

        pass





def _summary_translations(translations):

    if not isinstance(translations, dict):

        return {}



    result = {}

    for lang in ("en", "zh", "ja", "ko"):

        values = translations.get(lang)

        if not isinstance(values, dict):

            continue



        summary = {}

        title = values.get("title")

        excerpt = values.get("excerpt") or values.get("meta_description")

        if title:

            summary["title"] = title

        if excerpt:

            summary["excerpt"] = excerpt

        if summary:

            result[lang] = summary

    return result



@app.get("/api/articles")

def api_get_articles(
    limit: int = Query(60, ge=1, le=60),
    page: int = Query(1, ge=1),
    categories: str = "",
):

    """获取所有已发布的文章列表（带 30s 内存缓存）"""

    category_filter = [
        value.strip()
        for value in (categories or "").split(",")
        if value.strip()
    ]
    offset = (page - 1) * limit
    is_default_request = not category_filter and page == 1 and limit == 60
    now = _time.monotonic()

    if os.getenv('PUBLIC_CACHE_REDIS_URL') and is_default_request:
        from public_cache import cached

        articles = cached('articles:default', _ARTICLES_TTL, load_article_summaries)
    elif is_default_request:
        if _articles_cache["data"] is None or now - _articles_cache["ts"] > _ARTICLES_TTL:
            _articles_cache["data"] = load_article_summaries()
            _articles_cache["ts"] = now
        articles = _articles_cache["data"]
    else:
        articles = load_article_summaries(limit, offset, category_filter or None)

    from fastapi.responses import JSONResponse

    return JSONResponse(

        content={"success": True, "articles": articles},

        headers={"Cache-Control": _content_cache_control(_PUBLIC_ARTICLE_CACHE_CONTROL)}
    )





@app.get("/api/search")

def api_search_articles(q: str = "", lang: str = "zh", limit: int = 30):

    """Search published article summaries for the public site search."""

    query = (q or "").strip()[:120]

    if not query:

        return JSONResponse(

            content={"success": True, "query": "", "results": []},

            headers={"Cache-Control": _PUBLIC_ARTICLE_CACHE_CONTROL},

        )

    limit = max(1, min(int(limit or 30), 60))

    results = search_articles(query, lang=lang, limit=limit)

    return JSONResponse(

        content={"success": True, "query": query, "results": results},

        headers={"Cache-Control": _PUBLIC_ARTICLE_CACHE_CONTROL},

    )



@app.get("/api/articles/{slug}")
def api_get_article(slug: str, background_tasks: BackgroundTasks):

    """根据别名 (slug) 获取单篇文章的详细内容"""

    if os.getenv('PUBLIC_CACHE_REDIS_URL'):
        from public_cache import cached

        article = cached(f'article:{slug}', _ARTICLE_DETAIL_TTL,
                         lambda: get_article(slug, track_view=False), slug=slug)
        if article:
            _schedule_article_view_increment(slug, background_tasks)
    else:
        article = _get_cached_article_detail(slug)

        if article:

            _schedule_article_view_increment(slug, background_tasks)

        else:

            article = get_article(slug, background_tasks)

            if article:

                _set_cached_article_detail(slug, article)

    if article is None:

        raise HTTPException(status_code=404, detail="文章未找到")

    from fastapi.responses import JSONResponse
    article = {**article, **article_locale_state(article)}

    return JSONResponse(

        content={"success": True, "article": article},

        headers={"Cache-Control": _content_cache_control(_PUBLIC_ARTICLE_CACHE_CONTROL)}
    )





@app.get("/api/drafts")

def api_get_drafts(_admin=Depends(require_admin)):

    """获取所有草稿列表（仅管理员）"""

    drafts = get_drafts()

    return {"success": True, "drafts": drafts}





@app.get("/api/admin/articles")
def api_get_admin_articles(_admin=Depends(require_admin)):
    """获取完整已发布文章列表（仅管理员编辑后台使用）"""
    from fastapi.responses import JSONResponse
    return JSONResponse(
        content={"success": True, "articles": load_articles()},
        headers={"Cache-Control": "private, no-store"}
    )


@app.get("/api/admin/backlinks/config")
def api_admin_backlink_config(_admin=Depends(require_admin)):
    """Return backlink platform configuration status without exposing secrets."""
    from fastapi.responses import JSONResponse
    from backlinks import build_backlink_config
    return JSONResponse(
        content=build_backlink_config(),
        headers={"Cache-Control": "private, no-store"},
    )


@app.post("/api/admin/backlinks/config")
async def api_admin_save_backlink_config(request: Request, _admin=Depends(require_admin)):
    """Persist backlink platform credentials without returning secret values."""
    from fastapi.responses import JSONResponse
    from backlinks import save_platform_config

    body = await request.json()
    platform = body.get("platform")
    values = body.get("values") or {}
    try:
        platform_status = save_platform_config(platform, values)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    return JSONResponse(
        content={"success": True, "platform": platform_status},
        headers={"Cache-Control": "private, no-store"},
    )


@app.get("/api/admin/backlinks/candidates")
def api_admin_backlink_candidates(limit: int = 30, lang: str = "zh", _admin=Depends(require_admin)):
    """Return ranked article candidates for safe backlink outreach."""
    from backlinks import pick_backlink_candidates
    articles = load_article_summaries()
    return {
        "success": True,
        "candidates": pick_backlink_candidates(articles, limit=limit, lang=lang),
    }


@app.get("/api/admin/backlinks/campaigns")
def api_admin_backlink_campaigns(_admin=Depends(require_admin)):
    """List previously generated backlink outreach drafts."""
    from backlinks import load_campaigns
    return {"success": True, "campaigns": load_campaigns()}


@app.post("/api/admin/backlinks/generate")
async def api_admin_generate_backlink_campaign(request: Request, _admin=Depends(require_admin)):
    """Generate Chinese-first outreach copy for selected platforms."""
    from backlinks import build_campaign_draft, save_campaign
    body = await request.json()
    article = body.get("article") or {}
    platforms = body.get("platforms") or None
    if not article.get("slug"):
        raise HTTPException(status_code=400, detail="Article slug is required")
    campaign = build_campaign_draft(article, platforms)
    return {"success": True, "campaign": save_campaign(campaign)}


@app.post("/api/admin/backlinks/campaigns/{campaign_id}/status")
async def api_admin_update_backlink_campaign_status(campaign_id: str, request: Request, _admin=Depends(require_admin)):
    """Update a backlink campaign workflow status."""
    from backlinks import update_campaign_status
    body = await request.json()
    try:
        campaign = update_campaign_status(campaign_id, body.get("status"))
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc))
    if campaign is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return {"success": True, "campaign": campaign}


@app.post("/api/admin/backlinks/campaigns/{campaign_id}/publish")
async def api_admin_publish_backlink_campaign(campaign_id: str, request: Request, _admin=Depends(require_admin)):
    """Publish or queue a backlink campaign on configured API platforms."""
    from backlinks import publish_saved_campaign
    body = await request.json()
    result = publish_saved_campaign(campaign_id, body.get("platforms") or None)
    if result is None:
        raise HTTPException(status_code=404, detail="Campaign not found")
    return result


# ==================== 发布流程相关 API (Publishing API) ====================


@app.post("/api/publish/{slug}")

async def api_publish(slug: str, background_tasks: BackgroundTasks, _admin=Depends(require_admin)):

    """将一篇草稿正式发布（状态由 draft 变为 published）"""

    if os.getenv('PUBLISH_QUEUE_REDIS_URL'):
        import asyncio
        from psycopg2 import Error as DatabaseError
        from publish_queue import enqueue

        try:
            job_id = await asyncio.to_thread(enqueue, slug)
        except LookupError as exc:
            raise HTTPException(status_code=404, detail='找不到该草稿') from exc
        except ValueError as exc:
            raise HTTPException(status_code=409, detail=str(exc)) from exc
        except DatabaseError as exc:
            raise HTTPException(status_code=503, detail='无法保存发布任务，请稍后重试') from exc
        status_url = f'/api/admin/publish-jobs/{job_id}'
        return JSONResponse({'job_id': job_id, 'status_url': status_url}, status_code=202,
                            headers={'Location': status_url, 'Cache-Control': 'no-store'})

    try:
        article = await publish_draft_fresh(slug, generator_factory=AIGenerator)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail="找不到该草稿") from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc

    _clear_articles_cache()

    public = public_article_payload(article)
    audit = article.get("quality_audit") or {}
    if article.get("_manual_published") and article.get("status") == "published":
        try:

            from cache_warmer import warm_article

            background_tasks.add_task(warm_article, article.get("slug", slug))

        except Exception as e:

            print(f"Cache warm scheduling failed: {e}")

        return {"success": True, "article": public, "quality_audit": audit}

    return {
        "success": False,
        "article": public,
        "quality_audit": audit,
        "message": (
            "AI 独立审稿不可用，未发布，已保留当前文章。" if audit.get("verdict") == "UNAVAILABLE"
            else f"本次审稿结论为 {audit.get('verdict', 'BLOCK')}，未发布，已保留当前文章。"
        ),
    }





@app.get('/api/admin/publish-jobs/{job_id}')
def api_publish_job(job_id: str, _admin=Depends(require_admin)):
    if not os.getenv('PUBLISH_QUEUE_REDIS_URL'):
        raise HTTPException(status_code=404, detail='发布队列未启用')
    from psycopg2 import Error as DatabaseError
    from publish_queue import status

    try:
        result = status(job_id)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail='暂时无法查询任务，请稍后重试') from exc
    if result is None:
        raise HTTPException(status_code=404, detail='任务不存在或已过期')
    return JSONResponse({'job_id': job_id, **result}, headers={'Cache-Control': 'no-store'})


@app.get('/api/admin/publish-jobs/{job_id}/events', response_class=StreamingResponse)
def api_publish_job_events(job_id: str, last_event_id: str = Header(default='0'), _admin=Depends(require_admin)):
    from psycopg2 import Error as DatabaseError
    from publish_events import event_stream
    from publish_queue import status

    redis_url = os.getenv('PUBLISH_QUEUE_REDIS_URL')
    if not redis_url:
        raise HTTPException(status_code=404, detail='发布队列未启用')
    if not re.fullmatch('[0-4]', last_event_id):
        raise HTTPException(status_code=400, detail='Last-Event-ID 无效')
    try:
        initial = status(job_id)
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail='暂时无法查询任务，请稍后重试') from exc
    if initial is None:
        raise HTTPException(status_code=404, detail='任务不存在或已过期')
    return StreamingResponse(
        event_stream(redis_url, job_id, int(last_event_id), initial, status),
        media_type='text/event-stream',
        headers={'Cache-Control': 'no-store, no-transform', 'X-Accel-Buffering': 'no'},
    )


def _generation_response(operation, *args, status_code=200):
    from psycopg2 import Error as DatabaseError
    from generation_store import SourceNotReady, enabled

    if not enabled():
        raise HTTPException(status_code=404, detail='独立生成任务未启用')
    try:
        result = operation(*args)
    except LookupError as exc:
        raise HTTPException(status_code=404, detail='候选不存在') from exc
    except SourceNotReady as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    except DatabaseError as exc:
        raise HTTPException(status_code=503, detail='生成任务数据库暂不可用') from exc
    if result is None:
        raise HTTPException(status_code=404, detail='任务不存在')
    headers = {'Cache-Control': 'no-store'}
    if status_code == 202:
        headers['Location'] = f"/api/admin/generation-jobs/{result['job_id']}"
    return JSONResponse(result, status_code=status_code, headers=headers)


@app.post('/api/admin/generation-jobs/{candidate_id}')
def api_generate_job(candidate_id: int, _admin=Depends(require_admin)):
    from generation_store import submit
    return _generation_response(submit, candidate_id, status_code=202)


@app.get('/api/admin/generation-jobs/metrics')
def api_generation_metrics(_admin=Depends(require_admin)):
    from generation_store import metrics
    return _generation_response(metrics)


@app.get('/api/admin/generation-jobs/{job_id}')
def api_generation_status(job_id: str, _admin=Depends(require_admin)):
    from generation_store import get_job
    return _generation_response(get_job, job_id)


@app.post("/api/unpublish/{slug}")

def api_unpublish(slug: str, _admin=Depends(require_admin)):

    """撤回已发布的文章，将其重新变为草稿状态"""

    try:

        article = unpublish_article(slug)

        _clear_articles_cache()

        return {"success": True, "article": article}

    except ValueError as e:

        raise HTTPException(status_code=404, detail=str(e))





@app.post("/api/articles")

async def api_create_article(request: Request, _admin=Depends(require_admin)):

    """手动创建一个新文章（通常用于后台管理手动输入）"""

    body = await request.json()

    try:

        import asyncio

        # Only public fields are accepted. Client votes/dossiers cannot unlock publication.
        incoming = public_article_payload(body)
        for key in ("cover_image", "meta_description", "schema_data", "read_time"):
            if key in body:
                incoming[key] = body[key]
        incoming.setdefault("category", "News")
        incoming.setdefault("author", "Admin")
        translations = incoming.get("translations")
        if isinstance(translations, dict):
            for locale in translations.values():
                if isinstance(locale, dict):
                    locale["seo_reviewed"] = False
        saved = await asyncio.to_thread(save_draft, incoming)

        _clear_articles_cache()

        return {"success": True, "article": public_article_payload(saved)}

    except Exception as e:

        print(f"创建文章出错: {e}")

        raise HTTPException(status_code=500, detail=str(e))



@app.put("/api/articles/{slug}")

async def api_update_article(slug: str, request: Request, _admin=Depends(require_admin)):

    """更新现有文章的内容"""

    body = await request.json()

    try:

        import asyncio

        await asyncio.to_thread(update_article_fields, slug, body)

        _clear_articles_cache()

        return {"success": True}

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))



@app.delete("/api/articles/{slug}")

def api_delete_article(slug: str, _admin=Depends(require_admin)):

    """从数据库中彻底删除一篇文章"""

    try:

        delete_article(slug)

        _clear_articles_cache()

        return {"success": True}

    except ValueError as exc:

        raise HTTPException(status_code=404, detail=str(exc))

    except Exception as exc:

        raise HTTPException(status_code=500, detail=str(exc))



@app.post("/api/admin/test-indexing/{slug}")

def api_test_indexing(slug: str, background_tasks: BackgroundTasks, _admin=Depends(require_admin)):

    """手动测试某篇文章的 SEO 推送功能"""

    try:

        from seo_indexer import notify_search_engines

        notify_search_engines(slug, background_tasks)

        return {"success": True, "message": "SEO indexing push triggered in background."}

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))



# ==================== 彩蛋推荐 API (Easter Egg) ====================



@app.get("/api/easter-egg")

def api_get_easter_egg():

    """随机返回一篇优质文章或特定分类文章作为隐藏彩蛋"""

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            # Randomly select a published article. We can bias it towards '老番' (Classic Anime) or just random

            cur.execute("""

                SELECT slug, title, category, cover_image, excerpt 

                FROM articles 

                WHERE status = 'published'

                ORDER BY RANDOM() 

                LIMIT 1

            """)

            row = cur.fetchone()

            if not row:

                raise HTTPException(status_code=404, detail="No easter egg found")

                

            easter_egg = {

                "slug": row[0],

                "title": row[1],

                "category": row[2],

                "cover_image": row[3],

                "excerpt": row[4]

            }

        return {"success": True, "easter_egg": easter_egg}

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))

    finally:

        release_connection(conn)





# ==================== 宠物伴游 AI 对话 API (Mascot Chat API) ====================



@app.post("/api/mascot/chat")

@limiter.limit("5/minute")

async def api_mascot_chat(request: Request):

    """大模型聊天接口，带防刷和长度限制"""

    body = await request.json()

    message = body.get("message", "").strip()

    history = body.get("history", [])

    

    if not message:

        raise HTTPException(status_code=400, detail="Empty message")

    if len(message) > 100:

        raise HTTPException(status_code=400, detail="Message too long (max 100 characters)")

        

    client_ip = get_remote_address(request)

    

    def _db_op():

        c = get_connection()

        try:

            with c.cursor() as cur:

                # 检查当日额度 (15次/天)

                cur.execute("""

                    INSERT INTO mascot_chat_limits (ip_address, chat_date, count)

                    VALUES (%s, CURRENT_DATE, 1)

                    ON CONFLICT (ip_address, chat_date) 

                    DO UPDATE SET count = mascot_chat_limits.count + 1

                    RETURNING count

                """, (client_ip,))

                count = cur.fetchone()[0]

                c.commit()

                

                if count > 15:

                    return count, {}

                    

                # 读取设置的 API Key

                cur.execute("SELECT key, value FROM ai_settings WHERE key IN ('text_api_key', 'text_model')")

                settings = {row[0]: row[1] for row in cur.fetchall()}

                return count, settings

        finally:

            release_connection(c)

            

    try:

        import asyncio

        count, settings = await asyncio.to_thread(_db_op)

        if count > 15:

            return {"success": True, "reply": "今天聊得好累呀，明天再来找我玩吧~ 💤"}

    except Exception as e:

        raise HTTPException(status_code=500, detail="Database error")

        

    api_key = settings.get("text_api_key", os.environ.get("SILICONFLOW_API_KEY", ""))

    

    # Mascot feature needs low latency, force a fast & free model on SiliconFlow 

    # instead of DeepSeek-V3 which often times out due to overload

    model = "Qwen/Qwen2.5-72B-Instruct" 

    if "deepseek.com" in api_key.lower():

        model = "deepseek-chat"

    

    # 强制使用 SiliconFlow 的 DeepSeek (如果用户配置的不是 deepseek，仍然允许，但默认用 deepseek)

    if not api_key:

        return {"success": False, "reply": "主人还没有配置大模型的 API Key 哦！"}



    system_prompt = (

        "你是一个动漫网站的可爱页面宠物助理。你的语气必须是二次元傲娇或元气少女风。"

        "回答必须非常简短（不要超过50个字），多使用颜文字（如：(๑•̀ㅂ•́)و✧, 哼, 笨蛋）。"

        "如果用户问了和动漫/本网站无关的复杂问题，请巧妙地转移话题。"

    )

    

    messages = [{"role": "system", "content": system_prompt}]

    

    # 取最近 4 条历史记录防止 Token 爆炸

    for msg in history[-4:]:

        messages.append({"role": msg["role"], "content": msg["content"]})

    messages.append({"role": "user", "content": message})

    

    headers = {

        "Authorization": f"Bearer {api_key}",

        "Content-Type": "application/json"

    }

    

    payload = {

        "model": model,

        "messages": messages,

        "max_tokens": 150,

        "temperature": 0.7

    }

    

    try:

        # Check if model is standard OpenAI format or SiliconFlow

        api_url = "https://api.siliconflow.cn/v1/chat/completions"

        if "deepseek.com" in api_key.lower(): # Just in case they used official key

            api_url = "https://api.deepseek.com/v1/chat/completions"

            

        import asyncio

        resp = await asyncio.to_thread(requests.post, api_url, json=payload, headers=headers, timeout=30)

        

        if resp.status_code == 200:

            reply = resp.json()["choices"][0]["message"]["content"]

            return {"success": True, "reply": reply}

        else:

            return {"success": False, "reply": f"API 返回错误: {resp.status_code}"}

    except Exception as e:

        import traceback

        traceback.print_exc()

        return {"success": False, "reply": "脑电波接收失败...等下再试试吧！"}





# ==================== 流量统计相关 API (Analytics API) ====================



BOT_USER_AGENT_MARKERS = (

    "bot",

    "crawler",

    "spider",

    "slurp",

    "bingpreview",

    "facebookexternalhit",

    "whatsapp",

    "telegrambot",

    "discordbot",

    "curl",

    "python-requests",

)



IGNORED_ANALYTICS_PREFIXES = (

    "/admin",

    "/api",

    "/assets",

    "/uploads",

    "/static",

    "/favicon",

    "/robots.txt",

    "/sitemap",

)



IGNORED_ANALYTICS_EXTENSIONS = (

    ".js",

    ".css",

    ".png",

    ".jpg",

    ".jpeg",

    ".webp",

    ".svg",

    ".ico",

    ".gif",

    ".map",

    ".txt",

    ".xml",

)



REAL_ANALYTICS_WHERE = """

    page IS NOT NULL

    AND page <> ''

    AND page LIKE '/%'

    AND page NOT LIKE '/admin%'

    AND page NOT LIKE '/api%'

    AND page NOT LIKE '/assets/%'

    AND page NOT LIKE '/uploads/%'

    AND page NOT LIKE '/static/%'

    AND page NOT LIKE '/favicon%'

    AND page NOT LIKE '/robots.txt%'

    AND page NOT LIKE '/sitemap%'

    AND page !~* '\\.(js|css|png|jpg|jpeg|webp|svg|ico|gif|map|txt|xml)$'

    AND COALESCE(referrer, '') NOT LIKE 'http://localhost:%'

    AND COALESCE(referrer, '') NOT LIKE 'https://localhost:%'

    AND COALESCE(referrer, '') NOT LIKE 'http://127.0.0.1:%'

    AND COALESCE(referrer, '') NOT LIKE 'https://127.0.0.1:%'

"""





def _get_client_ip(request: Request) -> str:

    cf_ip = (request.headers.get("cf-connecting-ip") or "").strip()

    if cf_ip:

        return cf_ip[:80]



    forwarded_for = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()

    if forwarded_for:

        return forwarded_for[:80]



    real_ip = (request.headers.get("x-real-ip") or "").strip()

    if real_ip:

        return real_ip[:80]



    return ((request.client.host if request.client else "") or "")[:80]





def _should_ignore_analytics(page: str, user_agent: str = "") -> bool:

    if not page or not page.startswith("/"):

        return True



    clean_page = page.split("?", 1)[0].split("#", 1)[0]

    if clean_page.startswith(IGNORED_ANALYTICS_PREFIXES):

        return True

    if clean_page.lower().endswith(IGNORED_ANALYTICS_EXTENSIONS):

        return True



    ua = (user_agent or "").lower()

    return any(marker in ua for marker in BOT_USER_AGENT_MARKERS)





@app.post("/api/track")

@limiter.limit("30/minute")

async def api_track(request: Request, background_tasks: BackgroundTasks):

    """记录页面访问日志 (PV/UV)"""

    body = await request.json()

    page = body.get("page", "")[:500]  # 截断防止超长注入

    referrer = body.get("referrer", "")[:500]

    visitor_id = body.get("visitorId", "")[:100]

    user_agent = (request.headers.get("user-agent") or "")[:500]

    ip_address = _get_client_ip(request)



    if _should_ignore_analytics(page, user_agent):

        return Response(status_code=204)



    background_tasks.add_task(_record_analytics, page, referrer, visitor_id, ip_address, user_agent)

    return Response(status_code=204)





def _record_analytics(

    page: str,

    referrer: str,

    visitor_id: str,

    ip_address: str = "",

    user_agent: str = "",

):

    if _should_ignore_analytics(page, user_agent):

        return



    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute(

                "INSERT INTO analytics (page, referrer, visitor_id, ip_address) VALUES (%s, %s, %s, %s)",

                (page, referrer, visitor_id, ip_address),

            )

            conn.commit()

    except Exception as e:

        print(f"记录访问失败: {e}")

    finally:

        release_connection(conn)





@app.post("/api/subscribe")

@limiter.limit("10/minute")

async def api_subscribe(request: Request, background_tasks: BackgroundTasks):

    try:

        body = await request.json()

    except Exception:

        return Response(status_code=204)

    email = _normalize_email(body.get("email"))



    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute(

                "INSERT INTO subscribers (email) VALUES (%s) ON CONFLICT (email) DO NOTHING",

                (email,),

            )

            conn.commit()

    except Exception as e:

        print(f"Subscription failed: {e}")

        raise HTTPException(status_code=500, detail="Subscription failed")

    finally:

        release_connection(conn)



    background_tasks.add_task(send_resend_email, build_subscription_email_payload(email))

    return {"success": True, "message": "Subscribed successfully"}





@app.post("/api/contact")

@limiter.limit("5/minute")

async def api_contact(request: Request, background_tasks: BackgroundTasks):

    body = await request.json()

    email = _normalize_email(body.get("email"))

    name = str(body.get("name") or "Reader").strip()[:80]

    message_type = str(body.get("type") or "General").strip()[:80]

    message = str(body.get("message") or "").strip()



    if len(message) < 3:

        raise HTTPException(status_code=400, detail="Message is too short")

    if len(message) > 4000:

        raise HTTPException(status_code=400, detail="Message is too long")



    sent = send_resend_email(build_contact_email_payload(name, email, message_type, message))

    if not sent:

        raise HTTPException(status_code=503, detail="Email service is not ready")



    return {"success": True, "message": "Message sent"}





@app.get("/api/stats")

def api_stats(_admin=Depends(require_admin)):

    """获取管理后台看板所需的统计数据（仅管理员）"""

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            # 统计总访问量

            cur.execute(f"SELECT COUNT(*) FROM analytics WHERE {REAL_ANALYTICS_WHERE}")

            total_views = cur.fetchone()[0]



            # 统计独立访客数

            cur.execute(f"""

                SELECT COUNT(DISTINCT COALESCE(NULLIF(visitor_id, ''), NULLIF(ip_address, '')))

                FROM analytics

                WHERE {REAL_ANALYTICS_WHERE}

            """)

            unique_visitors = cur.fetchone()[0]



            # 统计今日访问量

            cur.execute(f"""

                SELECT COUNT(*)

                FROM analytics

                WHERE {REAL_ANALYTICS_WHERE}

                  AND timestamp >= CURRENT_DATE

            """)

            today_views = cur.fetchone()[0]



            # 获取访问量最高的前 10 个页面

            cur.execute(f"""

                SELECT page, COUNT(*) as views

                FROM analytics

                WHERE {REAL_ANALYTICS_WHERE}

                GROUP BY page

                ORDER BY views DESC

                LIMIT 10

            """)

            top_pages = [{"page": r[0], "views": r[1]} for r in cur.fetchall()]



            # 统计流量来源比例 (Direct vs Referrer)

            cur.execute(f"""

                SELECT

                    CASE

                        WHEN referrer IS NULL OR referrer = '' THEN 'direct'

                        WHEN split_part(referrer, '/', 3) IN ('example.com', 'www.example.com') THEN 'direct'

                        ELSE split_part(referrer, '/', 3)

                    END as source,

                    COUNT(*) as count

                FROM analytics

                WHERE {REAL_ANALYTICS_WHERE}

                GROUP BY source

                ORDER BY count DESC

            """)

            source_rows = cur.fetchall()

            total_for_sources = sum(r[1] for r in source_rows) or 1

            traffic_sources = [

                {

                    "source": r[0] or "direct",

                    "count": r[1],

                    "percentage": round(r[1] / total_for_sources * 100),

                }

                for r in source_rows

            ]



            cur.execute(f"""

                SELECT TO_CHAR(DATE(timestamp), 'YYYY-MM-DD') as date, COUNT(*) as views

                FROM analytics

                WHERE {REAL_ANALYTICS_WHERE}

                  AND timestamp >= CURRENT_DATE - INTERVAL '29 days'

                GROUP BY DATE(timestamp)

                ORDER BY DATE(timestamp)

            """)

            daily_views = [{"date": r[0], "views": r[1]} for r in cur.fetchall()]



        return {

            "success": True,

            "stats": {

                "totalViews": total_views,

                "uniqueVisitors": unique_visitors,

                "todayViews": today_views,

                "topPages": top_pages,

                "trafficSources": traffic_sources,

                "dailyViews": daily_views,

            },

        }

    except Exception as e:

        print(f"获取统计失败: {e}")

        raise HTTPException(status_code=500, detail="获取统计数据失败")

    finally:

        release_connection(conn)





# ==================== 动漫追番库相关 API (Anime Series API) ====================



@app.get("/api/anime")

def api_get_anime():

    """获取所有动漫剧集的信息，包括评分、状态、流媒体链接等"""

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("""

                SELECT id, mal_id, title, synopsis, cover_image, score, status,

                       episodes, streaming_links, trailer_url, type, genres

                FROM anime_series

                ORDER BY score DESC NULLS LAST

            """)

            rows = cur.fetchall()

            columns = ["id", "mal_id", "title", "synopsis", "cover_image", "score",

                        "status", "episodes", "streaming_links", "trailer_url",

                        "type", "genres"]

            anime_list = [dict(zip(columns, r)) for r in rows]

            # 处理 Decimal 类型数据 (Psycopg2 默认返回 Decimal，前端需要 float)

            for a in anime_list:

                if a["score"] is not None:

                    a["score"] = float(a["score"])

        return {"success": True, "anime": anime_list}

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))

    finally:

        release_connection(conn)





@app.post("/api/anime")

async def api_create_anime(request: Request, _admin=Depends(require_admin)):

    body = await request.json()

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("""

                INSERT INTO anime_series 

                (mal_id, title, synopsis, cover_image, score, status, episodes, trailer_url, type) 

                VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s) RETURNING id

            """, (

                body.get('mal_id', 0), body.get('title'), body.get('synopsis'), 

                body.get('cover_image'), body.get('score'), body.get('status'), 

                body.get('episodes'), body.get('trailer_url'), body.get('type')

            ))

            row = cur.fetchone()

            if row:

                body['id'] = row[0]

            conn.commit()

            return {"success": True, "anime": body}

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))

    finally:

        release_connection(conn)



@app.put("/api/anime/{id}")

async def api_update_anime(id: int, request: Request, _admin=Depends(require_admin)):

    body = await request.json()

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("""

                UPDATE anime_series SET 

                mal_id=%s, title=%s, synopsis=%s, cover_image=%s, score=%s, 

                status=%s, episodes=%s, trailer_url=%s, type=%s 

                WHERE mal_id=%s OR id=%s

            """, (

                body.get('mal_id'), body.get('title'), body.get('synopsis'), 

                body.get('cover_image'), body.get('score'), body.get('status'), 

                body.get('episodes'), body.get('trailer_url'), body.get('type'),

                id, id

            ))

            conn.commit()

            return {"success": True}

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))

    finally:

        release_connection(conn)



@app.delete("/api/anime/{id}")

def api_delete_anime(id: int, _admin=Depends(require_admin)):

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("DELETE FROM anime_series WHERE mal_id = %s OR id = %s", (id, id))

            conn.commit()

    except Exception as e:

        pass

    finally:

        release_connection(conn)

    return {"success": True}



# ==================== AI Settings API (new) ====================



_AI_SETTING_KEYS = {

    "text_model", "text_flash_model", "text_pro_model", "text_api_key",

    "text_base_url", "text_temperature", "text_top_p", "text_max_tokens",

    "text_system_prompt", "prompt_en", "prompt_zh", "prompt_ja", "prompt_ko",

    "prompt_new_anime", "prompt_old_anime", "image_model", "image_api_key",

    "image_prompt_template", "image_prompt_with_image", "image_prompt_no_image",

    "image_enhance_prompt", "relational_rule", "keys_vault",

}

_SECRET_AI_SETTING_KEYS = {"text_api_key", "image_api_key"}

_MASKED_SECRET = "********"





def _mask_ai_settings(settings):

    masked = {}

    for key, value in (settings or {}).items():

        if key not in _AI_SETTING_KEYS or key == "keys_vault":

            continue

        masked[key] = _MASKED_SECRET if key in _SECRET_AI_SETTING_KEYS and value else value

    return masked





def _validate_ai_settings_payload(settings):

    if not isinstance(settings, dict):

        raise ValueError("AI settings payload must be an object.")

    clean = {}

    for key, value in settings.items():

        if key not in _AI_SETTING_KEYS:

            raise ValueError(f"Unsupported AI setting: {key}")

        if key == "keys_vault":

            continue

        text = str(value)

        max_length = 50000 if key.startswith("prompt_") or key == "text_system_prompt" else 10000

        if len(text) > max_length:

            raise ValueError(f"AI setting is too large: {key}")

        if key in _SECRET_AI_SETTING_KEYS and text == _MASKED_SECRET:

            continue

        clean[key] = text

    return clean



@app.get("/api/settings/ai")

def api_get_ai_settings(_admin=Depends(require_admin)):

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("SELECT key, value FROM ai_settings")

            rows = cur.fetchall()

            settings = {row[0]: row[1] for row in rows}

        return {"success": True, "settings": _mask_ai_settings(settings)}

    except Exception as e:

        default_settings = {

            "text_model": "gpt-4",

            "text_api_key": "",

            "text_system_prompt": "You are an expert Anime SEO article writer.",

            "image_model": "dall-e-3",

            "image_api_key": "",

            "image_prompt_template": "High quality anime style illustration of [Article Topic], colorful, detailed",

            "prompt_new_anime": "",

            "prompt_old_anime": """# 【角色设定】

你是一位资深的二次元内容主编兼长尾关键词 SEO 专家。你深谙二次元用户的心理，非常擅长撰写“长青内容（Evergreen Content）”。你的文风不仅具备怀旧感和硬核考据，还极具“煽动性”，擅长通过抛出争议性话题和重现名场面来引发读者的情绪波动与评论区讨论。



# 【任务目标】

请根据我提供的[老番名称/特定话题]，撰写一篇高质量的深度解析与补番指南。文章必须兼顾长尾关键词（如观看顺序、结局解析），并通过“名场面盘点”和“争议话题探讨”大幅拉长用户停留时间，激发评论区互动。



# 【SEO 与排版硬性规则】

1. 标题生成（H1）：提供 3 个具有长尾搜索潜力的标题供选择。标题必须包含“[老番名称]”，并组合长尾词后缀（如：正确观看顺序、名场面回顾）或带有争议性的诱饵（如：究竟是神作还是烂尾？/ 某角色的做法真的错了吗？）。

2. 层级与结构：正文严格使用 H2 和 H3 标签。内容必须扎实，多用短句，避免大段堆砌文本。

3. 关键词矩阵：自然布局“哪里能看”、“名场面”、“党争/争议”、“结局解析”、“是否值得看”等高频搜索词。

4. 视觉锚点：重要的时间节点、复杂的设定名词、关键角色名字必须使用**加粗**标出，盘点必须使用项目符号（Bullet points）或数字列表。

5. 剧透隔离：在涉及核心结局与争议解析前，必须有明确的【剧透警告】防线。



# 【文章大纲结构】

文章必须严格按照以下六个模块进行生成：



## H2: 重温经典：为什么在今天依然要看《[老番名称]》？

- 简短的背景介绍与怀旧引入。

- 给出明确的定调论断（例如：它是机甲史上的里程碑、它是无法被超越的胃疼神作等），激发读者的阅读兴趣。



## H2: 最强补番指南：正确观看顺序与正版播放平台

- 按时间线或推荐观看逻辑，列出TV版、剧场版、OVA的正确观看顺序（使用数字列表）。

- 指出目前在哪些主流流媒体平台可以观看高清正版。



## H2: 刻入 DNA 的瞬间：《[老番名称]》X大巅峰名场面盘点

- （情绪共鸣模块）挑选 2-3 个该作最具代表性的高光时刻（如绝地反杀、催泪告白、经典名梗的诞生）。

- 用极具画面感的文字重构这些场景，唤醒老粉的记忆。



## H2: 【剧透警告】意难平与修罗场：[核心争议点/党争/剧情探讨]

- （流量爆点与互动模块）加上醒目的剧透分割线。

- 抛出该作至今仍被粉丝争论不休的核心话题（例如：《白色相簿2》的雪菜还是冬马？《进击的巨人》结局是否烂尾？某反派的洗白是否合理？）。

- 给出两种截然不同的观点分析，但编辑本人要带有轻微的倾向性，故意留下让读者反驳的空间。



## H2: 结局深度解析与隐藏彩蛋

- 深入拆解大结局的真正含义、开放式结局的探讨。

- 盘点 1-2 个容易被错过的幕后彩蛋或硬核考据。



## H2: 经典永不过时：总结与你的看法（互动CTA）

- 总结该作的时代意义与动画史地位。

- 转化引导（CTA）：直接就【第四部分的争议话题】向读者提问，强烈呼吁读者在评论区站队或发表自己的长篇大论。同时推荐购买该作的完全版漫画或十周年纪念手办。"""

        }

        return {"success": True, "settings": default_settings}

    finally:

        release_connection(conn)



@app.post("/api/settings/ai")

async def api_save_ai_settings(request: Request, _admin=Depends(require_admin)):

    try:

        settings = _validate_ai_settings_payload(await request.json())

    except ValueError as exc:

        raise HTTPException(status_code=400, detail=str(exc))

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            for key, value in settings.items():

                cur.execute("""

                    INSERT INTO ai_settings (key, value)

                    VALUES (%s, %s)

                    ON CONFLICT (key) DO UPDATE SET value = EXCLUDED.value, updated_at = CURRENT_TIMESTAMP

                """, (key, str(value)))

            conn.commit()

        return {"success": True}

    except Exception as e:

        print(f"Error saving AI settings: {e}")

        raise HTTPException(status_code=500, detail=str(e))

    finally:

        release_connection(conn)



@app.post("/api/settings/ai/test")

async def api_test_ai_settings(request: Request, _admin=Depends(require_admin)):

    body = await request.json()

    model_type = body.get("model_type") 

    api_key = body.get("api_key")

    

    if not api_key:

        return {"success": False, "message": "API Key is missing"}

        

    try:

        if "gpt" in model_type.lower() or "dall-e" in model_type.lower():

            headers = {"Authorization": f"Bearer {api_key}"}

            resp = requests.get("https://api.openai.com/v1/models", headers=headers, timeout=5, proxies={"http": None, "https": None})

            if resp.status_code == 200:

                return {"success": True, "message": "OpenAI 接口测试连通成功！"}

            else:

                return {"success": False, "message": f"OpenAI连接失败 (HTTP {resp.status_code}): {resp.text}"}

                

        elif "gemini" in model_type.lower():

            resp = requests.get(f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}", timeout=5, proxies={"http": None, "https": None})

            if resp.status_code == 200:

                return {"success": True, "message": "Gemini 接口测试连通成功！"}

            else:

                return {"success": False, "message": f"Gemini连接失败 (HTTP {resp.status_code}): {resp.text}"}

                

        elif "deepseek" in model_type.lower():

            headers = {"Authorization": f"Bearer {api_key}"}

            # DeepSeek uses SiliconFlow endpoints now

            resp = requests.get("https://api.siliconflow.cn/v1/models", headers=headers, timeout=8, proxies={"http": None, "https": None})

            if resp.status_code == 200:

                return {"success": True, "message": "DeepSeek 接口测试连通成功！"}

            else:

                return {"success": False, "message": f"DeepSeek连接失败 (HTTP {resp.status_code}): {resp.text}"}

                

        elif "glm" in model_type.lower() or "cogview" in model_type.lower():

            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

            

            # Use image generation endpoint for image models

            if "image" in model_type.lower() or "cogview" in model_type.lower():

                payload = {

                    "model": model_type,

                    "prompt": "Test connection with an anime style cat.",

                    "size": "1024x1024" # glm-image supports 1024x1024, the user's example was 1280x1280 but both work. The issue is purely the 12s timeout limit.

                }

                # Increased timeout to 60s because image generation can take significantly longer than text

                resp = requests.post("https://open.bigmodel.cn/api/paas/v4/images/generations", headers=headers, json=payload, timeout=60, proxies={"http": None, "https": None})

            else:

                # Use chat completion for text models

                payload = {

                    "model": model_type,

                    "messages": [{"role": "user", "content": "Hello"}],

                    "max_tokens": 5

                }

                resp = requests.post("https://open.bigmodel.cn/api/paas/v4/chat/completions", headers=headers, json=payload, timeout=10, proxies={"http": None, "https": None})

                

            if resp.status_code == 200:

                return {"success": True, "message": f"Zhipu AI ({model_type}) 接口测试连通成功！"}

            else:

                return {"success": False, "message": f"Zhipu AI连接失败 (HTTP {resp.status_code}): {resp.text}"}

                

        # ===== SiliconFlow (Kolors / FLUX / 任意 sf 模型) =====

        elif any(k in model_type.lower() for k in ("kolors", "flux", "siliconflow", "kwai", "black-forest")):

            headers = {"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"}

            # 调用 /v1/models 列表接口验证 Key 有效性（不消耗算力，只验证鉴权）

            resp = requests.get(

                "https://api.siliconflow.cn/v1/models",

                headers=headers, timeout=8,

                proxies={"http": None, "https": None}

            )

            if resp.status_code == 200:

                # 顺便返回支持的模型数量

                model_count = len(resp.json().get("data", []))

                return {"success": True, "message": f"SiliconFlow 接口连通成功！账号下共有 {model_count} 个可用模型。"}

            elif resp.status_code == 401:

                return {"success": False, "message": "SiliconFlow API Key 无效或已过期，请检查后重试。"}

            else:

                return {"success": False, "message": f"SiliconFlow 连接失败 (HTTP {resp.status_code}): {resp.text[:200]}"}

                

        else:

            return {"success": True, "message": f"暂不支持对 {model_type} 进行自动连通测试，但设置已保存。"}

            

    except requests.exceptions.RequestException as e:

        return {"success": False, "message": f"网络请求异常: {str(e)}"}

    except Exception as e:

        return {"success": False, "message": f"系统异常: {str(e)}"}



@app.get("/api/settings/ai/logs")

def api_get_ai_logs(_admin=Depends(require_admin)):

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("""

                SELECT id, model_name, prompt_content, response_content,

                       prompt_tokens, completion_tokens, total_tokens,

                       cached_tokens, created_at

                FROM token_usage_logs

                ORDER BY created_at DESC

                LIMIT 50

            """)

            rows = cur.fetchall()

            logs = []

            for row in rows:

                logs.append({

                    "id": row[0],

                    "model_name": row[1],

                    "prompt_content": row[2],

                    "response_content": row[3],

                    "prompt_tokens": row[4],

                    "completion_tokens": row[5],

                    "total_tokens": row[6],

                    "cached_tokens": row[7] or 0,

                    "created_at": row[8].isoformat() if row[8] else None

                })

        return {"success": True, "logs": logs}

    except Exception as e:

        print(f"Error fetching AI logs: {e}")

        return {"success": False, "message": str(e)}

    finally:

        release_connection(conn)





# ==================== Admin Login API ====================



@app.post("/api/admin/login")

@limiter.limit("10/minute")

async def api_admin_login(request: Request):

    """管理员登录：验证 Google Token + 白名单检查 + 签发 JWT"""

    body = await request.json()

    google_token = body.get("token")

    if not google_token:

        raise HTTPException(status_code=400, detail="Missing token")



    result = auth_admin_login(google_token)

    if not result["success"]:

        raise HTTPException(status_code=403, detail=result["message"])



    return result





# ==================== Public Auth API (new) ====================



@app.post("/api/auth/google")

@limiter.limit("10/minute")

async def api_auth_google(request: Request):

    """验证Google登录并在数据库中绑定/更新普通用户，返回签发的 session JWT"""

    body = await request.json()

    token = body.get("token")

    if not token:

        raise HTTPException(status_code=400, detail="Missing token")

        

    # Verify token with Google (using proxy fallback support for domestic networks)

    user_info, error_msg = verify_google_token(token)

    if not user_info:

        raise HTTPException(status_code=401, detail=f"Google 验证失败: {error_msg}")

        

    google_id = user_info.get("sub")

    email = user_info.get("email")

    name = user_info.get("name")

    picture = user_info.get("picture")

    

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            # Upsert user

            cur.execute("""

                INSERT INTO users (google_id, email, name, picture)

                VALUES (%s, %s, %s, %s)

                ON CONFLICT (google_id) DO UPDATE SET

                    name = EXCLUDED.name,

                    picture = EXCLUDED.picture,

                    last_login = CURRENT_TIMESTAMP

                RETURNING id, role

            """, (google_id, email, name, picture))

            row = cur.fetchone()

            user_id = row[0]

            role = row[1]

            conn.commit()



            # Issue a server-signed session JWT (7 days)

            session_token = create_user_session_jwt(user_id, google_id, email)

            

            return {

                "success": True, 

                "user": {

                    "id": user_id,

                    "google_id": google_id,

                    "email": email,

                    "name": name,

                    "picture": picture,

                    "role": role,

                    "session_token": session_token,

                }

            }

    except Exception as e:

        print(f"User binding error: {e}")

        raise HTTPException(status_code=500, detail="登录失败，请重试")

    finally:

        release_connection(conn)



# ==================== SEO API (new) ====================



def _sitemap_json_object(value):
    if isinstance(value, dict):
        return value
    if isinstance(value, str):
        try:
            loaded = json.loads(value)
            return loaded if isinstance(loaded, dict) else {}
        except Exception:
            return {}
    return {}


def _sitemap_plain_len(value):
    if not value:
        return 0
    text = re.sub(r"<[^>]+>", " ", str(value))
    text = re.sub(r"\s+", " ", text).strip()
    return len(text)


def _sitemap_article_langs(article):
    return article_locale_state(article)["indexableLangs"]


def _sitemap_updated_at_sort_key(article):
    updated_at = article.get("updatedAt")
    if isinstance(updated_at, datetime):
        parsed = updated_at
    elif isinstance(updated_at, str):
        normalized = updated_at.strip()
        if not normalized:
            return datetime.min.replace(tzinfo=timezone.utc)
        if normalized.endswith("Z"):
            normalized = f"{normalized[:-1]}+00:00"
        try:
            parsed = datetime.fromisoformat(normalized)
        except ValueError:
            return datetime.min.replace(tzinfo=timezone.utc)
    else:
        return datetime.min.replace(tzinfo=timezone.utc)

    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _append_sitemap_hreflangs(xml_content, path_suffix, langs):
    for lang in langs:
        xml_content.append(
            f'    <xhtml:link rel="alternate" hreflang="{_SITEMAP_HREFLANGS[lang]}" href="{SITE_URL}/{lang}{path_suffix}" />'
        )
    default_lang = "en" if "en" in langs else langs[0]
    xml_content.append(
        f'    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE_URL}/{default_lang}{path_suffix}" />'
    )


@app.get("/sitemap.xml")

def api_sitemap():

    """动态生成 XML Sitemap 供搜索引擎抓取"""

    def build_sitemap():

        articles_for_policy = load_indexing_article_summaries()

        conn = get_connection()

        try:

            with conn.cursor() as cur:

                cur.execute("SELECT EXISTS (SELECT 1 FROM anime_series)")
                anime_series_exists = bool(cur.fetchone()[0])

        finally:

            release_connection(conn)



        xml_content = ['<?xml version="1.0" encoding="UTF-8"?>']

        xml_content.append('<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:xhtml="http://www.w3.org/1999/xhtml">')

        section_langs = indexable_section_langs(articles_for_policy)

        # 首页

        for lang in _SITEMAP_LANGS:

            xml_content.append('  <url>')

            xml_content.append(f'    <loc>{SITE_URL}/{lang}</loc>')

            for l in _SITEMAP_LANGS:

                xml_content.append(f'    <xhtml:link rel="alternate" hreflang="{_SITEMAP_HREFLANGS[l]}" href="{SITE_URL}/{l}" />')

            xml_content.append(f'    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE_URL}/en" />')

            xml_content.append('    <changefreq>daily</changefreq>')

            xml_content.append('    <priority>1.0</priority>')

            xml_content.append('  </url>')



        # 真实公开栏目页

        for section_slug, changefreq, priority in SECTION_DEFINITIONS:
            if section_slug == "anime":
                continue
            langs = section_langs.get(section_slug, [])
            if not langs:
                continue
            for lang in langs:

                xml_content.append('  <url>')

                xml_content.append(f'    <loc>{SITE_URL}/{lang}/{section_slug}</loc>')

                for l in langs:

                    xml_content.append(f'    <xhtml:link rel="alternate" hreflang="{_SITEMAP_HREFLANGS[l]}" href="{SITE_URL}/{l}/{section_slug}" />')

                default_lang = "en" if "en" in langs else langs[0]
                xml_content.append(f'    <xhtml:link rel="alternate" hreflang="x-default" href="{SITE_URL}/{default_lang}/{section_slug}" />')

                xml_content.append(f'    <changefreq>{changefreq}</changefreq>')

                xml_content.append(f'    <priority>{priority}</priority>')

                xml_content.append('  </url>')

        if anime_series_exists:
            for lang in ANIME_ROUTE_LANGS:
                xml_content.append('  <url>')
                xml_content.append(f'    <loc>{SITE_URL}/{lang}/anime</loc>')
                for anime_lang in ANIME_ROUTE_LANGS:
                    xml_content.append(
                        f'    <xhtml:link rel="alternate" hreflang="{_SITEMAP_HREFLANGS[anime_lang]}" '
                        f'href="{SITE_URL}/{anime_lang}/anime" />'
                    )
                xml_content.append(
                    f'    <xhtml:link rel="alternate" hreflang="x-default" '
                    f'href="{SITE_URL}/en/anime" />'
                )
                xml_content.append('    <changefreq>daily</changefreq>')
                xml_content.append('    <priority>0.9</priority>')
                xml_content.append('  </url>')

        

        # 文章页

        for article in sorted(
            articles_for_policy,
            key=_sitemap_updated_at_sort_key,
            reverse=True,
        ):
            slug = article["slug"]
            updated_at = article.get("updatedAt")
            article_langs = article.get("indexableLangs") or []

            if not article_langs:

                continue

            if hasattr(updated_at, "strftime"):
                lastmod = updated_at.strftime("%Y-%m-%d")
            elif updated_at:
                lastmod = str(updated_at)[:10]
            else:
                lastmod = "2026-01-01"

            escaped_slug = html.escape(str(slug), quote=True)

            path_suffix = f"/post/{escaped_slug}"

            for lang in article_langs:

                xml_content.append('  <url>')

                xml_content.append(f'    <loc>{SITE_URL}/{lang}{path_suffix}</loc>')

                _append_sitemap_hreflangs(xml_content, path_suffix, article_langs)

                xml_content.append(f'    <lastmod>{lastmod}</lastmod>')

                xml_content.append('    <changefreq>weekly</changefreq>')

                xml_content.append('    <priority>0.8</priority>')

                xml_content.append('  </url>')

            

        xml_content.append('</urlset>')



        return "\n".join(xml_content)



    try:

        if os.getenv('PUBLIC_CACHE_REDIS_URL'):
            from public_cache import cached

            body = cached(f'sitemap.xml:{SITE_URL}', _SITEMAP_TTL, build_sitemap)
        else:
            body = _cached_public_payload("sitemap.xml", _SITEMAP_TTL, build_sitemap)

        return Response(

            content=body,

            media_type="application/xml",

            headers={"Cache-Control": _content_cache_control(_SITEMAP_CACHE_CONTROL)},

        )

    except Exception as e:

        raise HTTPException(status_code=500, detail=str(e))


@app.head("/sitemap.xml")

def api_sitemap_head():

    return Response(

        content=b"",

        media_type="application/xml",

        headers={"Cache-Control": _content_cache_control(_SITEMAP_CACHE_CONTROL)},

    )



@app.get("/robots.txt", response_class=PlainTextResponse)

def api_robots():

    """动态生成 robots.txt"""

    content = f"""User-agent: *

Allow: /



# 阻止爬取后台API和管理页面

Disallow: /api/

Disallow: /admin/



Sitemap: {SITE_URL}/sitemap.xml

"""

    return content



# ==================== Trending API ====================



@app.get("/api/trending")

def api_get_trending():

    """获取热度排行榜 (Hacker News Algorithm)"""

    import json



    def load_trending():

        conn = get_connection()

        try:

            with conn.cursor() as cur:

                cur.execute("""

                    SELECT 

                        a.slug, a.title, a.cover_image, a.translations,

                        (

                            (a.views * 1 + 

                             (SELECT COUNT(*) FROM article_likes WHERE article_slug = a.slug) * 5 + 

                             (SELECT COUNT(*) FROM article_comments WHERE article_slug = a.slug) * 10)

                            /

                            POWER(GREATEST(EXTRACT(EPOCH FROM (NOW() - a.created_at))/3600, 0) + 2, 1.5)

                        ) as heat_score,
                        a.content, a.excerpt, a.meta_description

                    FROM articles a

                    WHERE a.status = 'published'

                    ORDER BY heat_score DESC, a.created_at DESC

                    LIMIT 5

                """)

                trending = []
                for slug, title, cover, raw_translations, heat, body, excerpt, description in cur.fetchall():
                    translations = json.loads(raw_translations) if isinstance(raw_translations, str) else (raw_translations or {})
                    locale_state = article_locale_state({
                        "title": title,
                        "content": body,
                        "excerpt": excerpt,
                        "meta_description": description,
                        "cover_image": cover,
                        "translations": translations,
                        "status": "published",
                    })
                    trending.append({
                        "slug": slug,
                        "title": title,
                        "cover_image": cover,
                        "translations": translations,
                        "heat_score": round(float(heat or 0), 1),
                        **locale_state,
                    })
                return trending

        finally:

            release_connection(conn)



    try:

        trending = _cached_public_payload("api:trending", _PUBLIC_ENDPOINT_TTL, load_trending)

        return JSONResponse(

            content={"success": True, "trending": trending},

            headers={"Cache-Control": "public, max-age=60, stale-while-revalidate=300"},

        )

    except Exception as e:

        print(f"获取排行榜失败: {e}")

        return {"success": False, "message": str(e)}





@app.get("/api/featured-videos")

def api_get_featured_videos():

    """获取有预告片的动漫列表，用于侧边栏视频组件 (改名避免被 AdBlock 拦截)"""

    def load_trailers():

        conn = get_connection()

        try:

            with conn.cursor() as cur:

                cur.execute("""

                    SELECT id, title, synopsis, trailer_url, cover_image

                    FROM anime_series

                    WHERE trailer_url IS NOT NULL AND trailer_url != ''

                    ORDER BY score DESC NULLS LAST

                    LIMIT 10

                """)

                rows = cur.fetchall()

                return [

                    {

                        "id": r[0],

                        "title": r[1],

                        "synopsis": r[2],

                        "trailer_url": r[3],

                        "cover_image": r[4],

                    } for r in rows

                ]

        finally:

            release_connection(conn)



    try:

        trailers = _cached_public_payload("api:featured-videos", _PUBLIC_ENDPOINT_TTL, load_trailers)

        return JSONResponse(

            content={"success": True, "trailers": trailers},

            headers={"Cache-Control": "public, max-age=60, stale-while-revalidate=300"},

        )

    except Exception as e:

        print(f"获取预告片列表失败: {e}")

        return {"success": False, "message": str(e)}



# ==================== Related Articles API ====================



@app.get("/api/articles/{slug}/related")

def api_get_related(slug: str, limit: int = 4):

    """

    智能相关文章推荐算法（三维评分）:

    1. 关键词重叠度 (权重 40%): 标题词语之间的 Jaccard 相似度

    2. 同类别加权 (权重 30%): 同一 category 的文章得分 +1

    3. 热度值 (权重 30%): 参考 trending 的 Hacker News 热度算法分

    最终分数 = 关键词分 * 0.4 + 分类分 * 0.3 + 热度分 * 0.3 (归一化后)

    """

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            # 1. 获取当前文章信息

            cur.execute(

                "SELECT title, category, keywords FROM articles WHERE slug = %s AND status = 'published'",

                (slug,)

            )

            current = cur.fetchone()

            if not current:

                return {"success": True, "related": []}



            current_title, current_category, current_keywords = current

            

            # 构建当前文章的关键词集合 (标题分词 + keywords 字段)

            title_words = set(current_title.lower().replace('-', ' ').split())

            stopwords = {'a', 'an', 'the', 'in', 'of', 'to', 'and', 'is', 'for', 'with', 'on', 'at', 'by', 'from', 'as'}

            title_words -= stopwords

            kw_set = title_words.copy()

            if current_keywords:

                for kw in current_keywords:

                    kw_set.update(kw.lower().split())



            # 2. 获取候选文章 (排除自身, 最多取最近 200 篇已发布)

            cur.execute("""

                SELECT

                    slug, title, category, keywords, excerpt, cover_image, date, translations,

                    (

                        (views * 1 +

                         likes_count * 5 +

                         comments_count * 10)

                        / POWER(GREATEST(EXTRACT(EPOCH FROM (NOW() - created_at))/3600, 0) + 2, 1.5)

                    ) as heat_score

                FROM articles a

                WHERE status = 'published' AND slug != %s

                ORDER BY created_at DESC

                LIMIT 200

            """, (slug,))

            candidates = cur.fetchall()



        if not candidates:

            return {"success": True, "related": []}



        # 3. 计算每篇候选文章的综合评分

        scored = []

        max_heat = max(float(r[8] or 0) for r in candidates) or 1.0



        for row in candidates:

            c_slug, c_title, c_category, c_keywords, c_excerpt, c_cover, c_date, c_translations, c_heat = row



            # 关键词 Jaccard 相似度

            c_words = set((c_title or '').lower().replace('-', ' ').split()) - stopwords

            if c_keywords:

                for kw in c_keywords:

                    c_words.update(kw.lower().split())

            intersection = len(kw_set & c_words)

            union = len(kw_set | c_words)

            keyword_score = intersection / union if union > 0 else 0



            # 同类别加权

            category_score = 1.0 if c_category == current_category else 0.0



            # 热度归一化

            heat_score_norm = float(c_heat or 0) / max_heat



            # 综合评分

            final_score = keyword_score * 0.4 + category_score * 0.3 + heat_score_norm * 0.3

            scored.append((final_score, c_slug, c_title, c_category, c_excerpt, c_cover, c_date, c_translations))



        # 4. 取 Top N

        scored.sort(key=lambda x: x[0], reverse=True)

        related = [

            {

                "slug": r[1],

                "title": r[2],

                "category": r[3],

                "excerpt": r[4],

                "coverImage": r[5],

                "date": r[6].isoformat() if r[6] else None,

                "translations": _summary_translations(r[7]),

                "score": round(r[0], 3)

            }

            for r in scored[:limit]

        ]



        from fastapi.responses import JSONResponse

        return JSONResponse(

            content={"success": True, "related": related},

            headers={"Cache-Control": "public, max-age=300, stale-while-revalidate=600"}

        )

    except Exception as e:

        print(f"获取相关文章失败: {e}")

        return {"success": True, "related": []}

    finally:

        release_connection(conn)





# ==================== Comments & Likes API ====================



@app.get("/api/articles/{slug}/comments")

def api_get_comments(slug: str):

    """获取文章评论"""

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("""

                SELECT c.id, c.content, c.created_at, u.name, u.picture

                FROM article_comments c

                JOIN users u ON c.user_id = u.id

                WHERE c.article_slug = %s

                ORDER BY c.created_at DESC

            """, (slug,))

            rows = cur.fetchall()

            comments = [

                {

                    "id": r[0],

                    "content": r[1],

                    "created_at": r[2],

                    "user_name": r[3],

                    "user_picture": r[4]

                } for r in rows

            ]

        from fastapi.responses import JSONResponse

        return JSONResponse(

            content={"success": True, "comments": comments},

            headers={"Cache-Control": "public, max-age=30, stale-while-revalidate=120"}

        )

    except Exception as e:

        print(f"获取评论失败: {e}")

        return {"success": False, "message": str(e)}

    finally:

        release_connection(conn)



@app.post("/api/articles/{slug}/comments")

@limiter.limit("5/minute")

async def api_post_comment(slug: str, request: Request, user_payload=Depends(require_user)):

    """发布新评论（需要登录，user_id 从服务器 JWT 中读取）"""

    body = await request.json()

    content = body.get("content", "").strip()

    

    if not content:

        raise HTTPException(status_code=400, detail="评论内容不能为空")

    if len(content) > 2000:

        raise HTTPException(status_code=400, detail="评论不能超过 2000 字")



    user_id = user_payload["user_id"]

        

    def _db_op():

        conn = get_connection()

        try:

            with conn.cursor() as cur:

                cur.execute("""

                    INSERT INTO article_comments (article_slug, user_id, content)

                    VALUES (%s, %s, %s)

                    RETURNING id, created_at

                """, (slug, user_id, content))

                row = cur.fetchone()

                

                cur.execute("SELECT name, picture FROM users WHERE id = %s", (user_id,))

                user_info = cur.fetchone()

                

                conn.commit()

                

            return {

                "success": True, 

                "comment": {

                    "id": row[0],

                    "content": content,

                    "created_at": row[1],

                    "user_name": user_info[0] if user_info else "Unknown",

                    "user_picture": user_info[1] if user_info else ""

                }

            }

        finally:

            release_connection(conn)

            

    try:

        import asyncio

        return await asyncio.to_thread(_db_op)

    except Exception as e:

        print(f"发布评论失败: {e}")

        raise HTTPException(status_code=500, detail="评论发布失败，请重试")



@app.get("/api/articles/{slug}/likes")

def api_get_likes(slug: str, user_id: int = None):

    """获取文章点赞数以及当前用户是否点赞"""

    conn = get_connection()

    try:

        with conn.cursor() as cur:

            cur.execute("SELECT COUNT(*) FROM article_likes WHERE article_slug = %s", (slug,))

            total_likes = cur.fetchone()[0]

            

            has_liked = False

            if user_id:

                cur.execute("SELECT 1 FROM article_likes WHERE article_slug = %s AND user_id = %s", (slug, user_id))

                has_liked = cur.fetchone() is not None

                

        return {"success": True, "likes": total_likes, "has_liked": has_liked}

    except Exception as e:

        return {"success": False, "message": str(e)}

    finally:

        release_connection(conn)



@app.post("/api/articles/{slug}/like")

@limiter.limit("10/minute")

async def api_toggle_like(slug: str, request: Request, user_payload=Depends(require_user)):

    """切换点赞状态（需要登录，user_id 从服务器 JWT 中读取）"""

    # user_id comes from the verified JWT — never trust the client

    user_id = user_payload["user_id"]

    

    def _db_op():

        conn = get_connection()

        try:

            with conn.cursor() as cur:

                cur.execute("SELECT 1 FROM article_likes WHERE article_slug = %s AND user_id = %s", (slug, user_id))

                exists = cur.fetchone() is not None

                

                if exists:

                    cur.execute("DELETE FROM article_likes WHERE article_slug = %s AND user_id = %s", (slug, user_id))

                    liked = False

                else:

                    cur.execute("INSERT INTO article_likes (article_slug, user_id) VALUES (%s, %s)", (slug, user_id))

                    liked = True

                    

                cur.execute("SELECT COUNT(*) FROM article_likes WHERE article_slug = %s", (slug,))

                total_likes = cur.fetchone()[0]

                

                conn.commit()

            return {"success": True, "likes": total_likes, "has_liked": liked}

        finally:

            release_connection(conn)

            

    try:

        import asyncio

        return await asyncio.to_thread(_db_op)

    except Exception as e:

        print(f"点赞失败: {e}")

        raise HTTPException(status_code=500, detail="操作失败，请重试")



@app.post("/api/admin/system/cleanup-images")

def api_admin_cleanup_images(req: Request, _admin=Depends(require_admin)):

    """管理员手动触发废弃图片清理"""

    try:

        from cleanup_images import cleanup_orphaned_images

        result = cleanup_orphaned_images(retention_hours=72)

        return {"success": True, "result": result}

    except Exception as e:

        return {"success": False, "error": str(e)}



@app.get("/api/admin/system-logs")

def get_system_logs(req: Request, limit: int = 200, module: str = None, level: str = None, _admin=Depends(require_admin)):

    conn = None

    try:

        import json

        conn = get_connection()

        with conn.cursor() as cur:

            query = "SELECT * FROM system_logs"

            params = []

            conditions = []

            if module and module != "全部":

                conditions.append("module = %s")

                params.append(module)

            if level and level != "ALL":

                conditions.append("level = %s")

                params.append(level)

            if conditions:

                query += " WHERE " + " AND ".join(conditions)

            

            query += " ORDER BY created_at DESC LIMIT %s"

            params.append(limit)

            

            cur.execute(query, tuple(params))

            if cur.description:

                cols = [desc[0] for desc in cur.description]

                logs = [dict(zip(cols, row)) for row in cur.fetchall()]

            else:

                logs = []

            

            for log in logs:

                if 'created_at' in log and log['created_at']:

                    log['created_at'] = log['created_at'].isoformat()

                if 'details' in log and isinstance(log['details'], str):

                    try:

                        log['details'] = json.loads(log['details'])

                    except:

                        pass

                        

            return {"success": True, "logs": logs}

    except Exception as e:

        return {"success": False, "error": str(e)}

    finally:

        if conn:

            release_connection(conn)



@app.post("/api/admin/system-logs/clear")

def clear_system_logs(req: Request, _admin=Depends(require_admin)):

    conn = None

    try:

        conn = get_connection()

        with conn.cursor() as cur:

            cur.execute("DELETE FROM system_logs")

            conn.commit()

            return {"success": True}

    except Exception as e:

        return {"success": False, "error": str(e)}

    finally:

        if conn:

            release_connection(conn)







# ==================== SSR Routes (Production) ====================



from ssr_renderer import (

    render_home_page, render_post_page,

    render_category_page, render_anime_page, render_static_page, DIST_DIR
)



HTML_CACHE_HEADERS = {
    "Cache-Control": "public, max-age=0, must-revalidate, s-maxage=300",
}


def html_response(content: str, status_code: int = 200) -> HTMLResponse:
    headers = ({**HTML_CACHE_HEADERS, 'Cache-Control': 'no-store'}
               if os.getenv('PUBLIC_CACHE_REDIS_URL') else HTML_CACHE_HEADERS)
    return HTMLResponse(content=content, status_code=status_code, headers=headers)


def _is_ssr_not_found(content: str) -> bool:
    return "404 Not Found" in (content or "") and "noindex, nofollow" in (content or "")


def _render_ssr_not_found(slug: str, lang: str) -> str:
    safe_slug = html.escape(str(slug), quote=True)
    safe_lang = html.escape(str(lang), quote=True)
    return (
        '<!doctype html><html lang="en"><head>'
        '<meta name="robots" content="noindex, nofollow">'
        "<title>404 Not Found | AnimePulse</title>"
        "</head><body>"
        f"<h1>404 Not Found</h1><p>Article not found: {safe_lang}/{safe_slug}</p>"
        "</body></html>"
    )



if APP_ENV == "production" and os.path.isdir(DIST_DIR):
    if os.getenv('SERVE_CONTAINER_UPLOADS') == '1':
        from pathlib import Path
        from fastapi.responses import FileResponse

        app.mount('/uploads', StaticFiles(directory=os.path.join(_PUBLIC_DIR, 'uploads')), name='uploads')
        for folder in ('placeholders', 'data'):
            app.mount(f'/{folder}', StaticFiles(directory=os.path.join(_PUBLIC_DIR, folder)), name=folder)

        def public_asset(request: Request):
            return FileResponse(Path(_PUBLIC_DIR) / request.url.path.lstrip('/'))

        for asset in ('favicon.svg', 'og-image.svg', 'anime_bg.png', 'anime-mascot.png',
                      'mascot.vrm', 'placeholder-anime.jpg'):
            app.add_api_route(f'/{asset}', public_asset, include_in_schema=False)

    # Mount static assets from the built Vite app

    assets_dir = os.path.join(DIST_DIR, "assets")

    if os.path.isdir(assets_dir):

        app.mount("/assets", StaticFiles(directory=assets_dir), name="static_assets")



    # Serve static files from dist root (favicon, vite.svg, etc.)

    @app.get("/vite.svg")

    async def serve_vite_svg():

        svg_path = os.path.join(DIST_DIR, "vite.svg")

        if os.path.exists(svg_path):

            with open(svg_path, "r") as f:

                return Response(content=f.read(), media_type="image/svg+xml")

        raise HTTPException(status_code=404)



    # SSR: Home page

    # ==================== RSS Feed (For Google Publisher Center) ====================

    @app.get("/rss.xml", response_class=Response)

    async def get_rss_feed():

        conn = get_connection()

        try:

            with conn.cursor() as cur:

                cur.execute("""

                    SELECT slug, title, excerpt, date, cover_image, author

                    FROM articles 

                    WHERE status = 'published' 

                    ORDER BY date DESC LIMIT 20

                """)

                rows = cur.fetchall()

            

            # 基础 URL

            site_url = "https://example.com"

            

            # 构建 RSS XML

            items = []

            import email.utils

            from datetime import datetime

            

            for row in rows:

                slug, title, excerpt, date_str, cover, author = row

                post_url = f"{site_url}/zh/post/{slug}"

                

                # 转换日期为 RFC 2822 格式 (RSS标准)

                try:

                    dt = datetime.fromisoformat(date_str.replace("Z", "+00:00"))

                    pub_date = email.utils.format_datetime(dt)

                except:

                    pub_date = date_str

                    

                # 处理 HTML 转义

                import html

                safe_title = html.escape(title or "")

                safe_excerpt = html.escape(excerpt or "")

                

                # 构建带有图片的 RSS item

                image_tag = ""

                if cover:

                    abs_cover = cover if cover.startswith("http") else f"{site_url}{cover}"

                    image_tag = f'<enclosure url="{abs_cover}" type="image/jpeg" />'

                

                items.append(f"""

                <item>

                    <title>{safe_title}</title>

                    <link>{post_url}</link>

                    <guid isPermaLink="true">{post_url}</guid>

                    <pubDate>{pub_date}</pubDate>

                    <description><![CDATA[{safe_excerpt}]]></description>

                    {image_tag}

                </item>

                """)

                

            rss_content = f"""<?xml version="1.0" encoding="UTF-8"?>

<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom">

  <channel>

    <title>AnimePulse - 动漫资讯与新番推荐</title>

    <link>{site_url}</link>

    <description>获取最新的动漫新闻、深度评测、排行榜和观看指南。</description>

    <language>zh-cn</language>

    <atom:link href="{site_url}/rss.xml" rel="self" type="application/rss+xml" />

    {"".join(items)}

  </channel>

</rss>"""

            

            return Response(content=rss_content, media_type="application/xml")

            

        except Exception as e:

            return Response(content=f"Error generating RSS: {e}", status_code=500)

        finally:

            release_connection(conn)





    # Keep language-prefixed pages as the only indexable public URLs.
    @app.get("/", include_in_schema=False)
    @app.get("/anime", include_in_schema=False)
    @app.get("/news", include_in_schema=False)
    @app.get("/reviews", include_in_schema=False)
    @app.get("/rankings", include_in_schema=False)
    @app.get("/guide", include_in_schema=False)
    @app.get("/anime-news", include_in_schema=False)
    @app.get("/manga", include_in_schema=False)
    @app.get("/games", include_in_schema=False)
    @app.get("/classic-anime", include_in_schema=False)
    @app.get("/search", include_in_schema=False)
    @app.get("/about", include_in_schema=False)
    @app.get("/contact", include_in_schema=False)
    @app.get("/privacy", include_in_schema=False)
    @app.get("/bookmarks", include_in_schema=False)
    @app.get("/history", include_in_schema=False)
    async def redirect_unlocalized_public_page(request: Request):

        destination = "/en" if request.url.path == "/" else f"/en{request.url.path}"

        if request.url.query:

            destination = f"{destination}?{request.url.query}"

        return RedirectResponse(url=destination, status_code=301)



    # SSR: Catch-all routes must be at the very bottom

    @app.get("/{lang}", response_class=HTMLResponse)

    async def ssr_home(lang: str = "en"):

        if lang not in SUPPORTED_LANGS:
            return html_response(_render_ssr_not_found("", lang), status_code=404)

        articles = None
        if os.getenv('PUBLIC_CACHE_REDIS_URL'):
            from public_cache import cached

            articles = cached('articles:default', _ARTICLES_TTL, load_article_summaries)
        html = render_home_page(lang, articles=articles)

        if html:

            return html_response(html)

        return _serve_index()



    _cached_index_html = None
    _cached_index_version = None

    def _serve_index():

        global _cached_index_html, _cached_index_version
        index_path = os.path.join(DIST_DIR, "index.html")
        stat = os.stat(index_path)
        current_version = (stat.st_mtime_ns, stat.st_size)
        if _cached_index_html is None or _cached_index_version != current_version:

            with open(index_path, "r", encoding="utf-8") as f:

                _cached_index_html = f.read()
                _cached_index_version = current_version

        return html_response(_cached_index_html)



    # SSR: Article page

    @app.get("/post/{slug}", include_in_schema=False)

    async def redirect_legacy_post(slug: str, request: Request):

        destination = f"/en/post/{quote(str(slug).strip('/'), safe='')}"

        if request.url.query:

            destination = f"{destination}?{request.url.query}"

        return RedirectResponse(url=destination, status_code=301)



    @app.get("/{lang}/post/{slug}", response_class=HTMLResponse)

    async def ssr_post(slug: str, lang: str = "en"):

        if lang not in SUPPORTED_LANGS:
            return html_response(_render_ssr_not_found(slug, lang), status_code=404)

        if os.getenv('PUBLIC_CACHE_REDIS_URL'):
            from public_cache import cached

            article = cached(f'article:{slug}', _ARTICLE_DETAIL_TTL,
                             lambda: get_article(slug, track_view=False), slug=slug)
        else:
            article = get_article(slug, track_view=False)
        if not article:
            return html_response(_render_ssr_not_found(slug, lang), status_code=404)

        locale_state = article_locale_state(article)
        available_langs = locale_state["availableLangs"]
        if lang not in available_langs:
            canonical_lang = locale_state["canonicalLang"]
            if canonical_lang:
                destination = f"/{canonical_lang}/post/{quote(str(slug).strip('/'), safe='')}"
                return RedirectResponse(url=destination, status_code=301)
            return html_response(_render_ssr_not_found(slug, lang), status_code=404)

        html = render_post_page(
            slug,
            lang,
            article=article,
            locale_state=locale_state,
        )

        if html:

            if _is_ssr_not_found(html):

                return html_response(html, status_code=404)

            return html_response(html)

        return HTMLResponse(content="SSR unavailable", status_code=503)



    # SSR: Anime page

    @app.get("/{lang}/anime", response_class=HTMLResponse)

    async def ssr_anime(lang: str = "en"):

        if lang not in ['en', 'zh', 'ja', 'ko']:

            return _serve_index()

        html = render_anime_page(lang)

        if html:

            return html_response(html)

        return _serve_index()



    # SSR: Category pages

    @app.get("/{lang}/news", response_class=HTMLResponse)

    async def ssr_news(lang: str = "en"):

        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()

        html = render_category_page("新闻", "News" if lang != "zh" else "新闻资讯", lang, url_slug="news")
        if html: return html_response(html)

        return _serve_index()



    @app.get("/{lang}/reviews", response_class=HTMLResponse)

    async def ssr_reviews(lang: str = "en"):

        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()

        html = render_category_page("评测", "Reviews" if lang != "zh" else "深度评测", lang, url_slug="reviews")
        if html: return html_response(html)

        return _serve_index()



    @app.get("/{lang}/rankings", response_class=HTMLResponse)

    async def ssr_rankings(lang: str = "en"):

        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()

        html = render_category_page("排行榜", "Rankings" if lang != "zh" else "动漫排行榜", lang, url_slug="rankings")
        if html: return html_response(html)

        return _serve_index()



    @app.get("/{lang}/guide", response_class=HTMLResponse)

    async def ssr_guide(lang: str = "en"):

        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()

        html = render_category_page("指南", "Guides" if lang != "zh" else "观看指南", lang, url_slug="guide")
        if html: return html_response(html)

        return _serve_index()



    @app.get("/{lang}/anime-news", response_class=HTMLResponse)
    async def ssr_anime_news(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_category_page("新番速报", "New Seasons" if lang != "zh" else "新番速报", lang, url_slug="anime-news")
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/manga", response_class=HTMLResponse)
    async def ssr_manga(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_category_page("漫画资讯", "Manga" if lang != "zh" else "漫画资讯", lang, url_slug="manga")
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/games", response_class=HTMLResponse)
    async def ssr_games(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_category_page("游戏资讯", "Games" if lang != "zh" else "游戏资讯", lang, url_slug="games")
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/classic-anime", response_class=HTMLResponse)
    async def ssr_classic_anime(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_category_page("经典老番", "Classic Anime" if lang != "zh" else "经典老番", lang, url_slug="classic-anime")
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/search", response_class=HTMLResponse)
    async def ssr_search(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_static_page("search", lang)
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/about", response_class=HTMLResponse)
    async def ssr_about(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_static_page("about", lang)
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/contact", response_class=HTMLResponse)
    async def ssr_contact(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_static_page("contact", lang)
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{lang}/privacy", response_class=HTMLResponse)
    async def ssr_privacy(lang: str = "en"):
        if lang not in ['en', 'zh', 'ja', 'ko']: return _serve_index()
        html = render_static_page("privacy", lang)
        if html: return html_response(html)
        return _serve_index()

    @app.get("/{filename}.txt")
    async def serve_txt_files(filename: str):
        from fastapi.responses import FileResponse
        filepath = _resolve_public_txt_path(filename)
        if filepath and os.path.isfile(filepath):
            return FileResponse(filepath)
        raise HTTPException(status_code=404, detail="File not found")


    # Catch-all: serve index.html for remaining SPA routes (about, contact, privacy, admin)

    @app.get("/{full_path:path}", response_class=HTMLResponse)

    async def ssr_catchall(full_path: str):

        # Don't catch API routes

        if full_path.startswith("api/"):

            raise HTTPException(status_code=404)

        return _serve_index()



    print("📦 Production mode: serving built static files from dist/ with SSR")



# ==================== Server Start ====================



if __name__ == "__main__":

    print(f"""

🚀 API Server starting at http://localhost:{PORT}

🔒 Admin auth: JWT-based (whitelist: {os.environ.get('ADMIN_EMAILS', 'not configured — all users allowed')})

🌐 CORS origins: {ALLOWED_ORIGINS}

📦 Mode: {APP_ENV}



Available endpoints:

  GET    /api/articles        - Get all published articles

  GET    /api/articles/{{slug}} - Get single article

  GET    /api/drafts          - Get all drafts

  POST   /api/admin/login     - Admin login (JWT)

  POST   /api/publish/{{slug}} - Publish a draft (auth required)

  POST   /api/unpublish/{{slug}} - Unpublish (auth required)

  DELETE /api/articles/{{slug}} - Delete (auth required)

  POST   /api/track           - Track page view

  GET    /api/stats           - Get analytics stats

  GET    /api/anime           - Get all anime series

    """)

    uvicorn.run(app, host=API_HOST, port=PORT)
