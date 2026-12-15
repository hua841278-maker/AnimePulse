import './LoadMoreButton.css'

export default function LoadMoreButton({ onClick, loading, hasMore, t }) {
    if (!hasMore) {
        return (
            <div className="load-more-end">
                <span className="load-more-end-line" />
                <span className="load-more-end-text">{t?.allLoaded || '已显示全部文章'}</span>
                <span className="load-more-end-line" />
            </div>
        )
    }
    return (
        <div className="load-more-wrap">
            <button
                className={`load-more-btn${loading ? ' loading' : ''}`}
                onClick={onClick}
                disabled={loading}
                aria-label="加载更多文章"
                id="load-more-articles-btn"
            >
                {loading ? (
                    <span className="load-more-spinner" />
                ) : (
                    <>
                        <span className="load-more-icon">↓</span>
                        {t?.loadMore || '加载更多'}
                    </>
                )}
            </button>
        </div>
    )
}
