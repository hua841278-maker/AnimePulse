export const SUPPORTED_ARTICLE_LANGS = ['en', 'zh', 'ja', 'ko']

function plainLength(value) {
    return String(value || '')
        .replace(/<[^>]+>/g, ' ')
        .replace(/\s+/g, ' ')
        .trim()
        .length
}

function translationBody(data) {
    return data?.html_content || data?.content || data?.body || ''
}

function hasLocalePreview(data) {
    return plainLength(data?.title) >= 4
        && Boolean(translationBody(data) || plainLength(data?.excerpt || data?.meta_description || data?.metaDescription))
}

export function getAvailableArticleLangs(article) {
    if (!article) return []
    if (Array.isArray(article.availableLangs)) {
        return article.availableLangs.filter(lang => SUPPORTED_ARTICLE_LANGS.includes(lang))
    }

    const available = []
    // List and trending responses can carry a translated preview without the body.
    // The legacy top-level article fields represent Chinese.
    if (
        hasLocalePreview(article.translations?.zh)
        || hasLocalePreview(article)
        || (
            plainLength(article.title) >= 4
            && Object.keys(article.translations || {}).length === 0
        )
    ) {
        available.push('zh')
    }
    for (const lang of SUPPORTED_ARTICLE_LANGS.filter(value => value !== 'zh')) {
        if (hasLocalePreview(article.translations?.[lang])) {
            available.push(lang)
        }
    }
    return available
}

export function getArticleLanguage(article, requestedLang = 'en') {
    const available = getAvailableArticleLangs(article)
    if (available.includes(requestedLang)) return requestedLang
    if (available.includes(article?.canonicalLang)) return article.canonicalLang
    return available[0] || null
}

export function getArticleHref(article, requestedLang = 'en') {
    const lang = getArticleLanguage(article, requestedLang)
    if (!lang || !article?.slug) return null
    return `/${lang}/post/${encodeURIComponent(article.slug)}`
}
