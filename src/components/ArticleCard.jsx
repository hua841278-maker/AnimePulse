import { Link } from 'react-router-dom'
import { useLang } from '../context/LanguageContext'
import { getTranslatedField } from '../utils/langUtils'
import { getArticleHref } from '../utils/articleLanguages'
import { prefetchArticleDetail } from '../utils/articleDetailCache'
import { getOptimizedImageSrc, getOriginalImageSrc, getPlaceholderImage } from '../utils/imageHelper'
import './ArticleCard.css'

function ArticleCard({ article }) {
    const { slug, category, coverImage, date, readTime } = article
    const { t, lang } = useLang()

    const title = getTranslatedField(article, lang, 'title')
    const excerpt = getTranslatedField(article, lang, 'excerpt')
    const placeholderImage = getPlaceholderImage(slug)
    const imageSrc = coverImage || placeholderImage
    const optimizedImageSrc = getOptimizedImageSrc(imageSrc)
    const postUrl = getArticleHref(article, lang)
    const prefetchDetail = () => prefetchArticleDetail(slug)

    if (!postUrl) return null

    return (
        <article className="article-card card" onMouseEnter={prefetchDetail} onFocus={prefetchDetail} onTouchStart={prefetchDetail}>
            <Link to={postUrl} className="article-card-image">
                <img
                    src={optimizedImageSrc}
                    alt={title}
                    loading="lazy"
                    decoding="async"
                    referrerPolicy="no-referrer"
                    onError={(e) => {
                        const currentSrc = e.currentTarget.getAttribute('src')
                        const originalSrc = getOriginalImageSrc(currentSrc)
                        if (currentSrc !== originalSrc) {
                            e.currentTarget.src = originalSrc
                        } else if (currentSrc !== placeholderImage) {
                            e.currentTarget.src = placeholderImage
                        }
                    }}
                />
                <span className="tag">{t.categoryPage?.relatedLabels?.[category] || category}</span>
            </Link>

            <div className="article-card-content">
                <Link to={postUrl}>
                    <h3 className="article-card-title">{title}</h3>
                </Link>
                <p className="article-card-excerpt">{excerpt}</p>

                <div className="article-card-meta">
                    <span className="meta-date">{date}</span>
                    <span className="meta-separator">·</span>
                    <span className="meta-read-time">{readTime} {t.card.minRead}</span>
                </div>
                <Link to={postUrl} className="article-card-read-more">
                    {t.card.readMore}
                </Link>
            </div>
        </article>
    )
}

export default ArticleCard
