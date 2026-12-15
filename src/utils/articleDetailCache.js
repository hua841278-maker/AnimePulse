import { API_BASE } from '../config'

const DETAIL_CACHE_PREFIX = 'article_detail_cache:'
const DETAIL_CACHE_TTL = 10 * 60 * 1000
const inflightDetailPrefetches = new Map()

function cacheKey(slug) {
    return `${DETAIL_CACHE_PREFIX}${slug}`
}

export function cacheArticleDetail(article) {
    if (typeof window === 'undefined' || !article?.slug) return
    try {
        sessionStorage.setItem(cacheKey(article.slug), JSON.stringify({
            savedAt: Date.now(),
            article,
        }))
    } catch {
        // Session storage can be unavailable or full; the network fallback still works.
    }
}

export function readCachedArticleDetail(slug) {
    if (typeof window === 'undefined' || !slug) return null

    const initial = window.__ANIMEPULSE_INITIAL_ARTICLE__
    if (initial?.slug === slug) {
        cacheArticleDetail(initial)
        return initial
    }

    try {
        const raw = sessionStorage.getItem(cacheKey(slug))
        if (!raw) return null
        const parsed = JSON.parse(raw)
        if (!parsed?.article || Date.now() - Number(parsed.savedAt || 0) > DETAIL_CACHE_TTL) {
            sessionStorage.removeItem(cacheKey(slug))
            return null
        }
        return parsed.article
    } catch {
        return null
    }
}

export function prefetchArticleDetail(slug) {
    if (typeof window === 'undefined' || !slug) return Promise.resolve(null)

    const cached = readCachedArticleDetail(slug)
    if (cached) return Promise.resolve(cached)
    if (inflightDetailPrefetches.has(slug)) return inflightDetailPrefetches.get(slug)

    const request = fetch(`${API_BASE}/api/articles/${slug}`)
        .then((res) => (res.ok ? res.json() : null))
        .then((data) => {
            if (data?.success && data.article) {
                cacheArticleDetail(data.article)
                return data.article
            }
            return null
        })
        .catch(() => null)
        .finally(() => {
            inflightDetailPrefetches.delete(slug)
        })

    inflightDetailPrefetches.set(slug, request)
    return request
}

export function prefetchArticleDetails(articles, { limit = 5 } = {}) {
    if (typeof window === 'undefined' || !Array.isArray(articles) || articles.length === 0) return

    const work = () => {
        articles.slice(0, limit).forEach((article, index) => {
            if (!article?.slug || readCachedArticleDetail(article.slug)) return
            window.setTimeout(() => {
                prefetchArticleDetail(article.slug)
            }, index * 350)
        })
    }

    if ('requestIdleCallback' in window) {
        window.requestIdleCallback(work, { timeout: 2500 })
    } else {
        window.setTimeout(work, 1200)
    }
}
