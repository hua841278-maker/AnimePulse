import { describe, expect, it } from 'vitest'
import {
    filterCategoryArticles,
    getCategoryAliases,
    hasIndexableCategoryContent,
} from './CategoryPage'

describe('CategoryPage aliases', () => {
    it('keeps backend-supported aliases in each public category', () => {
        const articles = [
            null,
            'malformed article',
            { category: '新闻' },
            { category: '新闻资讯' },
            { category: 'Events' },
            { category: 'People' },
            { category: '评测' },
            { category: 'Live-Action' },
            { category: '排行榜' },
            { category: 'Rankings' },
            { category: '指南' },
            { category: '行业动态' },
            { category: 'Industry' },
            { category: 'Music' },
            { category: 'Merch' },
        ]

        expect(filterCategoryArticles(articles, '新闻资讯')).toHaveLength(4)
        expect(filterCategoryArticles(articles, '影视情报')).toHaveLength(2)
        expect(filterCategoryArticles(articles, '排行榜')).toHaveLength(2)
        expect(filterCategoryArticles(articles, '行业动态')).toHaveLength(7)
    })

    it('keeps anime-news aliases separate from the anime series route', () => {
        expect(getCategoryAliases('新番速报')).toEqual([
            '新番速报',
            'Anime News',
            'Release Dates',
        ])
    })
})

describe('CategoryPage indexing policy', () => {
    it('fails closed when indexableLangs is missing or not an array', () => {
        expect(hasIndexableCategoryContent([{ category: 'news' }], 'en')).toBe(false)
        expect(hasIndexableCategoryContent([{ category: 'news', indexableLangs: null }], 'en')).toBe(false)
        expect(hasIndexableCategoryContent([{ category: 'news', indexableLangs: 'en' }], 'en')).toBe(false)
    })

    it('indexes a category only when an article explicitly supports the language', () => {
        expect(hasIndexableCategoryContent([{ category: 'news', indexableLangs: ['zh'] }], 'en')).toBe(false)
        expect(hasIndexableCategoryContent([{ category: 'news', indexableLangs: ['en', 'zh'] }], 'en')).toBe(true)
    })
})
