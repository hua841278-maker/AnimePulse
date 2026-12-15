import { describe, expect, it } from 'vitest'
import { buildCategorySeoMeta, normalizeMetaDescription } from './seoMeta'

describe('seo meta helpers', () => {
    it('extends short descriptions with fallback context', () => {
        const result = normalizeMetaDescription('PV 公开。', {
            title: 'Frieren Season 2 Trailer',
            fallbackText: 'The new trailer confirms returning cast, release timing, production studio details, and early story clues for anime fans following the sequel.',
        })

        expect(result.length).toBeGreaterThanOrEqual(120)
        expect(result).toContain('Frieren Season 2 Trailer')
    })

    it('keeps descriptions within search-result friendly bounds', () => {
        const result = normalizeMetaDescription('', {
            title: 'AnimePulse Latest Anime News',
            fallbackText: 'A very long anime news summary '.repeat(20),
            category: 'Anime News',
        })

        expect(result.length).toBeGreaterThanOrEqual(120)
        expect(result.length).toBeLessThanOrEqual(160)
    })

    it('builds unique English category metadata instead of generic page titles', () => {
        const news = buildCategorySeoMeta({
            category: '新闻资讯',
            label: '新闻资讯',
            englishTitle: 'News',
            lang: 'en',
        })
        const rankings = buildCategorySeoMeta({
            category: '排行榜',
            label: '排行榜',
            englishTitle: 'Rankings',
            lang: 'en',
        })

        expect(news.title).not.toEqual(rankings.title)
        expect(news.title).toContain('News')
        expect(rankings.title).toContain('Rankings')
        expect(news.description.length).toBeGreaterThanOrEqual(120)
        expect(rankings.description.length).toBeGreaterThanOrEqual(120)
    })

    it('builds natural Chinese category metadata for Chinese pages', () => {
        const news = buildCategorySeoMeta({
            category: '新闻资讯',
            label: '新闻资讯',
            englishTitle: 'News',
            lang: 'zh',
        })

        expect(news.title).toBe('新闻资讯 - 动漫资讯与专题更新 | AnimePulse')
        expect(news.description).toContain('动画企划')
        expect(news.description).toContain('AnimePulse')
        expect(news.description.length).toBeGreaterThanOrEqual(120)
        expect(news.description.length).toBeLessThanOrEqual(160)
    })
})
