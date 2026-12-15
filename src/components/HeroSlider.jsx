import { useState, useEffect, useRef, useCallback } from 'react'
import { Link } from 'react-router-dom'
import { getOptimizedImageSrc, getOriginalImageSrc, getPlaceholderImage } from '../utils/imageHelper'
import { useLang } from '../context/LanguageContext'
import { getTranslatedField } from '../utils/langUtils'
import { getArticleHref } from '../utils/articleLanguages'
import ParticleField from './ParticleField'
import './HeroSlider.css'

const INTERVAL = 6000 // ms between auto-slides

function HeroSlider({ articles = [] }) {
    const { lang, t } = useLang()
    const [currentIndex, setCurrent] = useState(0)
    const [prev, setPrev]       = useState(null)
    const [dir, setDir]         = useState(1)   // 1 = forward, -1 = backward
    const [paused, setPaused]   = useState(false)
    const [progress, setProgress] = useState(0)
    const timerRef  = useRef(null)
    const progRef   = useRef(null)
    const progStart = useRef(null)

    const slides = articles
        .map(article => ({ article, postUrl: getArticleHref(article, lang) }))
        .filter(({ postUrl }) => postUrl)
    const total = slides.length
    const current = total ? currentIndex % total : 0

    // ── Slide transition ──────────────────────────────────────────
    const goTo = useCallback((nextIdx, direction = 1) => {
        if (nextIdx === current) return
        setDir(direction)
        setPrev(current)
        setCurrent(nextIdx)
        setProgress(0)
        progStart.current = performance.now()
    }, [current])

    const goNext = useCallback(() => {
        if (total) goTo((current + 1) % total, 1)
    }, [current, total, goTo])

    const goPrev = useCallback(() => {
        if (total) goTo((current - 1 + total) % total, -1)
    }, [current, total, goTo])

    // ── Auto-play ─────────────────────────────────────────────────
    const startTimer = useCallback(() => {
        clearInterval(timerRef.current)
        timerRef.current = setInterval(() => {
            goNext()
        }, INTERVAL)
    }, [goNext])

    useEffect(() => {
        if (!paused) startTimer()
        return () => clearInterval(timerRef.current)
    }, [paused, startTimer])

    // Clear prev slide class after transition ends
    useEffect(() => {
        if (prev === null) return
        const t = setTimeout(() => setPrev(null), 700)
        return () => clearTimeout(t)
    }, [prev])

    // ── Progress bar animation (rAF) ──────────────────────────────
    useEffect(() => {
        if (paused) {
            cancelAnimationFrame(progRef.current)
            return
        }
        progStart.current = performance.now()

        const tick = (now) => {
            const elapsed = now - progStart.current
            setProgress(Math.min((elapsed / INTERVAL) * 100, 100))
            progRef.current = requestAnimationFrame(tick)
        }
        progRef.current = requestAnimationFrame(tick)
        return () => cancelAnimationFrame(progRef.current)
    }, [current, paused])

    // ── Keyboard navigation ───────────────────────────────────────
    useEffect(() => {
        const onKey = (e) => {
            if (e.key === 'ArrowRight') goNext()
            if (e.key === 'ArrowLeft')  goPrev()
        }
        window.addEventListener('keydown', onKey)
        return () => window.removeEventListener('keydown', onKey)
    }, [goNext, goPrev])

    if (!total) return null

    return (
        <section
            className="hero-slider"
            onMouseEnter={() => setPaused(true)}
            onMouseLeave={() => setPaused(false)}
            aria-label="Featured articles slideshow"
        >
            {/* ── Slides ── */}
            {slides.map(({ article, postUrl }, idx) => {
                const isActive = idx === current
                const isPrev   = idx === prev
                const shouldMountImage = isActive || isPrev
                const slideDir = dir === 1 ? 'forward' : 'backward'

                const title = getTranslatedField(article, lang, 'title')

                return (
                    <div
                        key={article.slug}
                        className={[
                            'slider-slide',
                            isActive ? `slide-enter-${slideDir}` : '',
                            isPrev   ? `slide-exit-${slideDir}`  : '',
                            !isActive && !isPrev ? 'slide-hidden' : '',
                        ].join(' ')}
                        aria-hidden={!isActive}
                    >
                        {/* Background image */}
                        <div className="slider-img">
                            <Link
                                to={postUrl}
                                className="slider-image-link"
                                aria-label={`打开文章大图：${title}`}
                                tabIndex={isActive ? 0 : -1}
                            >
                                {shouldMountImage && (
                                    <img
                                        src={getOptimizedImageSrc(article.coverImage || getPlaceholderImage(article.slug))}
                                        alt={title}
                                        loading={isActive && prev === null ? "eager" : "lazy"}
                                        fetchPriority={isActive && prev === null ? "high" : "auto"}
                                        decoding="async"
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
                                )}
                            </Link>
                        </div>

                        {/* Layered overlays */}
                        <div className="slider-overlay-bottom" />
                        <div className="slider-overlay-side"   />

                        {/* Particles on active slide only */}
                        {isActive && <ParticleField />}

                        {/* Floating orbs */}
                        <div className="orb orb-primary slider-orb-1" />
                        <div className="orb orb-secondary slider-orb-2" />

                        {/* Content */}
                        <div className="slider-content">
                            <div className="slider-meta-top">
                                <span className="slider-tag neon-pulse">{t.categoryPage?.relatedLabels?.[article.category] || article.category}</span>
                                <span className="slider-counter">
                                    {String(idx + 1).padStart(2, '0')} / {String(total).padStart(2, '0')}
                                </span>
                            </div>

                            <h2 className="slider-title">
                                <Link to={postUrl}>{title}</Link>
                            </h2>

                            <p className="slider-excerpt">
                                {getTranslatedField(article, lang, 'excerpt')}
                            </p>

                            <div className="slider-footer">
                                <div className="slider-date-row">
                                    <span className="slider-date">{article.date}</span>
                                    <span className="slider-dot">·</span>
                                    <span className="slider-read">{article.readTime} {t.home.minRead}</span>
                                </div>
                                <Link to={postUrl} className="slider-cta">
                                    {t.home.readMore}
                                    <svg width="16" height="16" viewBox="0 0 24 24" fill="none"
                                         stroke="currentColor" strokeWidth="2.5"
                                         strokeLinecap="round" strokeLinejoin="round">
                                        <path d="M5 12h14M12 5l7 7-7 7"/>
                                    </svg>
                                </Link>
                            </div>
                        </div>
                    </div>
                )
            })}

            {/* ── Prev / Next Arrows ── */}
            <button className="slider-arrow slider-arrow-prev" onClick={goPrev} aria-label="Previous">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
                     stroke="currentColor" strokeWidth="2.5"
                     strokeLinecap="round" strokeLinejoin="round">
                    <path d="M19 12H5M12 19l-7-7 7-7"/>
                </svg>
            </button>
            <button className="slider-arrow slider-arrow-next" onClick={goNext} aria-label="Next">
                <svg width="20" height="20" viewBox="0 0 24 24" fill="none"
                     stroke="currentColor" strokeWidth="2.5"
                     strokeLinecap="round" strokeLinejoin="round">
                    <path d="M5 12h14M12 5l7 7-7 7"/>
                </svg>
            </button>

            {/* ── Bottom bar: progress + dots ── */}
            <div className="slider-controls">
                {/* Progress bar for current slide */}
                <div className="slider-progress-wrap">
                    <div
                        className="slider-progress-bar"
                        style={{ width: paused ? `${progress}%` : `${progress}%` }}
                    />
                </div>

                {/* Navigation dots */}
                <div className="slider-dots" role="tablist">
                    {slides.map(({ article }, idx) => (
                        <button
                            key={article.slug}
                            role="tab"
                            aria-selected={idx === current}
                            aria-label={`Slide ${idx + 1}`}
                            className={`slider-dot-btn ${idx === current ? 'active' : ''}`}
                            onClick={() => goTo(idx, idx > current ? 1 : -1)}
                        />
                    ))}
                </div>

                {/* Pause indicator */}
                <div className={`slider-pause-icon ${paused ? 'visible' : ''}`}>
                    ⏸
                </div>
            </div>
        </section>
    )
}

export default HeroSlider
