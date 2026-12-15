import { Link } from 'react-router-dom'
import { useBookmark } from '../context/BookmarkContext'
import { useLang } from '../context/LanguageContext'
import { getTranslatedField } from '../utils/langUtils'
import SEOHead from '../components/SEOHead'
import './StaticPage.css'
import './Bookmarks.css'

function Bookmarks() {
    const { bookmarks, removeBookmark } = useBookmark()
    const { lang } = useLang()

    return (
        <>
            <SEOHead title="我的收藏 | AnimePulse" description="你收藏的所有文章" />

            <div className="static-header">
                <div className="container">
                    <h1>🔖 我的收藏</h1>
                    <p className="static-subtitle">
                        {bookmarks.length > 0
                            ? `共收藏了 ${bookmarks.length} 篇文章`
                            : '还没有收藏任何文章'}
                    </p>
                </div>
            </div>

            <div className="container" style={{ paddingTop: '2rem', paddingBottom: '4rem' }}>
                {bookmarks.length === 0 ? (
                    <div className="bookmarks-empty">
                        <div className="empty-icon">📭</div>
                        <h3>收藏夹是空的</h3>
                        <p>在文章页点击"收藏"按钮，就能在这里找到它</p>
                        <Link to="/" className="btn btn-primary" style={{ marginTop: '1.5rem', display: 'inline-block' }}>
                            去发现文章
                        </Link>
                    </div>
                ) : (
                    <div className="bookmarks-grid">
                        {bookmarks.map(article => (
                            <div key={article.slug} className="bookmark-card card">
                                {article.coverImage && (
                                    <Link to={`/${lang}/post/${article.slug}`} reloadDocument>
                                        <img
                                            src={article.coverImage}
                                            alt={article.title}
                                            className="bookmark-cover"
                                            loading="lazy"
                                            onError={e => { e.target.closest('.bookmark-cover-wrap') && (e.target.closest('.bookmark-cover-wrap').style.display = 'none') }}
                                        />
                                    </Link>
                                )}
                                <div className="bookmark-body">
                                    {article.category && (
                                        <span className="tag" style={{ fontSize: '0.75rem' }}>{article.category}</span>
                                    )}
                                    <Link to={`/${lang}/post/${article.slug}`} reloadDocument className="bookmark-title">
                                        {getTranslatedField(article, lang, 'title')}
                                    </Link>
                                    {getTranslatedField(article, lang, 'excerpt') && (
                                        <p className="bookmark-excerpt">{getTranslatedField(article, lang, 'excerpt').slice(0, 80)}...</p>
                                    )}
                                    <div className="bookmark-footer">
                                        <span className="bookmark-date">
                                            收藏于 {new Date(article.savedAt).toLocaleDateString('zh-CN')}
                                        </span>
                                        <button
                                            className="bookmark-remove"
                                            onClick={() => removeBookmark(article.slug)}
                                            title="移除收藏"
                                        >
                                            🗑️ 移除
                                        </button>
                                    </div>
                                </div>
                            </div>
                        ))}
                    </div>
                )}
            </div>
        </>
    )
}

export default Bookmarks
