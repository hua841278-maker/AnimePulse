import { NavLink, Outlet, useNavigate } from 'react-router-dom'
import Logo from './Logo'
import './AdminLayout.css'

function AdminLayout() {
    const navigate = useNavigate()

    return (
        <div className="admin-layout">
            {/* Admin Sidebar */}
            <aside className="admin-sidebar">
                <div className="admin-logo" onClick={() => navigate('/')}>
                    <Logo width="32px" height="32px" className="logo-icon" />
                    <span className="logo-text">AnimePulse</span>
                    <span className="admin-badge">Admin</span>
                </div>

                <nav className="admin-nav">
                    <details className="nav-group" open>
                        <summary className="nav-group-title">概览</summary>
                        <div className="nav-group-items">
                            <NavLink to="/admin" end className="admin-nav-link">
                                <span className="nav-icon">📊</span>
                                仪表盘
                            </NavLink>
                            <NavLink to="/admin/analytics" className="admin-nav-link">
                                <span className="nav-icon">📈</span>
                                数据分析
                            </NavLink>
                        </div>
                    </details>

                    <details className="nav-group" open>
                        <summary className="nav-group-title">内容管理</summary>
                        <div className="nav-group-items">
                            <NavLink to="/admin/articles" className="admin-nav-link">
                                <span className="nav-icon">📝</span>
                                文章管理
                            </NavLink>
                            <NavLink to="/admin/anime" className="admin-nav-link">
                                <span className="nav-icon">🎬</span>
                                番剧管理
                            </NavLink>
                            <NavLink to="/admin/generator" className="admin-nav-link">
                                <span className="nav-icon">🤖</span>
                                AI 生成器
                            </NavLink>
                            <NavLink to="/admin/backlinks" className="admin-nav-link">
                                <span className="nav-icon">🔗</span>
                                Backlink Outreach
                            </NavLink>
                        </div>
                    </details>

                    <details className="nav-group" open>
                        <summary className="nav-group-title">系统配置</summary>
                        <div className="nav-group-items">
                            <NavLink to="/admin/ai-settings" className="admin-nav-link">
                                <span className="nav-icon">⚙️</span>
                                AI 配置
                            </NavLink>
                            <NavLink to="/admin/system-logs" className="admin-nav-link">
                                <span className="nav-icon">📜</span>
                                系统日志
                            </NavLink>
                        </div>
                    </details>
                </nav>

                <div className="admin-sidebar-footer">
                    <NavLink to="/" className="admin-nav-link">
                        <span className="nav-icon">🌐</span>
                        返回前台
                    </NavLink>
                </div>
            </aside>

            {/* Admin Main Content */}
            <main className="admin-main">
                <header className="admin-header">
                    <h1 className="admin-page-title">管理后台</h1>
                    <div className="admin-user">
                        <span className="user-avatar">👤</span>
                        <span className="user-name">管理员</span>
                    </div>
                </header>

                <div className="admin-content">
                    <Outlet />
                </div>
            </main>
        </div>
    )
}

export default AdminLayout
