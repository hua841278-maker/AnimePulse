import { fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import HeroSlider from './HeroSlider'

vi.mock('../context/LanguageContext', () => ({
    useLang: () => ({
        lang: 'zh',
        t: {
            home: {
                minRead: '分钟阅读',
                readMore: '阅读全文',
            },
            categoryPage: {
                relatedLabels: {
                    '排行榜': '排行榜',
                },
            },
        },
    }),
}))

vi.mock('./ParticleField', () => ({
    default: () => <div data-testid="particle-field" />,
}))

describe('HeroSlider', () => {
    const articles = [
        {
            slug: 'test-hero-article',
            title: '测试大图文章',
            excerpt: '这是一段测试摘要。',
            date: '2026-06-06',
            readTime: 4,
            category: '排行榜',
            coverImage: '/uploads/test-cover.png',
        },
        {
            slug: 'second-article',
            title: '第二篇文章',
            excerpt: '第二段摘要。',
            date: '2026-06-06',
            readTime: 3,
            category: '资讯',
            coverImage: '/uploads/second-cover.png',
        },
    ]

    it('links the active hero image area to the article without turning carousel controls into links', () => {
        render(
            <MemoryRouter>
                <HeroSlider articles={articles} />
            </MemoryRouter>
        )

        const slider = screen.getByLabelText('Featured articles slideshow')
        const imageLink = within(slider).getByLabelText('打开文章大图：测试大图文章')

        expect(imageLink).toHaveAttribute('href', '/zh/post/test-hero-article')
        expect(imageLink).toHaveClass('slider-image-link')
        expect(within(slider).getByRole('button', { name: 'Previous' })).toBeInTheDocument()
        expect(within(slider).getByRole('button', { name: 'Next' })).toBeInTheDocument()
    })

    it('only mounts the active hero image before users navigate the carousel', () => {
        render(
            <MemoryRouter>
                <HeroSlider articles={articles} />
            </MemoryRouter>
        )

        const slider = screen.getByLabelText('Featured articles slideshow')

        expect(slider.querySelectorAll('.slider-img img')).toHaveLength(1)
        expect(slider.querySelector('img')).toHaveAttribute('alt', '测试大图文章')

        fireEvent.click(within(slider).getByRole('button', { name: 'Next' }))

        expect(slider.querySelectorAll('.slider-img img')).toHaveLength(2)
    })

    it('links to the language displayed when the Chinese article is unavailable', () => {
        render(
            <MemoryRouter>
                <HeroSlider articles={[{
                    ...articles[0],
                    availableLangs: ['en'],
                    canonicalLang: 'en',
                    translations: { en: { title: 'English news title', excerpt: 'English news excerpt' } },
                }]} />
            </MemoryRouter>
        )

        expect(screen.getByRole('link', { name: 'English news title' }))
            .toHaveAttribute('href', '/en/post/test-hero-article')
    })
})
