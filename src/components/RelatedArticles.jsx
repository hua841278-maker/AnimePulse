import { Link } from 'react-router-dom'
import { getOptimizedImageSrc, getOriginalImageSrc, getPlaceholderImage } from '../utils/imageHelper'
import { useLang } from '../context/LanguageContext'
import { getTranslatedField } from '../utils/langUtils'
import { getArticleHref } from '../utils/articleLanguages'
import './RelatedArticles.css'

function RelatedArticles({ articles = [], title }) {
    const { t, lang } = useLang()
    const heading = title || t.related.title
    if (!articles || articles.length === 0) return null

    return (
        <section className="related-articles">
            <h3 className="related-articles-title">
                <span className="related-icon">📖</span>
                {heading}
            </h3>
            <div className="related-grid">
                {articles.map(article => {
                    const articleHref = getArticleHref(article, lang)
                    if (!articleHref) return null
                    return (
                        <Link
                            key={article.slug}
                            to={articleHref}
                            reloadDocument
                            className="related-card"
                        >
                        <div className="related-card-img">
                            <img
                                src={getOptimizedImageSrc(article.coverImage || getPlaceholderImage(article.slug))}
                                alt={getTranslatedField(article, lang, 'title')}
                                referrerPolicy="no-referrer"
                                loading="lazy"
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
                            {article.category && (
                                <span className="related-card-tag">{article.category}</span>
                            )}
                        </div>
                        <div className="related-card-body">
                            <h4 className="related-card-title">{getTranslatedField(article, lang, 'title')}</h4>
                            {article.date && (
                                <span className="related-card-date">{article.date?.slice(0, 10)}</span>
                            )}
                        </div>
                        </Link>
                    )
                })}
            </div>
        </section>
    )
}

export default RelatedArticles
