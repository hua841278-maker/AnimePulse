import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useLang } from '../context/LanguageContext'
import { useScrollReveal } from '../hooks/useScrollReveal'
import { getTranslatedField } from '../utils/langUtils'
import { getArticleHref } from '../utils/articleLanguages'
import { getOptimizedImageSrc, getOriginalImageSrc, getPlaceholderImage } from '../utils/imageHelper'
import { API_BASE } from '../config'
import './Sidebar.css'
import './PostSidebar.css'

function PostSidebar({ related = [], categories = [], contentLength = 0 }) {
    const { t, lang } = useLang()
    const [email, setEmail] = useState('')
    const [isSubscribed, setIsSubscribed] = useState(false)
    const [submitting, setSubmitting] = useState(false)

    // 动态算法：根据文章字数决定侧边栏展示多少篇推荐
    const dynamicCount = Math.max(4, Math.min(8, Math.ceil(contentLength / 350)))
    const sidebarRelated = related.slice(0, dynamicCount)

    const relatedRef = useScrollReveal({ selector: '.ps-card', staggerDelay: 80, dependencies: [sidebarRelated] })
    const catRef     = useScrollReveal({ selector: '.category-tag', staggerDelay: 60 })
    const mailRef    = useScrollReveal({ threshold: 0.2 })

    const handleSubscribe = async (e) => {
        e.preventDefault()
        if (!email) return
        setSubmitting(true)
        try {
            const res = await fetch(`${API_BASE}/api/subscribe`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ email })
            })
            const data = await res.json().catch(() => null)
            if (res.ok && data?.success) {
                setIsSubscribed(true)
                setEmail('')
            }
        } catch {}
        finally { setSubmitting(false) }
    }

    return (
        <aside className="sidebar post-sidebar">

            {/* ── You May Also Like ── */}
            <div className="sidebar-section ps-related-section reveal-hidden reveal-from-right" ref={relatedRef}>
                <h3 className="sidebar-title ps-related-title">
                    <span className="title-icon">🎯</span>
                    {lang === 'zh' ? '猜你想看' : lang === 'ja' ? 'おすすめ記事' : lang === 'ko' ? '추천 기사' : 'You May Also Like'}
                </h3>

                {sidebarRelated.length > 0 ? (
                    <div className="ps-cards">
                        {sidebarRelated.map((article) => {
                            const title = getTranslatedField(article, lang, 'title')
                            const articleHref = getArticleHref(article, lang)
                            if (!articleHref) return null
                            const cleanCat = article.category ? article.category.trim() : ''
                            const cat   = t.categoryPage?.relatedLabels?.[cleanCat] || cleanCat
                            return (
                                <Link
                                    key={article.slug}
                                    to={articleHref}
                                    reloadDocument
                                    className="ps-card stagger-child"
                                >
                                    <div className="ps-card-thumb">
                                        <img
                                            src={getOptimizedImageSrc(article.coverImage || getPlaceholderImage(article.slug))}
                                            alt={title}
                                            loading="lazy"
                                            referrerPolicy="no-referrer"
                                            onError={(e) => {
                                                const currentSrc = e.currentTarget.getAttribute('src')
                                                const originalSrc = getOriginalImageSrc(currentSrc)
                                                if (currentSrc !== originalSrc) {
                                                    e.currentTarget.src = originalSrc
                                                } else {
                                                    e.currentTarget.onerror = null
                                                    e.currentTarget.src = getPlaceholderImage(article.slug)
                                                }
                                            }}
                                        />
                                        <span className="ps-card-cat">{cat}</span>
                                    </div>
                                    <div className="ps-card-body">
                                        <h4 className="ps-card-title">{title}</h4>
                                        {article.date && (
                                            <span className="ps-card-date">{article.date?.slice(0, 10)}</span>
                                        )}
                                    </div>
                                </Link>
                            )
                        })}
                    </div>
                ) : (
                    <div className="ps-empty" style={{ padding: '20px 0', textAlign: 'center', color: 'var(--text-muted)' }}>
                        {lang === 'zh' ? '暂无相关推荐' : lang === 'ja' ? '関連おすすめはありません' : lang === 'ko' ? '추천 항목 없음' : 'No recommendations yet.'}
                    </div>
                )}
            </div>

            {/* ── Categories ── */}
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

            {/* ── Newsletter ── */}
            <div className="sidebar-section sidebar-newsletter reveal-hidden reveal-from-right" ref={mailRef}>
                <h3 className="sidebar-title">
                    <span className="title-icon">✉️</span>
                    {t.sidebar.newsletter}
                </h3>
                <p className="newsletter-text">{t.sidebar.newsletterText}</p>
                {isSubscribed ? (
                    <div className="newsletter-success">
                        <span className="success-icon">✅</span>
                        <p>{lang === 'zh' ? '订阅成功！' : 'Subscribed!'}</p>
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
                    </form>
                )}
            </div>
        </aside>
    )
}

export default PostSidebar
