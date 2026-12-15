import { afterEach, describe, expect, it, vi } from 'vitest'
import { cacheArticleDetail, prefetchArticleDetail, prefetchArticleDetails, readCachedArticleDetail } from './articleDetailCache'

afterEach(() => {
    sessionStorage.clear()
    delete window.__ANIMEPULSE_INITIAL_ARTICLE__
    vi.unstubAllGlobals()
    vi.useRealTimers()
})

describe('article detail cache', () => {
    it('reads SSR-injected article detail before the network is needed', () => {
        window.__ANIMEPULSE_INITIAL_ARTICLE__ = {
            slug: 'fast-post',
            title: 'Fast post',
            content: '<p>Body</p>',
        }

        const article = readCachedArticleDetail('fast-post')

        expect(article.title).toBe('Fast post')
        expect(sessionStorage.getItem('article_detail_cache:fast-post')).toContain('Fast post')
    })

    it('prefetches visible article details into session storage', async () => {
        vi.useFakeTimers()
        vi.stubGlobal('requestIdleCallback', (callback) => {
            callback()
            return 1
        })
        vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({
            ok: true,
            json: () => Promise.resolve({
                success: true,
                article: { slug: 'prefetched-post', title: 'Prefetched post' },
            }),
        })))

        prefetchArticleDetails([{ slug: 'prefetched-post' }], { limit: 1 })
        await vi.runAllTimersAsync()

        expect(readCachedArticleDetail('prefetched-post').title).toBe('Prefetched post')
    })

    it('prefetches a single article detail immediately for likely clicks', async () => {
        vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({
            ok: true,
            json: () => Promise.resolve({
                success: true,
                article: { slug: 'hover-post', title: 'Hover prefetched post' },
            }),
        })))

        const article = await prefetchArticleDetail('hover-post')

        expect(fetch).toHaveBeenCalledWith(expect.stringContaining('/api/articles/hover-post'))
        expect(article.title).toBe('Hover prefetched post')
        expect(readCachedArticleDetail('hover-post').title).toBe('Hover prefetched post')
    })

    it('stores explicit article details', () => {
        cacheArticleDetail({ slug: 'stored-post', title: 'Stored post' })

        expect(readCachedArticleDetail('stored-post').title).toBe('Stored post')
    })
})
