import { useBookmark } from '../context/BookmarkContext'
import './BookmarkButton.css'

function BookmarkButton({ article, size = 'md' }) {
    const { isBookmarked, toggleBookmark } = useBookmark()
    const saved = isBookmarked(article?.slug)

    const handleClick = (e) => {
        e.preventDefault()
        e.stopPropagation()
        toggleBookmark(article)
    }

    return (
        <button
            className={`bookmark-btn bookmark-btn--${size} ${saved ? 'saved' : ''}`}
            onClick={handleClick}
            title={saved ? '取消收藏' : '收藏文章'}
            aria-label={saved ? '取消收藏' : '收藏文章'}
        >
            <svg viewBox="0 0 24 24" width="18" height="18" stroke="currentColor" strokeWidth="2" fill={saved ? 'currentColor' : 'none'}>
                <path d="M19 21l-7-5-7 5V5a2 2 0 0 1 2-2h10a2 2 0 0 1 2 2z" />
            </svg>
            {size !== 'sm' && (
                <span className="bookmark-label">{saved ? '已收藏' : '收藏'}</span>
            )}
        </button>
    )
}

export default BookmarkButton
