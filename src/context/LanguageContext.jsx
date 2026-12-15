import { createContext, useContext, useState, useEffect } from 'react'
import zh from '../locales/zh'
import en from '../locales/en'
import ja from '../locales/ja'
import ko from '../locales/ko'

const translations = { zh, en, ja, ko }

export const LANG_CYCLE = ['en', 'zh', 'ja', 'ko']

export const LANG_LABELS = { en: 'EN', zh: '中文', ja: '日本語', ko: '한국어' }
export const LANG_SHORT  = { en: 'EN', zh: '中', ja: '日', ko: '한' }

// Country code → language mapping
/**
 * Detect language from IP (only on first visit with no saved preference).
 * Uses ipapi.co — free tier, no API key needed (max 1000 req/day).
 * Falls back to browser navigator.language if the API fails.
 */
/** Fallback: use browser's Accept-Language */
function detectLangFromBrowser() {
    const nav = (navigator.language || navigator.languages?.[0] || 'en').toLowerCase()
    if (nav.startsWith('zh')) return 'zh'
    if (nav.startsWith('ja')) return 'ja'
    if (nav.startsWith('ko')) return 'ko'
    return 'en'
}

const LanguageContext = createContext(null)

export function LanguageProvider({ children }) {
    // 'auto' means we haven't resolved yet
    const [lang, setLangState] = useState(() => {
        // If user has a saved preference, use it immediately
        const saved = localStorage.getItem('ap_lang')
        if (saved && LANG_CYCLE.includes(saved)) return saved
        // Otherwise start with browser hint while we wait for IP detection
        return detectLangFromBrowser()
    })
    const detecting = false

    useEffect(() => {
        // Save the browser-derived language once so subsequent visits are instant.
        const saved = localStorage.getItem('ap_lang')
        if (saved && LANG_CYCLE.includes(saved)) return

        localStorage.setItem('ap_lang', lang)
    }, [lang])

    const setLang = (l) => {
        if (!LANG_CYCLE.includes(l)) return
        // User manually picked → persist their choice
        localStorage.setItem('ap_lang', l)
        setLangState(l)
    }

    const cycleLang = () => {
        const idx = LANG_CYCLE.indexOf(lang)
        setLang(LANG_CYCLE[(idx + 1) % LANG_CYCLE.length])
    }

    const t = translations[lang]

    return (
        <LanguageContext.Provider value={{ lang, cycleLang, setLang, t, LANG_CYCLE, detecting }}>
            {children}
        </LanguageContext.Provider>
    )
}

export function useLang() {
    const ctx = useContext(LanguageContext)
    if (!ctx) throw new Error('useLang must be used within LanguageProvider')
    return ctx
}
