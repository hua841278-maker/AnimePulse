import { cleanup, render, waitFor } from '@testing-library/react'
import { HelmetProvider } from 'react-helmet-async'
import { afterEach, describe, expect, it } from 'vitest'
import SEOHead from './SEOHead'

describe('SEOHead', () => {
    afterEach(() => {
        cleanup()
        document.head.innerHTML = ''
    })

    it('removes SSR-owned SEO tags so Helmet does not leave duplicate rendered metadata', async () => {
        document.head.innerHTML = `
            <title data-ssr-seo="true">SSR title</title>
            <meta data-ssr-seo="true" name="description" content="SSR description">
            <link data-ssr-seo="true" rel="canonical" href="https://example.com/en/post/old">
        `

        render(
            <HelmetProvider>
                <SEOHead
                    title="5 Masterpiece Shonen Anime You Should Watch Before Black Clover Returns | AnimePulse"
                    description="A focused AnimePulse guide to five shonen anime worth watching before Black Clover returns, with context for story, action and fan appeal."
                    url="/en/post/5-masterpiece-shonen-better-than-black-clover"
                    type="article"
                />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelectorAll('[data-ssr-seo="true"]')).toHaveLength(0)
        })

        expect(document.head.querySelectorAll('title')).toHaveLength(1)
        expect(document.head.querySelector('title').textContent.length).toBeLessThanOrEqual(68)
        expect(document.head.querySelectorAll('meta[name="description"]')).toHaveLength(1)
        expect(document.head.querySelectorAll('link[rel="canonical"]')).toHaveLength(1)
    })

    it('keeps one safely serialized JSON-LD script when SPA metadata changes', async () => {
        const unsafeName = 'AnimePulse</script>\u2028'
        const enJsonLd = JSON.stringify({ '@context': 'https://schema.org', '@type': 'WebSite', name: unsafeName, inLanguage: 'en' })
        const zhJsonLd = JSON.stringify({ '@context': 'https://schema.org', '@type': 'WebSite', inLanguage: 'zh' })
        const view = render(
            <HelmetProvider>
                <SEOHead title="Home" description="Home description" jsonLd={enJsonLd} />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelector('script[type="application/ld+json"]')).not.toBeNull()
        })
        const initialScriptText = document.head.querySelector('script[type="application/ld+json"]').textContent
        expect(initialScriptText).not.toContain('<')
        expect(initialScriptText).toContain('\\u003c/script>')
        expect(initialScriptText).toContain('\\u2028')
        expect(JSON.parse(initialScriptText).name).toBe(unsafeName)

        view.rerender(
            <HelmetProvider>
                <SEOHead title="主页" description="主页描述" lang="zh" jsonLd={zhJsonLd} />
            </HelmetProvider>
        )

        await waitFor(() => {
            const scripts = document.head.querySelectorAll('script[type="application/ld+json"]')
            expect(scripts).toHaveLength(1)
            expect(scripts[0].textContent).toBe(zhJsonLd)
        })
    })

    it('uses the current route as canonical when callers omit the url prop', async () => {
        window.history.pushState({}, '', '/zh/news')

        render(
            <HelmetProvider>
                <SEOHead
                    title="新闻资讯 - AnimePulse"
                    description="AnimePulse 新闻资讯频道持续追踪动画企划、声优阵容、制作公司、预告片、档期变动和行业动态。"
                />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelector('link[rel="canonical"]')).not.toBeNull()
        })

        expect(document.head.querySelector('link[rel="canonical"]').getAttribute('href')).toBe(
            'https://example.com/zh/news'
        )
        expect(
            document.head.querySelector('link[rel="alternate"][hreflang="en"]').getAttribute('href')
        ).toBe('https://example.com/en/news')
        expect(
            document.head.querySelector('link[rel="alternate"][hreflang="zh-CN"]').getAttribute('href')
        ).toBe('https://example.com/zh/news')
    })

    it('canonicalizes legacy bare article paths to the English article URL', async () => {
        render(
            <HelmetProvider>
                <SEOHead
                    title="Cyberpunk Edgerunners 2 news | AnimePulse"
                    description="A focused AnimePulse article about Cyberpunk Edgerunners 2 news, release context, staff details and what fans should watch next."
                    url="/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026"
                    type="article"
                />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelector('link[rel="canonical"]')).not.toBeNull()
        })

        expect(document.head.querySelector('link[rel="canonical"]').getAttribute('href')).toBe(
            'https://example.com/en/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026'
        )
        expect(
            document.head.querySelector('link[rel="alternate"][hreflang="zh-CN"]').getAttribute('href')
        ).toBe('https://example.com/zh/post/cyberpunk-edgerunners-2-taliya-yang-fall-2026')
    })

    it('uses the active locale and only real article alternates', async () => {
        render(
            <HelmetProvider>
                <SEOHead
                    title="English article"
                    description="A complete English article description with enough context for search snippets and social previews."
                    url="/en/post/sample-slug"
                    lang="en"
                    alternateLangs={['en', 'zh']}
                    type="article"
                />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelector('meta[property="og:locale"]')).not.toBeNull()
        })

        expect(document.head.querySelector('meta[property="og:locale"]').getAttribute('content')).toBe('en_US')
        expect(document.head.querySelector('link[rel="alternate"][hreflang="en"]')).not.toBeNull()
        expect(document.head.querySelector('link[rel="alternate"][hreflang="zh-CN"]')).not.toBeNull()
        expect(document.head.querySelector('link[rel="alternate"][hreflang="ja"]')).toBeNull()
        expect(document.documentElement.getAttribute('lang')).toBe('en')
    })

    it('supports an exact noindex follow robots directive without canonical or alternates', async () => {
        render(
            <HelmetProvider>
                <SEOHead
                    title="Empty reviews"
                    description="There are no indexable reviews yet."
                    url="/en/reviews"
                    robots="noindex, follow"
                />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelector('meta[name="robots"]')).not.toBeNull()
        })

        expect(document.head.querySelector('meta[name="robots"]').getAttribute('content')).toBe('noindex, follow')
        expect(document.head.querySelector('link[rel="canonical"]')).toBeNull()
        expect(document.head.querySelector('link[rel="alternate"]')).toBeNull()
    })

    it('treats padded mixed-case noindex directives as non-indexable', async () => {
        render(
            <HelmetProvider>
                <SEOHead
                    title="Empty anime"
                    description="No anime rows are available."
                    url="/en/anime"
                    robots="   NoIndex, Follow"
                />
            </HelmetProvider>
        )

        await waitFor(() => {
            expect(document.head.querySelector('meta[name="robots"]')).not.toBeNull()
        })

        expect(document.head.querySelector('meta[name="robots"]').getAttribute('content')).toBe('   NoIndex, Follow')
        expect(document.head.querySelector('link[rel="canonical"]')).toBeNull()
        expect(document.head.querySelector('link[rel="alternate"]')).toBeNull()
    })
})
