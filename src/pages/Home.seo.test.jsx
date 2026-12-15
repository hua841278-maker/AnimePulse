import { cleanup, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const testState = vi.hoisted(() => ({
    initialArticles: [],
    lang: 'en',
}))

vi.mock('../utils/initialArticles', () => ({
    readInitialHomeArticles: () => testState.initialArticles,
}))
vi.mock('../utils/articleDetailCache', () => ({ prefetchArticleDetails: vi.fn() }))
vi.mock('../hooks/useScrollReveal', () => ({ useScrollReveal: () => ({ current: null }) }))
vi.mock('../context/LanguageContext', () => ({
    useLang: () => ({
        lang: testState.lang,
        t: { home: { latest: 'Latest', loadMore: 'Load more' }, categoryPage: { relatedLabels: {} } },
    }),
}))
vi.mock('../components/HeroSlider', () => ({ default: () => <div>slider</div> }))
vi.mock('../components/ArticleCard', () => ({ default: () => <article>card</article> }))
vi.mock('../components/Sidebar', () => ({ default: () => <aside>sidebar</aside> }))
vi.mock('../components/LoadMoreButton', () => ({ default: () => null }))
const HOME_COPY = {
    en: {
        h1: 'Verified Anime Release Dates & Watch Guides',
        latest: 'Latest anime release updates',
    },
    zh: {
        h1: '可核验的动漫播出与观看指南',
        latest: '最新动漫播出更新',
    },
    ja: {
        h1: '検証済みアニメ放送日と視聴ガイド',
        latest: '最新アニメ放送日・配信情報',
    },
    ko: {
        h1: '검증된 애니 방영일 및 시청 가이드',
        latest: '최신 애니 방영일 및 스트리밍 업데이트',
    },
}

async function renderHome({ initialArticles = [], lang = 'en' } = {}) {
    testState.initialArticles = initialArticles
    testState.lang = lang
    vi.resetModules()
    const [{ HelmetProvider }, { default: Home }] = await Promise.all([
        import('react-helmet-async'),
        import('./Home'),
    ])
    return render(<HelmetProvider><MemoryRouter><Home /></MemoryRouter></HelmetProvider>)
}

function readWebsiteSchemas() {
    return Array.from(document.head.querySelectorAll('script[type="application/ld+json"]'))
        .map(script => JSON.parse(script.textContent))
        .filter(schema => schema['@type'] === 'WebSite')
}

async function expectSingleWebsiteSchema(lang) {
    let schemas = []
    await waitFor(() => {
        schemas = readWebsiteSchemas()
        expect(schemas).toHaveLength(1)
    })
    expect(schemas[0]).toMatchObject({
        '@context': 'https://schema.org',
        '@type': 'WebSite',
        name: 'AnimePulse',
        url: 'https://example.com',
        inLanguage: lang,
        potentialAction: {
            '@type': 'SearchAction',
            target: `https://example.com/${lang}/search?q={search_term_string}`,
            'query-input': 'required name=search_term_string',
        },
    })
    return schemas[0]
}

describe('Home SEO', () => {
    beforeEach(() => {
        sessionStorage.clear()
        vi.stubGlobal('fetch', vi.fn(() => new Promise(() => {})))
    })

    afterEach(() => {
        cleanup()
        document.head.innerHTML = ''
        vi.unstubAllGlobals()
    })

    it.each(Object.entries(HOME_COPY))(
        'renders localized H1 and website metadata for %s',
        async (lang, copy) => {
            await renderHome({ lang })

            expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
            expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(copy.h1)
            expect(screen.getByRole('heading', { level: 2 })).toHaveTextContent(copy.latest)
            await waitFor(() => {
                expect(document.head.querySelector('meta[property="og:type"]')).toHaveAttribute('content', 'website')
            })
            await expectSingleWebsiteSchema(lang)
        },
    )

    it('keeps the H1 and website metadata while articles are loading', async () => {
        await renderHome({ initialArticles: null })

        expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
        expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(HOME_COPY.en.h1)
        await waitFor(() => {
            expect(document.head.querySelector('meta[property="og:type"]')).toHaveAttribute('content', 'website')
        })
        await expectSingleWebsiteSchema('en')
    })

    it('keeps the H1 and website metadata when no articles are available', async () => {
        await renderHome({ initialArticles: [] })

        expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
        expect(screen.getByRole('heading', { level: 1 })).toHaveTextContent(HOME_COPY.en.h1)
        await waitFor(() => {
            expect(document.head.querySelector('meta[property="og:type"]')).toHaveAttribute('content', 'website')
        })
        await expectSingleWebsiteSchema('en')
    })

    it('replaces the SSR-owned WebSite schema with one client-owned schema after hydration', async () => {
        document.head.innerHTML = `
            <script type="application/ld+json" data-ssr-seo="true">
                {"@context":"https://schema.org","@type":"WebSite","name":"AnimePulse","url":"https://example.com"}
            </script>
        `

        await renderHome({ initialArticles: [], lang: 'en' })

        await waitFor(() => {
            expect(document.head.querySelectorAll('[data-ssr-seo="true"]')).toHaveLength(0)
        })

        await expectSingleWebsiteSchema('en')
    })
})
