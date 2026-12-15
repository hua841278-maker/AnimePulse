import { fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'
import { describe, expect, it, vi } from 'vitest'
import { SearchProvider } from '../context/SearchContext'
import Navbar from './Navbar'

vi.mock('../context/LanguageContext', () => ({
    LANG_CYCLE: ['en', 'zh', 'ja', 'ko'],
    LANG_LABELS: { en: 'EN', zh: '中文', ja: '日本語', ko: '한국어' },
    LANG_SHORT: { en: 'EN', zh: '中', ja: '日', ko: '한' },
    useLang: () => ({
        lang: 'zh',
        setLang: vi.fn(),
        detecting: false,
        t: {
            nav: {
                home: '首页',
                anime: '热播番剧',
                news: '资讯',
                rankings: '排行榜',
                guide: '行业动态',
                search: '搜索资讯...',
                login: '登录',
                newsChannel: '新闻资讯',
                animeNews: '新番速报',
                classicAnime: '经典老番',
                manga: '漫画资讯',
                reviews: '影视情报',
                games: '游戏资讯',
                easterEggs: '彩蛋解析',
            },
        },
    }),
}))

vi.mock('../context/PublicUserContext', () => ({
    usePublicUser: () => ({
        publicUser: null,
        loginPublicUser: vi.fn(),
        logoutPublicUser: vi.fn(),
    }),
}))

vi.mock('./LazyGoogleLogin', () => ({
    default: () => <button type="button">登录</button>,
}))

vi.mock('./Logo', () => ({
    default: () => <span data-testid="logo" />,
}))

function LocationProbe() {
    const location = useLocation()
    return <span data-testid="location">{location.pathname}{location.search}</span>
}

describe('Navbar search', () => {
    it('submits news queries to the localized search page', () => {
        render(
            <MemoryRouter initialEntries={['/zh']}>
                <SearchProvider>
                    <Routes>
                        <Route path="/zh" element={<><Navbar /><LocationProbe /></>} />
                        <Route path="/zh/search" element={<LocationProbe />} />
                    </Routes>
                </SearchProvider>
            </MemoryRouter>
        )

        const input = screen.getByPlaceholderText('搜索资讯...')
        fireEvent.change(input, {
            target: { value: '龙珠 手办' },
        })
        fireEvent.submit(input.closest('form'))

        expect(screen.getByTestId('location')).toHaveTextContent('/zh/search?q=%E9%BE%99%E7%8F%A0+%E6%89%8B%E5%8A%9E')
    })
})
