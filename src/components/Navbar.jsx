import { useState, useEffect } from 'react'
import { Link, useNavigate } from 'react-router-dom'
import { useSearch } from '../context/SearchContext'
import { usePublicUser } from '../context/PublicUserContext'
import { useLang, LANG_LABELS, LANG_SHORT, LANG_CYCLE } from '../context/LanguageContext'
import LazyGoogleLogin from './LazyGoogleLogin'
import UserDropdown from './UserDropdown'
import WelcomeToast from './WelcomeToast'
import Logo from './Logo'
import './Navbar.css'

function Navbar() {
    const { searchQuery, setSearchQuery } = useSearch()
    const { publicUser, loginPublicUser, logoutPublicUser } = usePublicUser()
    const { lang, setLang, t, detecting } = useLang()
    const navigate = useNavigate()
    const [toastUser, setToastUser] = useState(null)
    const [scrolled, setScrolled] = useState(false)
    const [loginError, setLoginError] = useState('')

    useEffect(() => {
        const onScroll = () => setScrolled(window.scrollY > 60)
        window.addEventListener('scroll', onScroll, { passive: true })
        return () => window.removeEventListener('scroll', onScroll)
    }, [])

    const handleSearchChange = (e) => {
        setSearchQuery(e.target.value)
    }

    const handleSearchSubmit = (e) => {
        e.preventDefault()
        const query = searchQuery.trim()
        if (query) {
            const params = new URLSearchParams({ q: query })
            navigate(`/${lang}/search?${params.toString()}`)
        }
    }

    const handleLogin = async (res) => {
        setLoginError('')
        const ok = await loginPublicUser(res)
        if (ok) {
            // Show welcome toast — read user from localStorage since state update is async
            const saved = localStorage.getItem('public_user')
            if (saved) setToastUser(JSON.parse(saved))
        } else {
            setLoginError('Login failed. Please try again.')
            setTimeout(() => setLoginError(''), 5000)
        }
    }

    const handleLoginError = () => {
        setLoginError('Google sign-in was cancelled or failed.')
        setTimeout(() => setLoginError(''), 5000)
    }

    return (
        <>
            <header className={`navbar${scrolled ? ' navbar-scrolled' : ''}`}>
                <div className="container navbar-container">
                    <Link to={`/${lang}`} className="navbar-logo">
                        <Logo width="32px" height="32px" className="logo-icon" />
                        <span className="logo-text">AnimePulse</span>
                    </Link>

                    <nav className="navbar-nav">
                        <Link to={`/${lang}`} className="nav-link">{t.nav.home}</Link>
                        <Link to={`/${lang}/anime`} className="nav-link">{t.nav.anime}</Link>

                        {/* News Dropdown */}
                        <div className="nav-dropdown">
                            <span className="nav-link nav-link-dropdown">
                                {t.nav.news} ▾
                            </span>
                            <div className="nav-dropdown-menu">
                                <Link to={`/${lang}/news`} className="dropdown-item">{t.nav.newsChannel}</Link>
                                <Link to={`/${lang}/anime-news`} className="dropdown-item">{t.nav.animeNews}</Link>
                                <Link to={`/${lang}/classic-anime`} className="dropdown-item">{t.nav.classicAnime}</Link>
                                <Link to={`/${lang}/manga`} className="dropdown-item">{t.nav.manga}</Link>
                                <Link to={`/${lang}/reviews`} className="dropdown-item">{t.nav.reviews}</Link>
                                <Link to={`/${lang}/games`} className="dropdown-item">{t.nav.games}</Link>
                                <Link to={`/${lang}/easter-eggs`} className="dropdown-item">{t.nav.easterEggs}</Link>
                            </div>
                        </div>

                        <Link to={`/${lang}/rankings`} className="nav-link">{t.nav.rankings}</Link>
                        <Link to={`/${lang}/guide`} className="nav-link">{t.nav.guide}</Link>
                    </nav>

                    <div className="navbar-actions">
                        <form className="navbar-search" onSubmit={handleSearchSubmit}>
                            <input
                                type="text"
                                className="search-input"
                                placeholder={t.nav.search}
                                value={searchQuery}
                                onChange={handleSearchChange}
                            />
                            <button type="submit" className="btn-icon search-btn" aria-label="搜索">
                                <svg xmlns="http://www.w3.org/2000/svg" width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2" strokeLinecap="round" strokeLinejoin="round">
                                    <circle cx="11" cy="11" r="8"></circle>
                                    <path d="m21 21-4.3-4.3"></path>
                                </svg>
                            </button>
                        </form>

                        {/* Language Picker */}
                        <div className="nav-dropdown lang-picker">
                            <button className={`lang-toggle${detecting ? ' detecting' : ''}`} aria-label="Language">
                                <span className="lang-globe">🌐</span>
                                <span className="lang-current">{LANG_SHORT[lang]}</span>
                                <span className="lang-arrow">▾</span>
                            </button>
                            <div className="nav-dropdown-menu lang-menu">
                                {LANG_CYCLE.map(l => (
                                    <button
                                        key={l}
                                        className={`lang-option-btn ${lang === l ? 'active' : ''}`}
                                        onClick={() => {
                                            setLang(l);
                                            const currentPath = window.location.pathname;
                                            const segments = currentPath.split('/');
                                            if (segments.length > 1 && LANG_CYCLE.includes(segments[1])) {
                                                segments[1] = l;
                                                navigate(segments.join('/'));
                                            } else {
                                                navigate(`/${l}`);
                                            }
                                        }}
                                    >
                                        <span className="lang-flag">
                                            {l === 'zh' ? '🇨🇳' : l === 'en' ? '🇬🇧' : l === 'ko' ? '🇰🇷' : '🇯🇵'}
                                        </span>
                                        {LANG_LABELS[l]}
                                    </button>
                                ))}
                            </div>
                        </div>

                        {/* Auth Section */}
                        <div className="navbar-auth">
                            {publicUser ? (
                                <UserDropdown user={publicUser} onLogout={logoutPublicUser} />
                            ) : (
                                <div className="login-cta">
                                    <LazyGoogleLogin
                                        onSuccess={handleLogin}
                                        onError={handleLoginError}
                                        buttonLabel={t.nav.login || 'Sign in'}
                                        loadingLabel="Loading Google..."
                                        theme="filled_black"
                                        type="standard"
                                        size="medium"
                                        shape="pill"
                                        text="signin"
                                    />
                                    {loginError && (
                                        <div style={{
                                            position: 'absolute',
                                            top: '110%',
                                            right: 0,
                                            background: '#ef4444',
                                            color: '#fff',
                                            padding: '6px 12px',
                                            borderRadius: '8px',
                                            fontSize: '12px',
                                            whiteSpace: 'nowrap',
                                            zIndex: 9999,
                                            boxShadow: '0 4px 12px rgba(0,0,0,0.2)',
                                        }}>
                                            ⚠️ {loginError}
                                        </div>
                                    )}
                                </div>
                            )}
                        </div>
                    </div>
                </div>
            </header>

            {/* Welcome toast — shown after login */}
            {toastUser && (
                <WelcomeToast user={toastUser} onClose={() => setToastUser(null)} />
            )}
        </>
    )
}

export default Navbar
