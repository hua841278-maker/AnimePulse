import { createContext, useContext, useState, useEffect } from 'react'

const BookmarkContext = createContext(null)

const STORAGE_KEY = 'ap_bookmarks'

export function BookmarkProvider({ children }) {
    const [bookmarks, setBookmarks] = useState(() => {
        try {
            return JSON.parse(localStorage.getItem(STORAGE_KEY) || '[]')
        } catch {
            return []
        }
    })

    // Keep localStorage in sync
    useEffect(() => {
        localStorage.setItem(STORAGE_KEY, JSON.stringify(bookmarks))
    }, [bookmarks])

    const addBookmark = (article) => {
        setBookmarks(prev => {
            if (prev.some(b => b.slug === article.slug)) return prev
            return [{ ...article, savedAt: new Date().toISOString() }, ...prev]
        })
    }

    const removeBookmark = (slug) => {
        setBookmarks(prev => prev.filter(b => b.slug !== slug))
    }

    const isBookmarked = (slug) => bookmarks.some(b => b.slug === slug)

    const toggleBookmark = (article) => {
        if (isBookmarked(article.slug)) {
            removeBookmark(article.slug)
            return false
        } else {
            addBookmark(article)
            return true
        }
    }

    return (
        <BookmarkContext.Provider value={{ bookmarks, addBookmark, removeBookmark, isBookmarked, toggleBookmark }}>
            {children}
        </BookmarkContext.Provider>
    )
}

export function useBookmark() {
    const ctx = useContext(BookmarkContext)
    if (!ctx) throw new Error('useBookmark must be within BookmarkProvider')
    return ctx
}
