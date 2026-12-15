import { Link } from 'react-router-dom'
import { useLang } from '../context/LanguageContext'
import Logo from './Logo'
import './Footer.css'

function Footer() {
    const { t, lang } = useLang()

    return (
        <footer className="footer">
            <div className="container">
                <div className="footer-grid">
                    <div className="footer-brand">
                        <Link to="/" className="footer-logo">
                            <Logo width="32px" height="32px" className="logo-icon" />
                            <span className="logo-text">AnimePulse</span>
                        </Link>
                        <p className="footer-description">{t.footer.description}</p>
                    </div>

                    <div className="footer-links">
                        <h4>{t.footer.quickLinks}</h4>
                        <ul>
                            <li><Link to="/">{t.footer.home}</Link></li>
                            <li><Link to="/news">{t.footer.news}</Link></li>
                            <li><Link to="/reviews">{t.footer.reviews}</Link></li>
                            <li><Link to="/rankings">{t.footer.rankings}</Link></li>
                        </ul>
                    </div>

                    <div className="footer-links">
                        <h4>{t.footer.categories}</h4>
                        <ul>
                            <li><Link to={`/${lang}/anime-news`}>{t.footer.animeNews}</Link></li>
                            <li><Link to={`/${lang}/classic-anime`}>{t.footer.classicAnime}</Link></li>
                            <li><Link to="/manga">{t.footer.manga}</Link></li>
                            <li><Link to="/reviews">{t.footer.reviews}</Link></li>
                            <li><Link to="/games">{t.footer.games}</Link></li>
                        </ul>
                    </div>

                    <div className="footer-links">
                        <h4>{t.footer.about}</h4>
                        <ul>
                            <li><Link to="/about">{t.footer.aboutUs}</Link></li>
                            <li><Link to="/contact">{t.footer.contact}</Link></li>
                            <li><Link to="/privacy">{t.footer.privacy}</Link></li>
                        </ul>
                    </div>
                </div>

                <div className="footer-bottom">
                    <p>{t.footer.copyright}</p>
                </div>
            </div>
        </footer>
    )
}

export default Footer
