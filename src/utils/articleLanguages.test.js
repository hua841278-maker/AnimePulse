import { describe, expect, it } from 'vitest'
import {
    getArticleHref,
    getArticleLanguage,
    getAvailableArticleLangs,
} from './articleLanguages'
import { getTranslatedField } from './langUtils'

const article = {
    slug: 'sample-slug',
    availableLangs: ['en', 'zh'],
    indexableLangs: ['en', 'zh'],
    canonicalLang: 'en',
    translations: {
        en: {
            title: 'English title',
            html_content: 'English body',
        },
    },
}

describe('article language resolver', () => {
    it('uses the requested language when it is available', () => {
        expect(getArticleLanguage(article, 'zh')).toBe('zh')
        expect(getArticleHref(article, 'zh')).toBe('/zh/post/sample-slug')
    })

    it('resolves an unavailable language to the canonical language', () => {
        expect(getArticleLanguage(article, 'ja')).toBe('en')
        expect(getArticleHref(article, 'ja')).toBe('/en/post/sample-slug')
    })

    it('does not invent language links when no language is available', () => {
        expect(getAvailableArticleLangs({ slug: 'empty' })).toEqual([])
        expect(getArticleHref({ slug: 'empty' }, 'ja')).toBeNull()
    })

    it('uses the Chinese title, excerpt, and URL for a public article summary without a body', () => {
        const summary = {
            slug: 'bilingual-news',
            title: '原始标题示例',
            excerpt: '原始摘要',
            translations: {
                zh: { title: '中文标题示例', excerpt: '中文摘要' },
                en: { title: 'English title', excerpt: 'English excerpt' },
            },
        }

        expect(getTranslatedField(summary, 'zh', 'title')).toBe('中文标题示例')
        expect(getTranslatedField(summary, 'zh', 'excerpt')).toBe('中文摘要')
        expect(getArticleHref(summary, 'zh')).toBe('/zh/post/bilingual-news')
        expect(getTranslatedField(summary, 'en', 'title')).toBe('English title')
        expect(getArticleHref(summary, 'en')).toBe('/en/post/bilingual-news')
    })

    it('does not manufacture a Chinese route when detail metadata excludes Chinese', () => {
        const englishOnly = {
            ...article,
            availableLangs: ['en'],
            translations: { ...article.translations, zh: { title: '未发布的中文稿', excerpt: '未发布的摘要' } },
        }

        expect(getArticleHref(englishOnly, 'zh')).toBe('/en/post/sample-slug')
        expect(getTranslatedField(englishOnly, 'zh', 'title')).toBe('English title')
    })
})
