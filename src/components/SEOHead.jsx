import { useEffect } from 'react'
import { createPortal } from 'react-dom'
import { Helmet } from 'react-helmet-async'
import { normalizeMetaDescription, normalizeMetaTitle } from '../utils/seoMeta'

const SITE_URL = 'https://example.com'
const LANGS = ['en', 'zh', 'ja', 'ko']
const DEFAULT_LANG = 'en'
const HTML_LANGS = { en: 'en', zh: 'zh-CN', ja: 'ja', ko: 'ko' }
const OG_LOCALES = { en: 'en_US', zh: 'zh_CN', ja: 'ja_JP', ko: 'ko_KR' }

function escapeJsonLdForScript(value) {
    return String(value)
        .replace(/</g, '\\u003c')
        .replace(/\u2028/g, '\\u2028')
        .replace(/\u2029/g, '\\u2029')
}

function getCanonicalPath(url) {
    const rawPath = url || (typeof window !== 'undefined' ? window.location.pathname : '')
    if (!rawPath || rawPath === '/') return ''

    const pathOnly = rawPath.split('?')[0].split('#')[0]
    const withLeadingSlash = pathOnly.startsWith('/') ? pathOnly : `/${pathOnly}`
    const normalizedPath = withLeadingSlash.replace(/\/+$/, '')

    const legacyArticleMatch = normalizedPath.match(/^\/post\/(.+)$/)
    if (legacyArticleMatch) {
        return `/${DEFAULT_LANG}/post/${legacyArticleMatch[1]}`
    }

    const localizedArticleMatch = normalizedPath.match(/^\/([a-z]{2})\/post\/(.+)$/)
    if (localizedArticleMatch && !LANGS.includes(localizedArticleMatch[1])) {
        return `/${DEFAULT_LANG}/post/${localizedArticleMatch[2]}`
    }

    return normalizedPath
}

function SEOHead({
    title = 'AnimePulse - 你的专业动漫资讯平台',
    description = '获取最新的动漫新闻、深度评测、排行榜和观看指南。AnimePulse 为全球动漫迷提供专业的内容服务。',
    keywords = '动漫, 新番, 评测, 排行榜, 观看指南, anime, 日本动画',
    image = '/og-image.svg',
    url = '',
    type = 'website',      // 'website' | 'article'
    datePublished = '',    // 文章发布日期 (ISO 格式)
    author = '',           // 文章作者
    noIndex = false,       // true → noindex,nofollow (404/dead pages)
    robots = '',
    lang = '',
    alternateLangs = null,
    jsonLd = '',
    children,
}) {
    const canonicalPath = getCanonicalPath(url)
    const fullUrl = `${SITE_URL}${canonicalPath}`
    const pathLang = canonicalPath.match(/^\/([a-z]{2})(?:\/|$)/)?.[1]
    const activeLang = LANGS.includes(lang) ? lang : (LANGS.includes(pathLang) ? pathLang : DEFAULT_LANG)
    const seoTitle = normalizeMetaTitle(title)
    const finalDescription = normalizeMetaDescription(description, {
        title: seoTitle,
        fallbackText: description,
    })
    const robotsDirective = robots || (noIndex ? 'noindex, nofollow' : 'max-image-preview:large')
    const indexable = !robotsDirective.trim().toLowerCase().startsWith('noindex')

    useEffect(() => {
        const timer = window.setTimeout(() => {
            document
                .querySelectorAll('head [data-ssr-seo="true"]')
                .forEach(node => node.parentNode?.removeChild(node))
        }, 0)

        return () => window.clearTimeout(timer)
    }, [fullUrl, seoTitle])

    // 确保 og:image 是绝对 URL
    const absoluteImage = image
        ? (image.startsWith('http') ? image : `${SITE_URL}${image}`)
        : `${SITE_URL}/og-image.svg`

    // 解析出通用的无语言前缀路径，用于生成 hreflang 标签
    const genericPath = (canonicalPath || '/').replace(/^\/[a-z]{2}(\/|$)/, '/').replace(/\/+$/, '') || '/';
    const selectedLangs = Array.isArray(alternateLangs)
        ? alternateLangs.filter(item => LANGS.includes(item))
        : LANGS
    const safeJsonLd = jsonLd ? escapeJsonLdForScript(jsonLd) : ''
    const jsonLdPortal = safeJsonLd && typeof document !== 'undefined'
        ? createPortal(
            <script type="application/ld+json" data-client-jsonld="true">{safeJsonLd}</script>,
            document.head,
        )
        : null

    return (
        <>
            <Helmet htmlAttributes={{ lang: HTML_LANGS[activeLang] }}>
            {/* Basic Meta */}
            <title>{seoTitle}</title>
            <meta name="description" content={finalDescription} />
            <meta name="keywords" content={keywords} />
            {/* Robots: noindex for dead/invalid pages, normal crawl for live pages */}
            <meta name="robots" content={robotsDirective} />

            {/* Open Graph */}
            <meta property="og:type" content={type} />
            <meta property="og:title" content={seoTitle} />
            <meta property="og:description" content={finalDescription} />
            <meta property="og:image" content={absoluteImage} />
            <meta property="og:image:width" content="1200" />
            <meta property="og:image:height" content="630" />
            <meta property="og:url" content={fullUrl} />
            <meta property="og:site_name" content="AnimePulse" />
            <meta property="og:locale" content={OG_LOCALES[activeLang]} />

            {/* 文章专用 meta */}
            {type === 'article' && datePublished && (
                <meta property="article:published_time" content={datePublished} />
            )}
            {type === 'article' && author && (
                <meta property="article:author" content={author} />
            )}

            {/* Twitter Card */}
            <meta name="twitter:card" content="summary_large_image" />
            <meta name="twitter:title" content={seoTitle} />
            <meta name="twitter:description" content={finalDescription} />
            <meta name="twitter:image" content={absoluteImage} />

            {/* Canonical + hreflang — omit for noIndex pages to avoid link equity flowing to dead URLs */}
            {indexable && (
                <>
                    <link rel="canonical" href={fullUrl} />
                    {selectedLangs.map(l => (
                        <link key={l} rel="alternate" hrefLang={l === 'zh' ? 'zh-CN' : l} href={`${SITE_URL}/${l}${genericPath === '/' ? '' : genericPath}`} />
                    ))}
                    <link rel="alternate" hrefLang="x-default" href={`${SITE_URL}/en${genericPath === '/' ? '' : genericPath}`} />
                </>
            )}

            {/* 子组件 (JSON-LD 等) */}
                {children}
            </Helmet>
            {jsonLdPortal}
        </>
    )
}

export default SEOHead
