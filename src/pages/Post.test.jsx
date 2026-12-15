import { act, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { injectMidArticleRelated } from './Post'
import Post from './Post'

vi.mock('../context/LanguageContext', () => ({
    useLang: () => ({
        lang: 'zh',
        t: {
            post: {
                loading: 'Loading...',
                notFound: 'Article not found',
                backHome: 'Back home',
                minRead: 'min read',
                midRelatedLabel: 'Related',
            },
            categoryPage: { relatedLabels: {} },
        },
    }),
}))

vi.mock('../components/SEOHead', () => ({
    default: ({ children }) => <>{children}</>,
}))

vi.mock('../components/PostSidebar', () => ({
    default: () => <aside data-testid="post-sidebar" />,
}))

vi.mock('../components/LikeButton', () => ({
    default: () => <button type="button">like</button>,
}))

vi.mock('../components/BookmarkButton', () => ({
    default: () => <button type="button">bookmark</button>,
}))

vi.mock('../components/Comments', () => ({
    default: () => <section data-testid="comments" />,
}))

vi.mock('../components/RelatedArticles', () => ({
    default: () => <section data-testid="related" />,
}))

beforeEach(() => {
    vi.stubGlobal('fetch', vi.fn((url) => {
        if (String(url).includes('/related')) {
            return Promise.resolve({
                ok: true,
                json: () => Promise.resolve({ success: true, related: [] }),
            })
        }

        return Promise.resolve({
            ok: true,
            json: () => Promise.resolve({
                success: true,
                article: {
                    slug: 'transformers-g1-stunticons-redesign-newage-toys',
                    title: 'Transformers G1 Stunticons Redesign',
                    excerpt: 'A real article excerpt',
                    content: '<h2>Fast answer</h2><p>Article body</p>',
                    category: 'News',
                    coverImage: '/uploads/transformers.jpg',
                    date: '2026-06-19',
                    readTime: 4,
                    author: 'AnimePulse',
                    translations: {},
                    schemaData: {},
                },
            }),
        })
    }))
    sessionStorage.setItem('home_articles_cache', JSON.stringify([
        { slug: 'wrong-home-article', title: 'Wrong home cached article' },
    ]))
})

afterEach(() => {
    vi.unstubAllGlobals()
    vi.useRealTimers()
    sessionStorage.clear()
    localStorage.clear()
})

describe('injectMidArticleRelated', () => {
    it('uses original related images and adds a placeholder fallback', () => {
        const html = '<h2>One</h2><p>A</p><h2>Two</h2><p>B</p>'
        const related = [
            {
                slug: 'first-related',
                title: 'First related',
                coverImage: '/uploads/first.png',
                translations: {},
            },
            {
                slug: 'second-related',
                title: 'Second related',
                coverImage: '/uploads/second.jpg',
                translations: {},
            },
        ]

        const result = injectMidArticleRelated(html, related, 'Related', 'zh')

        expect(result).toContain('src="/uploads/first.png"')
        expect(result).not.toContain('/uploads/first.png.webp')
        expect(result).toContain('onerror="this.onerror=null;this.src=')
        expect(result).toContain('/placeholders/')
    })
})

describe('Post route rendering', () => {
    it('replaces the SPA URL when the requested article language is unavailable', async () => {
        fetch.mockImplementation((url) => {
            if (String(url).includes('/related')) {
                return Promise.resolve({
                    ok: true,
                    json: () => Promise.resolve({ success: true, related: [] }),
                })
            }
            return Promise.resolve({
                ok: true,
                json: () => Promise.resolve({
                    success: true,
                    article: {
                        slug: 'english-only-post',
                        title: 'English-only post',
                        excerpt: 'English excerpt',
                        content: '<p>English body</p>',
                        category: 'News',
                        coverImage: '/uploads/english-only.jpg',
                        date: '2026-06-19',
                        readTime: 4,
                        author: 'AnimePulse',
                        translations: {},
                        availableLangs: ['en'],
                        indexableLangs: ['en'],
                        canonicalLang: 'en',
                        schemaData: {},
                    },
                }),
            })
        })

        render(
            <MemoryRouter initialEntries={['/zh/post/english-only-post']}>
                <Routes>
                    <Route path="/:lang/post/:slug" element={<Post />} />
                    <Route path="/en/post/:slug" element={<div data-testid="redirected">redirected</div>} />
                </Routes>
            </MemoryRouter>
        )

        expect(await screen.findByTestId('redirected')).toBeInTheDocument()
    })

    it('renders the requested article on post routes even when home article cache exists', async () => {
        render(
            <MemoryRouter initialEntries={['/zh/post/transformers-g1-stunticons-redesign-newage-toys']}>
                <Routes>
                    <Route path="/:lang/post/:slug" element={<Post />} />
                </Routes>
            </MemoryRouter>
        )

        await waitFor(() => {
            expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Transformers G1 Stunticons Redesign')
        })

        expect(screen.queryByText('Wrong home cached article')).not.toBeInTheDocument()
    })

    it('renders cached article detail immediately while the network refreshes', () => {
        sessionStorage.setItem('article_detail_cache:cached-fast-post', JSON.stringify({
            savedAt: Date.now(),
            article: {
                slug: 'cached-fast-post',
                title: 'Cached Fast Post',
                excerpt: 'Cached excerpt',
                content: '<h2>Cached body</h2><p>Body</p>',
                category: 'Anime',
                coverImage: '/uploads/cached-fast.jpg',
                date: '2026-06-25',
                readTime: 3,
                author: 'AnimePulse',
                translations: {},
                schemaData: {},
            },
        }))

        render(
            <MemoryRouter initialEntries={['/zh/post/cached-fast-post']}>
                <Routes>
                    <Route path="/:lang/post/:slug" element={<Post />} />
                </Routes>
            </MemoryRouter>
        )

        expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Cached Fast Post')
        expect(screen.queryByText('Loading...')).not.toBeInTheDocument()
    })

    it('defers the network refresh when cached article detail is already available', async () => {
        vi.useFakeTimers()
        sessionStorage.setItem('article_detail_cache:cached-refresh-post', JSON.stringify({
            savedAt: Date.now(),
            article: {
                slug: 'cached-refresh-post',
                title: 'Cached Refresh Post',
                excerpt: 'Cached excerpt',
                content: '<h2>Cached body</h2><p>Body</p>',
                category: 'Anime',
                coverImage: '/uploads/cached-refresh.jpg',
                date: '2026-06-25',
                readTime: 3,
                author: 'AnimePulse',
                translations: {},
                schemaData: {},
            },
        }))

        render(
            <MemoryRouter initialEntries={['/zh/post/cached-refresh-post']}>
                <Routes>
                    <Route path="/:lang/post/:slug" element={<Post />} />
                </Routes>
            </MemoryRouter>
        )

        expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Cached Refresh Post')
        expect(fetch).not.toHaveBeenCalledWith(expect.stringContaining('/api/articles/cached-refresh-post'), expect.anything())

        await act(async () => {
            await vi.advanceTimersByTimeAsync(1300)
            await Promise.resolve()
        })

        expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/articles/cached-refresh-post'), expect.anything())
    })

    it('defers comments and sidebar widgets until after the article is painted', async () => {
        vi.useFakeTimers()
        sessionStorage.setItem('article_detail_cache:deferred-post', JSON.stringify({
            savedAt: Date.now(),
            article: {
                slug: 'deferred-post',
                title: 'Deferred Widgets Post',
                excerpt: 'Cached excerpt',
                content: '<h2>Cached body</h2><p>Body</p>',
                category: 'Anime',
                coverImage: '/uploads/deferred.jpg',
                date: '2026-06-25',
                readTime: 3,
                author: 'AnimePulse',
                translations: {},
                schemaData: {},
            },
        }))

        render(
            <MemoryRouter initialEntries={['/zh/post/deferred-post']}>
                <Routes>
                    <Route path="/:lang/post/:slug" element={<Post />} />
                </Routes>
            </MemoryRouter>
        )

        expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent('Deferred Widgets Post')
        expect(screen.queryByTestId('comments')).not.toBeInTheDocument()
        expect(screen.getByLabelText('Loading sidebar')).toBeInTheDocument()

        await act(async () => {
            await vi.advanceTimersByTimeAsync(1300)
            await Promise.resolve()
        })

        expect(screen.getByTestId('comments')).toBeInTheDocument()
        expect(screen.getByTestId('post-sidebar')).toBeInTheDocument()
    })
})
