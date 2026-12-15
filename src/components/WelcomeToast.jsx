import { useEffect, useState } from 'react'
import { useLang } from '../context/LanguageContext'
import './WelcomeToast.css'

function WelcomeToast({ user, onClose }) {
    const [visible, setVisible] = useState(false)
    const { t } = useLang()

    useEffect(() => {
        if (!user) return
        // Slide in
        setTimeout(() => setVisible(true), 50)
        // Auto-dismiss after 4s
        const timer = setTimeout(() => {
            setVisible(false)
            setTimeout(onClose, 400) // wait for slide-out animation
        }, 4000)
        return () => clearTimeout(timer)
    }, [user])

    if (!user) return null

    return (
        <div className={`welcome-toast ${visible ? 'show' : ''}`}>
            <img src={user.picture} alt={user.name} className="toast-avatar" />
            <div className="toast-content">
                <p className="toast-title">{t.welcome.greeting}{user.name.split(' ')[0]}！</p>
                <p className="toast-subtitle">{t.welcome.subtitle}</p>
            </div>
            <button className="toast-close" onClick={() => { setVisible(false); setTimeout(onClose, 400) }}>×</button>
        </div>
    )
}

export default WelcomeToast
