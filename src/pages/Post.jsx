import { useParams, Link, useNavigate } from 'react-router-dom'
import { useState, useEffect, useCallback, lazy, Suspense } from 'react'
import { API_BASE } from '../config'
import { useLang } from '../context/LanguageContext'
import { getTranslatedField } from '../utils/langUtils'
import { getArticleHref } from '../utils/articleLanguages'
import { getOptimizedImageSrc, getOriginalImageSrc, getPlaceholderImage } from '../utils/imageHelper'
import { escapeHtml, sanitizeArticleHtml } from '../utils/sanitizeHtml'
import { formatArticleContent } from '../utils/formatArticleContent'
import { enhanceArticleImageHtml, installArticleImageFallbacks } from '../utils/articleImages'
import { cacheArticleDetail, readCachedArticleDetail } from '../utils/articleDetailCache'
import SEOHead from '../components/SEOHead'
import LikeButton from '../components/LikeButton'
import BookmarkButton from '../components/BookmarkButton'
import './Post.css'

const PostSidebar = lazy(() => import('../components/PostSidebar'))
const Comments = lazy(() => import('../components/Comments'))
const RelatedArticles = lazy(() => import('../components/RelatedArticles'))



// Mock post data
const MOCK_POST = {
    slug: 'demon-slayer-season-4-review',
    title: '《鬼灭之刃》第四季深度评测：柱训练篇的精彩与期待',
    excerpt: 'ufotable 再次展现了其顶级的动画制作水准，柱训练篇虽然节奏平缓，却为接下来的无限城决战埋下了重要伏笔...',
    category: '评测',
    coverImage: 'https://picsum.photos/seed/demon-slayer/1200/600',
    date: '2026-01-27',
    readTime: 8,
    author: '动漫小编',
    content: `
## TL;DR Key Points

- **Animation Quality**: ufotable delivers industry-leading production values
- **Pacing**: Hashira Training arc is deliberate but crucial for character development
- **Setup**: Excellent buildup for the Infinity Castle arc

**Recommended for**: All Demon Slayer fans!
  `
}


// Category mock — names resolved dynamically in Post component with t
const MOCK_CATEGORY_SLUGS = [
    { slug: 'news',     catKey: '新闻资讯', count: 45 },
    { slug: 'anime-news', catKey: '新番速报', count: 32 },
    { slug: 'rankings', catKey: '排行榜',   count: 18 }
]

function Post() {
    const { slug } = useParams()
    const navigate = useNavigate()
    const [post, setPost] = useState(() => readCachedArticleDetail(slug))
    const [loading, setLoading] = useState(() => !readCachedArticleDetail(slug))
    const [loadError, setLoadError] = useState(null)
    const [related, setRelated] = useState([])
    const [deferredWidgetsReady, setDeferredWidgetsReady] = useState(false)
    const { t, lang } = useLang()

    const redirectIfUnavailable = useCallback((article) => {
        if (!Array.isArray(article?.availableLangs) || !lang) return false
        if (article.availableLangs.includes(lang)) return false
        const targetLang = article.canonicalLang || article.availableLangs[0]
        if (!targetLang) return false
        navigate(`/${targetLang}/post/${encodeURIComponent(article.slug || slug)}`, { replace: true })
        return true
    }, [lang, navigate, slug])

    const mockCategories = MOCK_CATEGORY_SLUGS.map(c => ({
        slug: c.slug,
        name: t.categoryPage?.relatedLabels?.[c.catKey] || c.catKey,
        count: c.count
    }))

    useEffect(() => {
        const cached = readCachedArticleDetail(slug)
        setDeferredWidgetsReady(false)
        if (cached) {
            if (redirectIfUnavailable(cached)) return undefined
            setPost(cached)
            setLoading(false)
        } else {
            setLoading(true)
        }
        setLoadError(null)

        let controller
        let timeoutId
        let refreshDelayId

        const loadArticle = () => {
            controller = new AbortController()
            timeoutId = setTimeout(() => controller.abort(), 8000)

            fetch(`${API_BASE}/api/articles/${slug}`, { signal: controller.signal })
                .then(res => res.json())
                .then(data => {
                    if (data.success && data.article) {
                        if (redirectIfUnavailable(data.article)) return
                        setPost(data.article)
                        cacheArticleDetail(data.article)
                        try {
                            const a = data.article
                            const entry = {
                                slug: a.slug,
                                title: a.title,
                                category: a.category,
                                coverImage: a.coverImage,
                                date: a.date,
                                visitedAt: new Date().toISOString()
                            }
                            const saved = JSON.parse(localStorage.getItem('reading_history') || '[]')
                            const filtered = saved.filter(h => h.slug !== a.slug)
                            const updated = [entry, ...filtered].slice(0, 50)
                            localStorage.setItem('reading_history', JSON.stringify(updated))
                        } catch {
                            // Ignore local history write failures.
                        }
                    }
                })
                .catch(err => {
                    if (err.name === 'AbortError') {
                        setLoadError('timeout')
                    } else {
                        console.error('Failed to fetch article:', err)
                        setLoadError('network')
                    }
                })
                .finally(() => {
                    clearTimeout(timeoutId)
                    setLoading(false)
                })
        }

        if (cached) {
            refreshDelayId = window.setTimeout(loadArticle, 1200)
        } else {
            loadArticle()
        }

        return () => {
            if (refreshDelayId) window.clearTimeout(refreshDelayId)
            controller?.abort()
            clearTimeout(timeoutId)
        }
    }, [slug, redirectIfUnavailable])

    useEffect(() => {
        if (loading || !post) {
            setDeferredWidgetsReady(false)
            return undefined
        }

        const showDeferredWidgets = () => setDeferredWidgetsReady(true)

        const timeoutId = window.setTimeout(showDeferredWidgets, 1200)
        return () => window.clearTimeout(timeoutId)
    }, [loading, post])


    useEffect(() => {
        if (!slug) return
        const loadRelated = () => {
            fetch(`${API_BASE}/api/articles/${slug}/related?limit=10`)
                .then(res => res.json())
                .then(data => { if (data.success) setRelated(data.related) })
                .catch(() => {})
        }

        const timeoutId = window.setTimeout(loadRelated, 1000)
        return () => window.clearTimeout(timeoutId)
    }, [slug])


    // Cleanup broken images and tracking pixels
    useEffect(() => {
        if (loading || !post) return undefined
        return installArticleImageFallbacks(document.querySelector('.post-content'))
    }, [loading, post, lang]);

    // Helper to get translated field or fallback to default
    const getTrans = (field) => getTranslatedField(post, lang, field)

    // Helper to get strictly the translated field, without falling back to the default language
    const getStrictTrans = (field) => {
        if (post.translations && post.translations[lang] && post.translations[lang][field]) {
            return post.translations[lang][field];
        }
        return null;
    }

    useEffect(() => {
        if (loading || post || typeof document === 'undefined') return undefined

        let robotsMeta = document.querySelector('meta[name="robots"]')
        if (!robotsMeta) {
            robotsMeta = document.createElement('meta')
            robotsMeta.setAttribute('name', 'robots')
            document.head.appendChild(robotsMeta)
        }
        robotsMeta.setAttribute('content', 'noindex, nofollow')

        const canonical = document.querySelector('link[rel="canonical"]')
        if (canonical) canonical.remove()
        document.title = '404 Not Found - AnimePulse'
        return undefined
    }, [loading, post])

    if (loading) {
        return <div className="container" style={{ padding: '4rem', textAlign: 'center' }}>{t.post.loading}</div>
    }

    if (!post) {
        return (
            <div className="container" style={{ padding: '4rem', textAlign: 'center' }}>
                <h2>{t.post.notFound}</h2>
                {loadError && (
                    <p role="status">
                        {loadError === 'timeout'
                            ? 'The article took too long to load.'
                            : 'The article could not be loaded.'}
                    </p>
                )}
                <Link to="/">{t.post.backHome}</Link>
            </div>
        )
    }

    const displayContent = getStrictTrans('html_content') || getStrictTrans('content') || post.html_content || post.content;
    const postImage = post.coverImage || getPlaceholderImage(post.slug)
    const optimizedPostImage = getOptimizedImageSrc(postImage)
    const optimizedContent = enhanceArticleImageHtml(displayContent)

    // Generate Schema.org JSON-LD dynamically
    const schemaData = post.schemaData || {};
    const articleIndexable = !Array.isArray(post.indexableLangs) || post.indexableLangs.includes(lang)
    const baseSchema = {
        "@context": "https://schema.org",
        "@type": (post.category === '评测' || schemaData.ratingValue) ? "Review" : "Article",
        "headline": getTrans('title'),
        "image": [postImage],
        "datePublished": post.date,
        "author": [{
            "@type": "Person",
            "name": post.author || "AnimePulse"
        }],
        "publisher": {
            "@type": "Organization",
            "name": "AnimePulse",
            "logo": {
                "@type": "ImageObject",
                "url": `${window.location.origin}/logo.png`
            }
        }
    };

    // If it's a review or has rating info
    if (schemaData.ratingValue) {
        baseSchema.reviewRating = {
            "@type": "Rating",
            "ratingValue": schemaData.ratingValue,
            "bestRating": "5"
        };
        baseSchema.itemReviewed = {
            "@type": "CreativeWork",
            "name": getTrans('title')
        };
    }
    
    // Add additional rich info if available
    if (schemaData.episodes) {
        baseSchema.numberOfEpisodes = schemaData.episodes;
    }
    if (schemaData.director) {
        baseSchema.director = {
            "@type": "Person",
            "name": schemaData.director
        };
    }

    return (
        <>
            <SEOHead
                title={`${getTrans('title')} | AnimePulse`}
                description={getTrans('excerpt') || getTrans('meta_description')}
                image={postImage}
                url={`/${lang}/post/${post.slug}`}
                type="article"
                datePublished={post.date}
                author={post.author}
                lang={lang}
                alternateLangs={Array.isArray(post.indexableLangs) ? post.indexableLangs : null}
                noIndex={!articleIndexable}
            >
                <script type="application/ld+json">
                    {JSON.stringify(baseSchema)}
                </script>
            </SEOHead>

            <div className="container container-post">
                <div className="post-layout grid-layout grid-2-col">
                    {/* Article Content */}
                    <article className="post-article">
                        {/* Header */}
                        <header className="post-header">
                            <span className="tag">
                                {post.category ? (t.categoryPage?.relatedLabels?.[post.category.trim()] || post.category.trim()) : ''}
                            </span>
                            <h1 className="post-title">{getTrans('title')}</h1>
                            <div className="post-meta">
                                <span className="meta-author">
                                    <span className="author-avatar">✍️</span>
                                    {post.author}
                                </span>
                                <span className="meta-divider">|</span>
                                <span className="meta-date">{post.date}</span>
                                <span className="meta-divider">|</span>
                                <span className="meta-read-time">{post.readTime} {t.post.minRead}</span>
                            </div>
                        </header>

                        <div className="post-cover">
                            <img
                                src={optimizedPostImage}
                                alt={getTrans('title')}
                                referrerPolicy="no-referrer"
                                fetchPriority="high"
                                decoding="async"
                                onError={(e) => {
                                    const placeholderImage = getPlaceholderImage(post.slug)
                                    const currentSrc = e.currentTarget.getAttribute('src')
                                    const originalSrc = getOriginalImageSrc(currentSrc)
                                    if (currentSrc !== originalSrc) {
                                        e.currentTarget.src = originalSrc
                                    } else if (currentSrc !== placeholderImage) {
                                        e.currentTarget.src = placeholderImage
                                    }
                                }}
                            />
                        </div>

                        {/* Content */}
                        <div className="post-content" dangerouslySetInnerHTML={{ __html: injectMidArticleRelated(sanitizeArticleHtml(formatArticleContent(optimizedContent)), related, t.post.midRelatedLabel, lang) }} />

                        {/* Tags & Actions */}
                        <footer className="post-footer">
                            <div className="post-tags" style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center' }}>
                                {post.category && (
                                    <span className="tag">
                                        {t.categoryPage?.relatedLabels?.[post.category.trim()] || post.category.trim()}
                                    </span>
                                )}
                            </div>
                            <div className="post-actions" style={{ marginTop: '1rem', display: 'flex', gap: '10px', justifyContent: 'flex-end' }}>
                                <BookmarkButton article={post} />
                                <LikeButton slug={post.slug} />
                            </div>
                        </footer>

                        {deferredWidgetsReady && (
                            <Suspense fallback={null}>
                                {/* Comments Section */}
                                <Comments slug={post.slug} />
                            </Suspense>
                        )}

                        {/* End-of-article Related Articles */}
                        {deferredWidgetsReady && related.length > 0 && (
                            <Suspense fallback={null}>
                                <RelatedArticles articles={related} />
                            </Suspense>
                        )}
                    </article>

                    {/* Sidebar */}
                    <Suspense fallback={<aside className="sidebar post-sidebar post-sidebar-placeholder" aria-label="Loading sidebar" />}>
                        {deferredWidgetsReady ? (
                            <PostSidebar
                                related={related}
                                categories={mockCategories}
                                contentLength={displayContent ? displayContent.length : 0}
                            />
                        ) : (
                            <aside className="sidebar post-sidebar post-sidebar-placeholder" aria-label="Loading sidebar" />
                        )}
                    </Suspense>
                </div>
            </div>
        </>
    )
}

/**
 * 在第 2 个 </h2> 标签之后插入文中相关文章推荐横幅 (HTML string)
 */
export function injectMidArticleRelated(html, related, label = '延伸阅读', lang = 'en') {
    if (!html || !related || related.length < 2) return html

    const midArticle = related.slice(0, 2)
    const safeLabel = escapeHtml(label)
    const bannerHtml = `
        <div class="mid-article-related">
            <p class="mid-related-label"><span class="ps-icon">✨</span> ${safeLabel}</p>
            <div class="mid-related-grid">
                ${midArticle.map(a => {
                    const articleHref = getArticleHref(a, lang)
                    if (!articleHref) return ''
                    const imageSrc = getOriginalImageSrc(getOptimizedImageSrc(a.coverImage || getPlaceholderImage(a.slug)))
                    const fallbackSrc = getPlaceholderImage(a.slug)
                    return `
                    <a href="${escapeHtml(articleHref)}" class="mid-related-card">
                        <div class="mid-related-img">
                            <img src="${escapeHtml(imageSrc)}" alt="" loading="lazy" onerror="this.onerror=null;this.src='${escapeHtml(fallbackSrc)}'"/>
                        </div>
                        <div class="mid-related-info">
                            <span class="mid-related-title">${escapeHtml(getTranslatedField(a, lang, 'title'))}</span>
                            <span class="mid-related-read">READ NOW ➔</span>
                        </div>
                    </a>
                `}).join('')}
            </div>
        </div>
    `

    // 找到第 2 个 </h2> 的位置并在其后注入
    let count = 0
    let injected = html.replace(/<\/h2>/gi, (match) => {
        count++
        if (count === 2) return `${match}${bannerHtml}`
        return match
    })
    
    // 如果没有 </h2>，或者只有一个 </h2>
    if (count === 1) {
        return html.replace(/<\/h2>/i, `</h2>${bannerHtml}`)
    } else if (count === 0) {
        // 如果完全没有 </h2>，则在第 3 个 </p> 后注入
        let pCount = 0
        injected = html.replace(/<\/p>/gi, (match) => {
            pCount++
            if (pCount === 3) return `${match}${bannerHtml}`
            return match
        })
        return injected
    }
    
    return injected
}

export default Post
