import { Link } from 'react-router-dom'
import { useBookmark } from '../context/BookmarkContext'
import { useLang } from '../context/LanguageContext'
import './UserDropdown.css'

function UserDropdown({ user, onLogout }) {
    const { bookmarks } = useBookmark()
    const { t } = useLang()

    return (
        <div className="user-dropdown nav-dropdown">
            {/* Trigger */}
            <button className="user-trigger" aria-label="用户菜单">
                <img src={user.picture} alt={user.name} className="user-avatar" />
                <span className="user-chevron">▾</span>
            </button>

            {/* Dropdown Panel */}
            <div className="nav-dropdown-menu user-menu">
                {/* Profile Header */}
                <div className="user-menu-header">
                    <img src={user.picture} alt={user.name} className="user-menu-avatar" />
                    <div>
                        <p className="user-menu-name">{user.name}</p>
                        <p className="user-menu-email">{user.email}</p>
                    </div>
                </div>

                <div className="user-menu-divider" />

                {/* Feature Links */}
                <div className="user-menu-items">
                    <Link to="/bookmarks" className="user-menu-item">
                        <span className="user-menu-icon">🔖</span>
                        <span>{t.userMenu.bookmarks}</span>
                        {bookmarks.length > 0 && (
                            <span className="user-menu-badge">{bookmarks.length}</span>
                        )}
                    </Link>
                    <Link to="/history" className="user-menu-item">
                        <span className="user-menu-icon">📖</span>
                        <span>{t.userMenu.history}</span>
                    </Link>
                </div>

                <div className="user-menu-divider" />

                {/* Logout */}
                <button className="user-menu-item user-menu-logout" onClick={onLogout}>
                    <span className="user-menu-icon">👋</span>
                    <span>{t.userMenu.logout}</span>
                </button>
            </div>
        </div>
    )
}

export default UserDropdown
