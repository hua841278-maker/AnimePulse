import { useState } from 'react'
import { Link } from 'react-router-dom'
import { useLang } from '../context/LanguageContext'
import SEOHead from '../components/SEOHead'
import './History.css'

function History() {
    const { lang, t } = useLang()
    const [history, setHistory] = useState(() => {
        try {
            const saved = localStorage.getItem('reading_history')
            return saved ? JSON.parse(saved) : []
        } catch {
            return []
        }
    })

    const clearHistory = () => {
        localStorage.removeItem('reading_history')
        setHistory([])
    }

    return (
        <>
            <SEOHead title="阅读历史 - AnimePulse" description="你最近浏览过的动漫文章" />

            <div className="container history-page">
                <header className="history-header">
                    <h1 className="history-title">📖 {t.userMenu.history}</h1>
                    {history.length > 0 && (
                        <button className="clear-btn" onClick={clearHistory}>
                            🗑 清空历史
                        </button>
                    )}
                </header>

                {history.length === 0 ? (
                    <div className="history-empty">
                        <p className="empty-icon">📭</p>
                        <h3>暂无阅读记录</h3>
                        <p>浏览文章后会自动记录到这里</p>
                        <Link to="/" className="btn btn-primary">返回首页</Link>
                    </div>
                ) : (
                    <div className="history-list">
                        {history.map((item, i) => (
                            <Link
                                key={`${item.slug}-${i}`}
                                to={`/${lang}/post/${item.slug}`}
                                reloadDocument
                                className="history-item card"
                            >
                                {item.coverImage && (
                                    <div className="history-item-img">
                                        <img src={item.coverImage} alt={item.title} referrerPolicy="no-referrer" loading="lazy" />
                                    </div>
                                )}
                                <div className="history-item-body">
                                    <span className="tag">{item.category}</span>
                                    <h3 className="history-item-title">{item.title}</h3>
                                    <div className="history-item-meta">
                                        <span>📅 {item.date}</span>
                                        <span>🕐 {item.visitedAt ? new Date(item.visitedAt).toLocaleDateString() : ''}</span>
                                    </div>
                                </div>
                            </Link>
                        ))}
                    </div>
                )}
            </div>
        </>
    )
}

export default History
