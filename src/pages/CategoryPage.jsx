import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import SEOHead from '../components/SEOHead'
import ArticleCard from '../components/ArticleCard'
import Sidebar from '../components/Sidebar'
import LoadMoreButton from '../components/LoadMoreButton'
import { useLang } from '../context/LanguageContext'
import { API_BASE } from '../config'
import { buildCategorySeoMeta } from '../utils/seoMeta'
import './CategoryPage.css'



const mockTrending = [
    { slug: 'demon-slayer-season-4-review', title: '《鬼灭之刃》第四季深度评测' },
    { slug: 'one-piece-final-arc', title: '《海贼王》最终章进度更新' },
    { slug: 'jujutsu-kaisen-analysis', title: '《咒术回战》角色能力深度解析' }
]

const mockCategories = [
    { slug: 'news', name: '新闻资讯', count: 45 },
    { slug: 'anime-news', name: '新番速报', count: 38 },
    { slug: 'classic-anime', name: '经典老番', count: 12 },
    { slug: 'manga', name: '漫画资讯', count: 22 },
    { slug: 'reviews', name: '影视情报', count: 32 },
    { slug: 'games', name: '游戏资讯', count: 15 },
    { slug: 'rankings', name: '排行榜', count: 18 },
]

// Maps each Chinese category name to all equivalent English category names stored in the DB
const categoryAliasMap = {
    '新闻资讯': ['新闻资讯', 'Anime News', 'Release Dates', 'Events', 'People', 'Animation', 'Just for Fun'],
    '新番速报': ['新番速报', 'Anime News', 'Release Dates'],
    '经典老番': ['经典老番', 'Classic Anime', 'Old Anime'],
    '漫画资讯': ['漫画资讯', 'Manga', 'Novels', 'Korean'],
    '影视情报': ['影视情报', 'Live-Action'],
    '排行榜':   ['排行榜', '排行'],
    '行业动态': ['行业动态', '行业动态', 'Industry', 'Music', 'Merch', 'Events', 'People'],
    '游戏资讯': ['游戏资讯', 'Games'],
    // Default: Anime
    '_anime':   ['Anime'],
}

Object.assign(categoryAliasMap, {
    '\u65b0\u95fb\u8d44\u8baf': [
        '\u65b0\u95fb',
        '\u65b0\u95fb\u8d44\u8baf',
        'Anime News',
        'Release Dates',
        'Events',
        'People',
        'Animation',
        'Just for Fun',
    ],
    '\u65b0\u756a\u901f\u62a5': ['\u65b0\u756a\u901f\u62a5', 'Anime News', 'Release Dates'],
    '\u5f71\u89c6\u60c5\u62a5': ['\u8bc4\u6d4b', '\u5f71\u89c6\u60c5\u62a5', 'Live-Action'],
    '\u6392\u884c\u699c': ['\u6392\u884c\u699c', '\u6392\u884c', 'Rankings'],
    '\u884c\u4e1a\u52a8\u6001': [
        '\u6307\u5357',
        '\u884c\u4e1a\u52a8\u6001',
        'Industry',
        'Music',
        'Merch',
        'Events',
        'People',
    ],
})

export function getCategoryAliases(category) {
    return categoryAliasMap[category] || [category]
}

export function filterCategoryArticles(articles, category) {
    const aliases = getCategoryAliases(category)
    return (Array.isArray(articles) ? articles : []).filter(article => (
        article &&
        typeof article === 'object' &&
        aliases.includes(article.category)
    ))
}

export function hasIndexableCategoryContent(articles, lang) {
    return (Array.isArray(articles) ? articles : []).some(article => (
        article &&
        typeof article === 'object' &&
        Array.isArray(article.indexableLangs) &&
        article.indexableLangs.includes(lang)
    ))
}

const categoryMeta = {
    '新闻资讯': { icon: '📰', color: '#3b82f6', gradient: 'linear-gradient(135deg, #dbeafe 0%, #eff6ff 50%, #f0f9ff 100%)' },
    '新番速报': { icon: '🎬', color: '#8b5cf6', gradient: 'linear-gradient(135deg, #ede9fe 0%, #f5f3ff 50%, #faf5ff 100%)' },
    '经典老番': { icon: '🕰️', color: '#d97706', gradient: 'linear-gradient(135deg, #fef3c7 0%, #fde68a 50%, #fcd34d 100%)' },
    '漫画资讯': { icon: '📚', color: '#ec4899', gradient: 'linear-gradient(135deg, #fce7f3 0%, #fdf2f8 50%, #fff1f2 100%)' },
    '影视情报': { icon: '🎥', color: '#f59e0b', gradient: 'linear-gradient(135deg, #fef3c7 0%, #fffbeb 50%, #fefce8 100%)' },
    '排行榜':   { icon: '🏆', color: '#ef4444', gradient: 'linear-gradient(135deg, #fee2e2 0%, #fff1f2 50%, #fef2f2 100%)' },
    '行业动态': { icon: '📊', color: '#06b6d4', gradient: 'linear-gradient(135deg, #cffafe 0%, #ecfeff 50%, #f0fdfa 100%)' },
    '游戏资讯': { icon: '🎮', color: '#10b981', gradient: 'linear-gradient(135deg, #d1fae5 0%, #ecfdf5 50%, #f0fdf4 100%)' },
}

const relatedCategories = {
    '新闻资讯': [
        { path: '/anime-news', label: '新番速报', icon: '🎬' },
        { path: '/reviews', label: '影视情报', icon: '🎥' },
        { path: '/guide', label: '行业动态', icon: '📊' },
    ],
    '新番速报': [
        { path: '/news', label: '新闻资讯', icon: '📰' },
        { path: '/classic-anime', label: '经典老番', icon: '🕰️' },
        { path: '/rankings', label: '排行榜', icon: '🏆' },
    ],
    '经典老番': [
        { path: '/anime-news', label: '新番速报', icon: '🎬' },
        { path: '/reviews', label: '影视情报', icon: '🎥' },
        { path: '/rankings', label: '排行榜', icon: '🏆' },
    ],
    '漫画资讯': [
        { path: '/news', label: '新闻资讯', icon: '📰' },
        { path: '/anime-news', label: '新番速报', icon: '🎬' },
        { path: '/games', label: '游戏资讯', icon: '🎮' },
    ],
    '影视情报': [
        { path: '/anime-news', label: '新番速报', icon: '🎬' },
        { path: '/rankings', label: '排行榜', icon: '🏆' },
        { path: '/news', label: '新闻资讯', icon: '📰' },
    ],
    '排行榜': [
        { path: '/anime', label: '热播番剧', icon: '📺' },
        { path: '/reviews', label: '影视情报', icon: '🎥' },
        { path: '/anime-news', label: '新番速报', icon: '🎬' },
    ],
    '行业动态': [
        { path: '/news', label: '新闻资讯', icon: '📰' },
        { path: '/anime-news', label: '新番速报', icon: '🎬' },
        { path: '/rankings', label: '排行榜', icon: '🏆' },
    ],
    '游戏资讯': [
        { path: '/anime', label: '热播番剧', icon: '📺' },
        { path: '/manga', label: '漫画资讯', icon: '📚' },
        { path: '/rankings', label: '排行榜', icon: '🏆' },
    ],
}

function CategoryPage({ category, title, englishTitle }) {
    const [articles, setArticles] = useState([])
    const [loading, setLoading] = useState(true)
    const [visibleCount, setVisibleCount] = useState(20)
    const [fetchPage, setFetchPage]       = useState(2)
    const [hasMore, setHasMore]           = useState(true)
    const [loadingMore, setLoadingMore]   = useState(false)
    const { t, lang } = useLang()

    useEffect(() => {
        const aliases = getCategoryAliases(category)
        const params = new URLSearchParams({
            categories: aliases.join(','),
            limit: '60',
            page: '1',
        })
        fetch(`${API_BASE}/api/articles?${params}`)
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    // Keep client-side filter as safety net for alias edge-cases
                    const filteredArticles = filterCategoryArticles(data.articles, category)
                    setArticles(filteredArticles)
                    setVisibleCount(20)
                    setFetchPage(2)
                    setHasMore(filteredArticles.length >= 20)
                }
            })
            .catch(err => console.error(`获取${category}文章失败:`, err))
            .finally(() => setLoading(false))
    }, [category])

    const handleLoadMore = async () => {
        if (visibleCount < articles.length) {
            // Show more from already-fetched articles
            const next = visibleCount + 20
            setVisibleCount(next)
            if (next >= articles.length) {
                // Reached end of in-memory articles, try fetching more
                const aliases = getCategoryAliases(category)
                setLoadingMore(true)
                try {
                    const params = new URLSearchParams({
                        categories: aliases.join(','),
                        limit: '60',
                        page: String(fetchPage),
                    })
                    const res  = await fetch(`${API_BASE}/api/articles?${params}`)
                    const data = await res.json()
                    const more = filterCategoryArticles(data.articles, category)
                    if (more.length === 0) {
                        setHasMore(false)
                    } else {
                        setArticles(prev => [...prev, ...more])
                        setFetchPage(p => p + 1)
                        if (more.length < 60) setHasMore(false)
                    }
                } catch (e) {
                    console.error('Load more failed:', e)
                } finally {
                    setLoadingMore(false)
                }
            }
        } else {
            // Fetch next page directly
            const aliases = getCategoryAliases(category)
            setLoadingMore(true)
            try {
                const params = new URLSearchParams({
                    categories: aliases.join(','),
                    limit: '60',
                    page: String(fetchPage),
                })
                const res  = await fetch(`${API_BASE}/api/articles?${params}`)
                const data = await res.json()
                const more = filterCategoryArticles(data.articles, category)
                if (more.length === 0) {
                    setHasMore(false)
                } else {
                    setArticles(prev => [...prev, ...more])
                    setFetchPage(p => p + 1)
                    setVisibleCount(v => v + 20)
                    if (more.length < 60) setHasMore(false)
                }
            } catch (e) {
                console.error('Load more failed:', e)
            } finally {
                setLoadingMore(false)
            }
        }
    }

    const getCategoryDescription = () => t.category.desc[category] || `${category}`

    const meta = categoryMeta[category] || { icon: '📁', color: '#6366f1', gradient: 'linear-gradient(135deg, #e0e7ff 0%, #f0f4ff 100%)' }
    const related = relatedCategories[category] || []
    const categoryLabel = t.categoryPage.relatedLabels?.[category] || title
    const seoMeta = buildCategorySeoMeta({
        category,
        label: categoryLabel,
        englishTitle,
        lang,
    })
    const hasIndexableContent = hasIndexableCategoryContent(articles, lang)

    if (loading) {
        return (
            <div className="container category-loading">
                <div className="loading-pulse">
                    <span className="loading-icon">{meta.icon}</span>
                    <p>{t.categoryPage.loading} {englishTitle || title}...</p>
                </div>
            </div>
        )
    }

    return (
        <>
            <SEOHead
                title={seoMeta.title}
                description={seoMeta.description}
                robots={hasIndexableContent ? '' : 'noindex, follow'}
            />

            <div className="category-header">
                <div className="category-header-bg" style={{ background: meta.gradient }}></div>
                <div className="container category-header-content">
                    <div className="category-title-wrapper">
                        <span className="category-icon" style={{ background: meta.gradient }}>{meta.icon}</span>
                        <div className="category-text">
                            <h1 className="category-title" style={{ color: meta.color }}>{t.categoryPage.relatedLabels?.[category] || title}</h1>
                            <p className="category-desc">{getCategoryDescription()}</p>
                        </div>
                    </div>
                </div>
            </div>

            <div className="container">
                <div className="category-grid grid-layout grid-2-col">
                    <section className="articles-section">
                        {articles.length === 0 ? (
                            <div className="no-content-rich">
                                <div className="empty-visual">
                                    <span className="empty-icon-large">{meta.icon}</span>
                                    <div className="empty-particles">
                                        <span className="particle" style={{ animationDelay: '0s' }}>✦</span>
                                        <span className="particle" style={{ animationDelay: '0.5s' }}>✧</span>
                                        <span className="particle" style={{ animationDelay: '1s' }}>✦</span>
                                    </div>
                                </div>
                                <h3 className="empty-title">{t.categoryPage.comingSoon}</h3>
                                <p className="empty-desc">
                                    {t.categoryPage.comingSoonDesc}<strong> {englishTitle || title} </strong>{t.categoryPage.comingSoonDesc2}
                                </p>

                                {related.length > 0 && (
                                    <div className="explore-more">
                                        <p className="explore-label">{t.categoryPage.exploreOther}</p>
                                        <div className="explore-links">
                                            {related.map(r => (
                                                <Link key={r.path} to={r.path} className="explore-card">
                                                    <span className="explore-icon">{r.icon}</span>
                                                    <span className="explore-text">{t.categoryPage.relatedLabels[r.label] || r.label}</span>
                                                    <span className="explore-arrow">→</span>
                                                </Link>
                                            ))}
                                        </div>
                                    </div>
                                )}

                                <Link to="/" className="btn btn-primary back-home-btn">
                                    {t.categoryPage.backHome}
                                </Link>
                            </div>
                        ) : (
                            <>
                                <div className="articles-grid">
                                    {articles.slice(0, visibleCount).map(article => (
                                        <ArticleCard key={article.slug} article={article} />
                                    ))}
                                </div>
                                <LoadMoreButton
                                    onClick={handleLoadMore}
                                    loading={loadingMore}
                                    hasMore={hasMore}
                                    t={t.home}
                                />
                            </>
                        )}
                    </section>

                    <Sidebar
                        trendingArticles={mockTrending}
                        categories={mockCategories}
                    />
                </div>
            </div>
        </>
    )
}

export default CategoryPage
