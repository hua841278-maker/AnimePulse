import { useState, useEffect } from 'react'
import { Link } from 'react-router-dom'
import { readInitialHomeArticles } from '../utils/initialArticles'
import { prefetchArticleDetails } from '../utils/articleDetailCache'
import { API_BASE } from '../config'
import { useLang } from '../context/LanguageContext'
import SEOHead from '../components/SEOHead'
import ArticleCard from '../components/ArticleCard'
import Sidebar from '../components/Sidebar'
import HeroSlider from '../components/HeroSlider'
import { useScrollReveal } from '../hooks/useScrollReveal'
import LoadMoreButton from '../components/LoadMoreButton'
import './Home.css'

// Module-level cache — persists across navigations, avoiding repeat fetches.
// Prefer SSR-injected summaries so the first paint is not blocked by /api/articles.
let cachedArticles = readInitialHomeArticles()

const GRID_PAGE_SIZE = 12  // articles shown per Load More click
const FETCH_LIMIT    = 60  // articles per API request
const SITE_URL       = 'https://example.com'

const HOME_SEO = {
    en: {
        title: 'Verified Anime Release Dates & Watch Guides | AnimePulse',
        description: 'Track anime release dates, streaming platforms, verified sources, episode updates and practical watch guides with AnimePulse.',
        h1: 'Verified Anime Release Dates & Watch Guides',
        latest: 'Latest anime release updates',
    },
    zh: {
        title: '动漫播出时间与观看指南｜AnimePulse',
        description: '通过 AnimePulse 查询动漫播出时间、播放平台、集数更新和来源核验信息，获得清晰可靠的追番与观看指南。',
        h1: '可核验的动漫播出与观看指南',
        latest: '最新动漫播出更新',
    },
    ja: {
        title: '検証済みアニメ放送日と視聴ガイド｜AnimePulse',
        description: 'AnimePulseでは、アニメの放送日、配信プラットフォーム、エピソード更新、公式発表などの確認済み情報を整理し、地域別の配信状況や次回更新の目安、見逃しを防ぐ視聴順まで、初めて見る人にもわかりやすい実用的な視聴ガイドとして詳しく紹介します。',
        h1: '検証済みアニメ放送日と視聴ガイド',
        latest: '最新アニメ放送日・配信情報',
    },
    ko: {
        title: '검증된 애니 방영일 및 시청 가이드 | AnimePulse',
        description: 'AnimePulse에서는 애니메이션 방영일, 스트리밍 플랫폼, 에피소드 업데이트, 공식 발표 등 검증된 정보를 정리하고, 지역별 시청 가능 여부와 다음 회차 일정을 확인할 수 있는 실용적인 시청 가이드를 제공합니다.',
        h1: '검증된 애니 방영일 및 시청 가이드',
        latest: '최신 애니 방영일 및 스트리밍 업데이트',
    },
}

function serializeJsonLd(value) {
    return JSON.stringify(value)
        .replace(/</g, '\\u003c')
        .replace(/\u2028/g, '\\u2028')
        .replace(/\u2029/g, '\\u2029')
}

function Home() {
    const [articles, setArticles] = useState(() => cachedArticles || [])
    const [loading, setLoading] = useState(() => !cachedArticles)
    const [visibleCount, setVisibleCount] = useState(GRID_PAGE_SIZE)
    const [fetchPage, setFetchPage]       = useState(2)   // next API page to fetch
    const [hasMore, setHasMore]           = useState(true)
    const [loadingMore, setLoadingMore]   = useState(false)
    const { t, lang } = useLang()
    const homeSeo = HOME_SEO[lang] || HOME_SEO.en
    const homeLang = HOME_SEO[lang] ? lang : 'en'
    const websiteJsonLd = serializeJsonLd({
        '@context': 'https://schema.org',
        '@type': 'WebSite',
        name: 'AnimePulse',
        url: SITE_URL,
        description: homeSeo.description,
        inLanguage: homeLang,
        potentialAction: {
            '@type': 'SearchAction',
            target: `${SITE_URL}/${homeLang}/search?q={search_term_string}`,
            'query-input': 'required name=search_term_string',
        },
    })

    // Maps English DB category names → actual route paths
    const categoryRouteMap = {
        'Anime':        'news',
        'Anime News':   'anime-news',
        'Manga':        'manga',
        'Games':        'games',
        'Live-Action':  'reviews',
        'Korean':       'manga',
        'Novels':       'manga',
        'Music':        'guide',
        'Merch':        'guide',
        'Events':       'news',
        'People':       'guide',
        'Animation':    'news',
        'Release Dates':'anime-news',
        'Industry':     'guide',
        'Just for Fun': 'news',
        // Chinese categories (legacy)
        '新闻资讯':  'news',
        '新番速报':  'anime-news',
        '漫画资讯':  'manga',
        '影视情报':  'reviews',
        '排行榜':    'rankings',
        '行业动态':  'guide',
        '游戏资讯':  'games',
    }

    // Scroll-reveal refs
    const latestRef = useScrollReveal({ selector: '.stagger-child', staggerDelay: 70, dependencies: [articles] })
    const catRef1   = useScrollReveal({ selector: '.stagger-child', staggerDelay: 70, dependencies: [articles] })
    const catRef2   = useScrollReveal({ selector: '.stagger-child', staggerDelay: 70, dependencies: [articles] })
    const catRef3   = useScrollReveal({ selector: '.stagger-child', staggerDelay: 70, dependencies: [articles] })
    const catRefs   = [catRef1, catRef2, catRef3]

    useEffect(() => {
        // Fetch fresh data in the background if we have cache, or fetch directly if we don't
        fetch(`${API_BASE}/api/articles?limit=${FETCH_LIMIT}&page=1`)
            .then(res => res.json())
            .then(data => {
                if (data.success && data.articles.length > 0) {
                    cachedArticles = data.articles
                    setArticles(data.articles)
                    setVisibleCount(GRID_PAGE_SIZE)
                    setFetchPage(2)
                    setHasMore(true)
                    try {
                        sessionStorage.setItem('home_articles_cache', JSON.stringify(data.articles))
                    } catch (e) {
                        // ignore quota errors
                    }
                }
            })
            .catch(err => console.error('Failed to load articles:', err))
            .finally(() => setLoading(false))
    }, [])

    useEffect(() => {
        if (articles.length === 0) return
        prefetchArticleDetails(articles, { limit: 6 })
    }, [articles])

    const handleLoadMore = async () => {
        const GRID_START = 5  // slider takes articles 0-4
        const nextEnd = GRID_START + visibleCount + GRID_PAGE_SIZE

        if (nextEnd <= articles.length) {
            // Still articles in memory — no API call needed
            setVisibleCount(v => v + GRID_PAGE_SIZE)
        } else {
            // Need to fetch more from API
            setLoadingMore(true)
            try {
                const res  = await fetch(`${API_BASE}/api/articles?limit=${FETCH_LIMIT}&page=${fetchPage}`)
                const data = await res.json()
                const more = data.articles || []
                if (more.length === 0) {
                    setHasMore(false)
                } else {
                    const merged = [...articles, ...more]
                    cachedArticles = merged
                    setArticles(merged)
                    setFetchPage(p => p + 1)
                    setVisibleCount(v => v + GRID_PAGE_SIZE)
                    if (more.length < FETCH_LIMIT) setHasMore(false)
                }
            } catch (e) {
                console.error('Load more failed:', e)
            } finally {
                setLoadingMore(false)
            }
        }
    }

    const homeIntro = (
        <header className="home-intro">
            <h1>{homeSeo.h1}</h1>
            <p>{homeSeo.description}</p>
        </header>
    )

    if (loading) {
        return (
            <>
                <SEOHead
                    title={homeSeo.title}
                    description={homeSeo.description}
                    type="website"
                    lang={lang}
                    jsonLd={websiteJsonLd}
                />
                <div className="container home-skeleton">
                    {homeIntro}
                    <div className="skeleton hero-skeleton" />
                    <div className="skeleton-grid">
                        {Array.from({ length: 6 }).map((_, i) => (
                            <div key={i} className="skeleton card-skeleton" />
                        ))}
                    </div>
                </div>
            </>
        )
    }

    // No empty state overlay. Just show the grid and sidebar even if articles is empty.

    // Top 5 articles go into the slider; rest into the article grid
    const sliderArticles = articles.slice(0, 5)
    const gridArticles   = articles.slice(5, 5 + visibleCount)

    // Category map (excluding slider articles)
    const sliderSlugs = new Set(sliderArticles.map(a => a.slug))
    const categoryMap = articles.reduce((acc, a) => {
        if (!sliderSlugs.has(a.slug)) {
            if (!acc[a.category]) acc[a.category] = []
            acc[a.category].push(a)
        }
        return acc
    }, {})

    const topCats = Object.keys(categoryMap)
        .sort((a, b) => categoryMap[b].length - categoryMap[a].length)
        .slice(0, 3)

    return (
        <>
            <SEOHead
                title={homeSeo.title}
                description={homeSeo.description}
                type="website"
                lang={lang}
                jsonLd={websiteJsonLd}
            />

            <div className="container">
                {homeIntro}

                {/* ── Hero Slider ── */}
                <section className="hero-section">
                    <HeroSlider articles={sliderArticles} />
                </section>

                {/* ── Main Content Grid ── */}
                <div className="home-grid grid-layout grid-2-col">
                    <section className="articles-section reveal-hidden reveal-from-left" ref={latestRef}>
                        <h2 className="section-title">{homeSeo.latest}</h2>
                        <div className="articles-grid">
                            {gridArticles.map(article => (
                                <div key={article.slug} className="stagger-child">
                                    <ArticleCard article={article} />
                                </div>
                            ))}
                        </div>
                        <LoadMoreButton
                            onClick={handleLoadMore}
                            loading={loadingMore}
                            hasMore={hasMore}
                            t={t.home}
                        />
                    </section>

                    <Sidebar categories={[]} />
                </div>

                {/* ── Category Sections ── */}
                {topCats.map((cat, idx) => {
                    const catArticles = categoryMap[cat].slice(0, 4)
                    if (catArticles.length < 2) return null
                    const sectionRef = catRefs[idx]
                    return (
                        <section
                            key={cat}
                            className="category-highlights reveal-hidden reveal-scale"
                            ref={sectionRef}
                            style={{ marginTop: '4rem', paddingBottom: '2rem' }}
                        >
                            <div className="cat-section-header">
                                <h2 className="section-title">
                                    <span className="cat-hash">#</span>{t.categoryPage?.relatedLabels?.[cat] || cat}
                                </h2>
                                <Link
                                    to={`/${lang}/${categoryRouteMap[cat] || 'news'}`}
                                    className="view-all-link"
                                >
                                    View All →
                                </Link>
                            </div>
                            <div className="articles-grid" style={{ gridTemplateColumns: 'repeat(auto-fill, minmax(250px, 1fr))' }}>
                                {catArticles.map(article => (
                                    <div key={article.slug} className="stagger-child">
                                        <ArticleCard article={article} />
                                    </div>
                                ))}
                            </div>
                        </section>
                    )
                })}
            </div>
        </>
    )
}

export default Home
