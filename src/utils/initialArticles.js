export function readInitialHomeArticles() {
    if (typeof window === 'undefined') return null

    const ssrArticles = window.__ANIMEPULSE_INITIAL_ARTICLES__
    if (Array.isArray(ssrArticles) && ssrArticles.length > 0) {
        return ssrArticles
    }

    try {
        const stored = sessionStorage.getItem('home_articles_cache')
        if (!stored) return null
        const parsed = JSON.parse(stored)
        return Array.isArray(parsed) && parsed.length > 0 ? parsed : null
    } catch (e) {
        return null
    }
}
