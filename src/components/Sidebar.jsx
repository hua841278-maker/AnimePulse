import { Link } from 'react-router-dom'
import { useState, useEffect } from 'react'
import { API_BASE } from '../config'
import { useLang } from '../context/LanguageContext'
import { useScrollReveal } from '../hooks/useScrollReveal'
import { getTranslatedField } from '../utils/langUtils'
import { getArticleHref } from '../utils/articleLanguages'
import { getOptimizedImageSrc, getOriginalImageSrc } from '../utils/imageHelper'
import SidebarVideo from './SidebarVideo'
import './Sidebar.css'

// Module-level cache — survives React re-renders and route changes
let _trendingCache = null
let _trendingCacheTime = 0
const TRENDING_TTL = 2 * 60 * 1000 // 2 minutes
// Version key — bump this whenever the data shape changes (e.g. added translations field)
const CACHE_KEY = 'sidebar_trending_cache_v4'
const CACHE_TIME_KEY = 'sidebar_trending_time_v4'

try {
    const stored = localStorage.getItem(CACHE_KEY)
    const storedTime = localStorage.getItem(CACHE_TIME_KEY)
    // Always use stored cache if available for instant display (stale-while-revalidate)
    if (stored && storedTime) {
        _trendingCache = JSON.parse(stored)
        _trendingCacheTime = parseInt(storedTime)
    }
} catch (e) {}

function Sidebar({ categories = [] }) {
    const { t, lang } = useLang()
    
    // Initialize with cache if available, don't fallback to empty array if cache is stale
    const [trendingArticles, setTrendingArticles] = useState(_trendingCache || [])

    const [email, setEmail] = useState('')
    const [isSubscribed, setIsSubscribed] = useState(false)
    const [submitting, setSubmitting] = useState(false)
    const [errorMsg, setErrorMsg] = useState('')

    const handleSubscribe = async (e) => {
        e.preventDefault()
        if (!email) return
        setSubmitting(true)
        setErrorMsg('')
        try {
            const response = await fetch(`${API_BASE}/api/subscribe`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email })
            })
            const data = await response.json().catch(() => null);
            if (response.ok && data?.success) {
                setIsSubscribed(true)
                setEmail('')
            } else {
                setErrorMsg(data?.detail || data?.message || "Subscription failed. Please try again.")
                console.error("Subscription failed:", data)
            }
        } catch (err) {
            setErrorMsg("Network error occurred. Server might be down.")
            console.error("Subscription error:", err)
        } finally {
            setSubmitting(false)
        }
    }

    const getSuccessMessage = (lang) => {
        switch(lang) {
            case 'zh': return '订阅成功！感谢您的关注。'
            case 'ja': return '購読完了しました！'
            case 'ko': return '구독 성공!'
            default: return 'Subscribed successfully!'
        }
    }

    const trendingRef = useScrollReveal({ selector: '.trending-item', staggerDelay: 90, dependencies: [trendingArticles] })
    const catRef      = useScrollReveal({ selector: '.category-tag', staggerDelay: 60 })
    const mailRef     = useScrollReveal({ threshold: 0.2 })

    useEffect(() => {
        const now = Date.now()
        // Skip fetch if cache is still fresh
        if (_trendingCache && now - _trendingCacheTime < TRENDING_TTL) return

        fetch(`${API_BASE}/api/trending`)
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    _trendingCache = data.trending
                    _trendingCacheTime = Date.now()
                    setTrendingArticles(data.trending)
                    try {
                        localStorage.setItem(CACHE_KEY, JSON.stringify(data.trending))
                        localStorage.setItem(CACHE_TIME_KEY, _trendingCacheTime.toString())
                    } catch (e) {}
                }
            })
            .catch(err => console.error("Failed to fetch trending:", err))
    }, [])

    return (
        <aside className="sidebar">
            {/* Floating Video Trailer */}
            <SidebarVideo />

            {/* Trending Section */}
            <div className="sidebar-section reveal-hidden reveal-from-right" ref={trendingRef}>
                <h3 className="sidebar-title">
                    <span className="title-icon">🔥</span>
                    {t.sidebar.trending}
                </h3>
                <ul className="trending-list">
                    {trendingArticles.length > 0 ? trendingArticles.map((article, index) => (
                        <li key={article.slug} className="trending-item stagger-child">
                            <span className="trending-rank">{index + 1}</span>
                            <div className="trending-thumb">
                                <img
                                    src={getOptimizedImageSrc(article.cover_image || '/placeholder-anime.jpg')}
                                    alt={getTranslatedField(article, lang, 'title')}
                                    loading="lazy"
                                    onError={(e) => {
                                        const currentSrc = e.currentTarget.getAttribute('src')
                                        const originalSrc = getOriginalImageSrc(currentSrc)
                                        if (currentSrc !== originalSrc) {
                                            e.currentTarget.src = originalSrc
                                        } else {
                                            e.currentTarget.onerror = null
                                            e.currentTarget.src = '/placeholder-anime.jpg'
                                        }
                                    }}
                                />
                            </div>
                            <div className="trending-body">
                                {getArticleHref(article, lang) && (
                                    <Link to={getArticleHref(article, lang)} reloadDocument className="trending-link">
                                        {getTranslatedField(article, lang, 'title')}
                                    </Link>
                                )}
                                <span className="heat-score">
                                    🔥 {t.sidebar.heatScore}: {article.heat_score}
                                </span>
                            </div>
                        </li>
                    )) : (
                        <li className="trending-empty">{t.sidebar.loadingTrending}</li>
                    )}
                </ul>
            </div>

            {/* Categories Section */}
            {categories.length > 0 && (
                <div className="sidebar-section reveal-hidden reveal-from-right" ref={catRef}>
                    <h3 className="sidebar-title">
                        <span className="title-icon">📂</span>
                        {t.sidebar.categories}
                    </h3>
                    <div className="category-list">
                        {categories.map(cat => (
                            <Link key={cat.slug} to={`/${lang}/${cat.slug}`} className="category-tag stagger-child">
                                {cat.name}
                                <span className="category-count">{cat.count}</span>
                            </Link>
                        ))}
                    </div>
                </div>
            )}

            {/* Newsletter */}
            <div className="sidebar-section sidebar-newsletter reveal-hidden reveal-from-right" ref={mailRef}>
                <h3 className="sidebar-title">
                    <span className="title-icon">✉️</span>
                    {t.sidebar.newsletter}
                </h3>
                <p className="newsletter-text">{t.sidebar.newsletterText}</p>
                {isSubscribed ? (
                    <div className="newsletter-success">
                        <span className="success-icon">✅</span>
                        <p>{getSuccessMessage(lang)}</p>
                    </div>
                ) : (
                    <form className="newsletter-form" onSubmit={handleSubscribe}>
                        <input
                            type="email"
                            value={email}
                            onChange={(e) => setEmail(e.target.value)}
                            placeholder={t.sidebar.emailPlaceholder}
                            className="newsletter-input"
                            required
                        />
                        <button type="submit" className="btn btn-primary newsletter-btn" disabled={submitting}>
                            {submitting ? '...' : t.sidebar.subscribe}
                        </button>
                        {errorMsg && <div style={{ color: '#ff4d4f', marginTop: '10px', fontSize: '0.85rem' }}>{errorMsg}</div>}
                    </form>
                )}
            </div>
        </aside>
    )
}

export default Sidebar
