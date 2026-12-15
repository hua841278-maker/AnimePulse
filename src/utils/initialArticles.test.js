import { afterEach, describe, expect, it } from 'vitest'
import { readInitialHomeArticles } from './initialArticles'

describe('readInitialHomeArticles', () => {
    afterEach(() => {
        delete window.__ANIMEPULSE_INITIAL_ARTICLES__
        sessionStorage.clear()
    })

    it('uses SSR-injected article summaries before waiting for the articles API', () => {
        window.__ANIMEPULSE_INITIAL_ARTICLES__ = [{
            slug: 'ssr-article',
            title: 'SSR article',
            excerpt: 'Rendered from the first HTML response.',
        }]

        expect(readInitialHomeArticles()).toEqual(window.__ANIMEPULSE_INITIAL_ARTICLES__)
    })

    it('falls back to session storage when the SSR payload is not present', () => {
        sessionStorage.setItem('home_articles_cache', JSON.stringify([{ slug: 'cached-article' }]))

        expect(readInitialHomeArticles()).toEqual([{ slug: 'cached-article' }])
    })
})
