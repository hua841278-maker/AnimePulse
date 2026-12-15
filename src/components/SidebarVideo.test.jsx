import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import SidebarVideo from './SidebarVideo'
import { LanguageProvider, useLang } from '../context/LanguageContext'

function TrailerWithLanguageSwitch() {
    const { setLang } = useLang()
    return <><button onClick={() => setLang('zh')}>切换中文</button><SidebarVideo /></>
}

vi.mock('../config', () => ({
    API_BASE: '',
}))

class MockIntersectionObserver {
    observe = vi.fn()
    unobserve = vi.fn()
    disconnect = vi.fn()
}

describe('SidebarVideo', () => {
    beforeEach(() => {
        localStorage.setItem('ap_lang', 'en')
        vi.stubGlobal('IntersectionObserver', MockIntersectionObserver)
        vi.stubGlobal('fetch', vi.fn(() => Promise.resolve({
            json: () => Promise.resolve({
                success: true,
                trailers: [{
                    id: 1,
                    title: 'Test trailer',
                    synopsis: 'A short trailer synopsis.',
                    trailer_url: 'https://www.youtube.com/embed/abc123',
                    cover_image: '/uploads/trailer.jpg',
                }],
            }),
        })))
        sessionStorage.clear()
    })

    afterEach(() => {
        localStorage.removeItem('ap_lang')
        vi.unstubAllGlobals()
    })

    it('does not mount the YouTube iframe until the visitor clicks the thumbnail', async () => {
        render(<LanguageProvider><SidebarVideo /></LanguageProvider>)

        await screen.findByText('Featured Trailers')

        expect(document.querySelector('iframe')).not.toBeInTheDocument()
        expect(screen.getByAltText('Test trailer')).toHaveAttribute('loading', 'lazy')

        fireEvent.click(screen.getByAltText('Test trailer').closest('.video-thumbnail-placeholder'))

        await waitFor(() => {
            expect(document.querySelector('iframe')).toBeInTheDocument()
        })
        expect(document.querySelector('iframe')).toHaveAttribute('src', expect.stringContaining('youtube.com/embed/abc123'))
    })

    it('updates the trailer heading and next button when switching to Chinese', async () => {
        render(<LanguageProvider><TrailerWithLanguageSwitch /></LanguageProvider>)
        await screen.findByRole('heading', { name: /Featured Trailers/ })

        fireEvent.click(screen.getByRole('button', { name: '切换中文' }))

        expect(screen.getByRole('heading', { name: /精选预告片/ })).toBeInTheDocument()
        expect(screen.getByRole('button', { name: /下一部/ })).toBeInTheDocument()
        expect(screen.queryByRole('heading', { name: /Featured Trailers/ })).not.toBeInTheDocument()
    })
})
