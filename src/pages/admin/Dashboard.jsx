import './Dashboard.css'

import { useState, useEffect } from 'react'
import { API_BASE } from '../../config'
import './Dashboard.css'

function AdminDashboard() {
    const [stats, setStats] = useState(null)
    const [loading, setLoading] = useState(true)
    const [cleaning, setCleaning] = useState(false)
    const [cleanupResult, setCleanupResult] = useState(null)

    useEffect(() => {
        const token = localStorage.getItem('admin_token')
        fetch(`${API_BASE}/api/stats`, {
            headers: { 'Authorization': `Bearer ${token}` }
        })
        .then(res => res.json())
        .then(data => {
            if (data.success) {
                setStats(data.stats)
            }
        })
        .catch(err => console.error("Failed to fetch dashboard stats", err))
        .finally(() => setLoading(false))
    }, [])

    if (loading) return <div className="dashboard"><h2>Loading...</h2></div>
    if (!stats) return <div className="dashboard"><h2>Failed to load stats</h2></div>

    return (
        <div className="dashboard">
            <h2 className="dashboard-title">仪表盘概览</h2>

            {/* Stats Cards */}
            <div className="stats-grid">
                <div className="stat-card">
                    <div className="stat-icon">📄</div>
                    <div className="stat-info">
                        <span className="stat-value">{stats.totalArticles || 0}</span>
                        <span className="stat-label">总文章数</span>
                    </div>
                </div>

                <div className="stat-card">
                    <div className="stat-icon">✅</div>
                    <div className="stat-info">
                        <span className="stat-value">{stats.publishedArticles || 0}</span>
                        <span className="stat-label">已发布</span>
                    </div>
                </div>

                <div className="stat-card">
                    <div className="stat-icon">📝</div>
                    <div className="stat-info">
                        <span className="stat-value">{stats.draftArticles || 0}</span>
                        <span className="stat-label">草稿</span>
                    </div>
                </div>

                <div className="stat-card highlight">
                    <div className="stat-icon">👁️</div>
                    <div className="stat-info">
                        <span className="stat-value">{(stats.totalViews || 0).toLocaleString()}</span>
                        <span className="stat-label">总浏览量</span>
                    </div>
                </div>

                <div className="stat-card">
                    <div className="stat-icon">📈</div>
                    <div className="stat-info">
                        <span className="stat-value">{(stats.todayViews || 0).toLocaleString()}</span>
                        <span className="stat-label">今日浏览</span>
                    </div>
                </div>
            </div>

            {/* Quick Actions */}
            <div className="dashboard-section">
                <h3>快捷操作</h3>
                <div className="quick-actions">
                    <a href="/admin/generator" className="action-card">
                        <span className="action-icon">🤖</span>
                        <span className="action-text">AI 生成新文章</span>
                    </a>
                    <a href="/admin/content" className="action-card">
                        <span className="action-icon">📋</span>
                        <span className="action-text">管理内容</span>
                    </a>
                    <a href="/admin/analytics" className="action-card">
                        <span className="action-icon">📊</span>
                        <span className="action-text">查看数据</span>
                    </a>
                </div>
            </div>

            {/* Recent Activity */}
            <div className="dashboard-section">
                <h3>最近动态</h3>
                <ul className="activity-list">
                    <li className="activity-item">
                        <span className="activity-icon">✨</span>
                        <span className="activity-text">最热页面：{stats.topPages && stats.topPages.length > 0 ? stats.topPages[0].page : '无'}</span>
                    </li>
                    <li className="activity-item">
                        <span className="activity-icon">🤖</span>
                        <span className="activity-text">当前有 {stats.draftArticles || 0} 篇草稿待发布</span>
                    </li>
                    <li className="activity-item">
                        <span className="activity-icon">📈</span>
                        <span className="activity-text">今日产生 {stats.todayViews || 0} 次浏览</span>
                    </li>
                </ul>
            </div>
            
            {/* System Maintenance */}
            <div className="dashboard-section">
                <h3>系统维护</h3>
                <div className="maintenance-card" style={{ background: 'var(--bg-secondary)', padding: '20px', borderRadius: '10px', display: 'flex', flexDirection: 'column', gap: '15px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                        <div>
                            <h4 style={{ margin: 0, marginBottom: '5px' }}>废弃图片清理</h4>
                            <p style={{ margin: 0, fontSize: '0.9rem', color: 'var(--text-secondary)' }}>
                                自动扫描并删除上传目录下未被数据库引用的旧图片（保留最近72小时内生成的文件）。
                            </p>
                        </div>
                        <button 
                            className="action-btn"
                            onClick={() => {
                                if (window.confirm('确定要扫描并清理废弃图片吗？（此操作不可恢复）')) {
                                    setCleaning(true);
                                    setCleanupResult(null);
                                    const token = localStorage.getItem('admin_token');
                                    fetch(`${API_BASE}/api/admin/system/cleanup-images`, {
                                        method: 'POST',
                                        headers: { 'Authorization': `Bearer ${token}` }
                                    })
                                    .then(res => res.json())
                                    .then(data => {
                                        if (data.success) {
                                            setCleanupResult(data.result);
                                        } else {
                                            alert("清理失败: " + data.error);
                                        }
                                    })
                                    .catch(err => alert("清理出错: " + err))
                                    .finally(() => setCleaning(false));
                                }
                            }}
                            disabled={cleaning}
                        >
                            {cleaning ? '清理中...' : '🧹 一键清理空间'}
                        </button>
                    </div>
                    {cleanupResult && (
                        <div style={{ background: '#d4edda', color: '#155724', padding: '10px', borderRadius: '5px', fontSize: '0.95rem' }}>
                            ✅ <strong>清理完成！</strong> 共删除了 {cleanupResult.deleted} 张废弃图片，释放了 {cleanupResult.freed_mb} MB 存储空间。
                        </div>
                    )}
                </div>
            </div>
        </div>
    )
}

export default AdminDashboard
