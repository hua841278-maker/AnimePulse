import { useState } from 'react'
import './Content.css'

const mockArticles = [
    { id: 1, title: '《鬼灭之刃》第四季深度评测', status: 'published', date: '2026-01-27', views: 2340 },
    { id: 2, title: '2026年春季新番完全指南', status: 'published', date: '2026-01-25', views: 1856 },
    { id: 3, title: '《海贼王》最终章进度更新', status: 'published', date: '2026-01-24', views: 1523 },
    { id: 4, title: '《咒术回战》第三季前瞻', status: 'draft', date: '2026-01-27', views: 0 },
    { id: 5, title: '2025年度最佳异世界动漫', status: 'draft', date: '2026-01-26', views: 0 }
]

function AdminContent() {
    const [articles, setArticles] = useState(mockArticles)
    const [filter, setFilter] = useState('all')

    const filteredArticles = articles.filter(a => {
        if (filter === 'all') return true
        return a.status === filter
    })

    const handlePublish = (id) => {
        setArticles(prev => prev.map(a =>
            a.id === id ? { ...a, status: 'published' } : a
        ))
    }

    const handleUnpublish = (id) => {
        setArticles(prev => prev.map(a =>
            a.id === id ? { ...a, status: 'draft' } : a
        ))
    }

    const handleDelete = (id) => {
        if (confirm('确定要删除这篇文章吗？')) {
            setArticles(prev => prev.filter(a => a.id !== id))
        }
    }

    return (
        <div className="content-manager">
            <h2 className="content-title">📝 内容管理</h2>

            {/* Filters */}
            <div className="content-filters">
                <button
                    className={`filter-btn ${filter === 'all' ? 'active' : ''}`}
                    onClick={() => setFilter('all')}
                >
                    全部 ({articles.length})
                </button>
                <button
                    className={`filter-btn ${filter === 'published' ? 'active' : ''}`}
                    onClick={() => setFilter('published')}
                >
                    已发布 ({articles.filter(a => a.status === 'published').length})
                </button>
                <button
                    className={`filter-btn ${filter === 'draft' ? 'active' : ''}`}
                    onClick={() => setFilter('draft')}
                >
                    草稿 ({articles.filter(a => a.status === 'draft').length})
                </button>
            </div>

            {/* Articles List */}
            <div className="articles-list">
                <table className="content-table">
                    <thead>
                        <tr>
                            <th>标题</th>
                            <th>状态</th>
                            <th>日期</th>
                            <th>浏览量</th>
                            <th>操作</th>
                        </tr>
                    </thead>
                    <tbody>
                        {filteredArticles.map(article => (
                            <tr key={article.id}>
                                <td className="article-title-cell">
                                    <a href={`/en/post/mock-${article.id}`}>{article.title}</a>
                                </td>
                                <td>
                                    <span className={`status-badge ${article.status}`}>
                                        {article.status === 'published' ? '已发布' : '草稿'}
                                    </span>
                                </td>
                                <td className="date-cell">{article.date}</td>
                                <td className="views-cell">{article.views.toLocaleString()}</td>
                                <td className="actions-cell">
                                    {article.status === 'draft' ? (
                                        <button
                                            className="action-btn publish"
                                            onClick={() => handlePublish(article.id)}
                                        >
                                            发布
                                        </button>
                                    ) : (
                                        <button
                                            className="action-btn unpublish"
                                            onClick={() => handleUnpublish(article.id)}
                                        >
                                            下架
                                        </button>
                                    )}
                                    <button className="action-btn edit">编辑</button>
                                    <button
                                        className="action-btn delete"
                                        onClick={() => handleDelete(article.id)}
                                    >
                                        删除
                                    </button>
                                </td>
                            </tr>
                        ))}
                    </tbody>
                </table>
            </div>
        </div>
    )
}

export default AdminContent
