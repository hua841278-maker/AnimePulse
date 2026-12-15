import { useState, useEffect, useCallback } from 'react'
import { useAuth } from '../../context/AuthContext'
import { API_BASE } from '../../config'
import { streamPublishJob } from './publishJobEvents'
import './Content.css'

const getCanonicalArticleUrl = (slug) => `/en/post/${encodeURIComponent(slug || '')}`
const publishLabels = { submitting: '提交中', queued: '排队中', running: '审核发布中', quality_gate: '发布检查中' }
const publishStorageKey = 'animepulse:pending-publish-jobs'

function showPublishResult(result) {
    if (result.success || result.state === 'published') {
        alert('发布成功！')
        return
    }
    const fixes = (result.quality_audit?.top_fixes || []).slice(0, 3)
    const fixText = fixes.length ? `\n\n优先修改：\n- ${fixes.join('\n- ')}` : ''
    alert(`${result.message || '文章未通过质量审核，已保留为草稿。'}${fixText}`)
}

function ManageArticles() {
    const { getAuthHeaders } = useAuth()
    const [articles, setArticles] = useState([])
    const [loading, setLoading] = useState(true)
    const [editingArticle, setEditingArticle] = useState(null)
    const [activeTab, setActiveTab] = useState('published') // 'published' or 'drafts'
    const [publishing, setPublishing] = useState({})
    const [pendingJobs, setPendingJobs] = useState(() => {
        try {
            return JSON.parse(window.sessionStorage.getItem(publishStorageKey)) || {}
        } catch {
            return {}
        }
    })

    // Fetch articles
    const fetchArticles = useCallback((showLoading = true) => {
        if (showLoading) setLoading(true)
        const endpoint = activeTab === 'published' ? '/api/admin/articles' : '/api/drafts'
        fetch(`${API_BASE}${endpoint}`, { headers: getAuthHeaders() })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    setArticles(activeTab === 'published' ? data.articles : data.drafts)
                }
            })
            .catch(err => console.error('Failed to fetch articles:', err))
            .finally(() => setLoading(false))
    }, [activeTab, getAuthHeaders])

    useEffect(() => {
        const id = window.setTimeout(() => fetchArticles(true), 0)
        return () => window.clearTimeout(id)
    }, [fetchArticles])

    useEffect(() => {
        window.sessionStorage.setItem(publishStorageKey, JSON.stringify(pendingJobs))
        const jobs = Object.entries(pendingJobs)
        if (!jobs.length) return

        const controller = new AbortController()
        const timers = new Set()
        const watch = async (slug, jobId) => {
            const url = `${API_BASE}/api/admin/publish-jobs/${encodeURIComponent(jobId)}`
            const applyResult = (result, expired = false) => {
                if (controller.signal.aborted) return false
                if (result.state === 'queued' || result.state === 'running') {
                    setPublishing(previous => ({
                        ...previous, [slug]: result.phase === 'quality_gate' ? 'quality_gate' : result.state,
                    }))
                    return false
                }
                setPendingJobs(previous => Object.fromEntries(Object.entries(previous).filter(([key]) => key !== slug)))
                setPublishing(previous => ({ ...previous, [slug]: null }))
                if (expired) alert('任务已过期，请刷新后确认文章状态。')
                else showPublishResult(result)
                fetchArticles(false)
                return true
            }
            if (await streamPublishJob(`${url}/events`, getAuthHeaders(), controller.signal, applyResult)) return
            const poll = async () => {
                if (controller.signal.aborted) return
                try {
                    const response = await fetch(url, {
                        headers: getAuthHeaders(), cache: 'no-store', signal: controller.signal,
                    })
                    if (response.ok || response.status === 404) {
                        if (applyResult(await response.json(), response.status === 404)) return
                    }
                } catch (error) {
                    if (!controller.signal.aborted) console.warn('Failed to check publication status:', error)
                }
                if (!controller.signal.aborted) {
                    const timer = window.setTimeout(() => {
                        timers.delete(timer)
                        void poll()
                    }, 2000)
                    timers.add(timer)
                }
            }
            await poll()
        }
        for (const [slug, jobId] of jobs) void watch(slug, jobId)
        return () => {
            controller.abort()
            for (const timer of timers) window.clearTimeout(timer)
        }
    }, [pendingJobs, fetchArticles, getAuthHeaders])

    const handleDelete = (slug) => {
        if (!confirm('确定要删除这篇文章吗？操作不可逆。')) return

        setArticles(prev => prev.filter(a => a.slug !== slug))

        fetch(`${API_BASE}/api/articles/${slug}`, { method: 'DELETE', headers: getAuthHeaders() })
            .then(res => res.json())
            .then(data => {
                if (!data.success) {
                    alert('删除失败')
                    fetchArticles(false)
                }
            })
            .catch(err => {
                alert('Error deleting article: ' + err)
                fetchArticles(false)
            })
    }

    const handleSave = (e) => {
        e.preventDefault()
        const isNew = !editingArticle.id // Assuming 'id' means it exists

        const url = isNew ? `${API_BASE}/api/articles` : `${API_BASE}/api/articles/${editingArticle.slug}`
        const method = isNew ? 'POST' : 'PUT'

        fetch(url, {
            method,
            headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify(editingArticle)
        })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    setEditingArticle(null)
                    fetchArticles(false)
                } else {
                    alert('保存失败')
                }
            })
            .catch(err => alert('Error saving article: ' + err))
    }

    // Edit Image Feature
    const [editImageArticle, setEditImageArticle] = useState(null)
    const [editPrompt, setEditPrompt] = useState('')
    const [editingImage, setEditingImage] = useState(false)

    const handleEditImageSubmit = (e) => {
        e.preventDefault()
        if (!editPrompt.trim()) return

        setEditingImage(true)
        fetch(`${API_BASE}/api/admin/articles/${editImageArticle.slug}/edit-cover`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify({ prompt: editPrompt })
        })
        .then(res => res.json())
        .then(data => {
            if (data.success) {
                alert('精修成功！')
                setEditImageArticle(null)
                setEditPrompt('')
                fetchArticles(false)
            } else {
                alert(data.error || '精修失败，请重试')
            }
        })
        .catch(err => alert('网络错误: ' + err))
        .finally(() => setEditingImage(false))
    }

    const handlePublishAction = async (slug) => {
        setPublishing(previous => ({ ...previous, [slug]: 'submitting' }))
        try {
            const response = await fetch(`${API_BASE}/api/publish/${encodeURIComponent(slug)}`, {
                method: 'POST', headers: getAuthHeaders(),
            })
            const result = await response.json()
            if (!response.ok) throw new Error(result.detail || '发布请求失败')

            if (response.status === 202) {
                setPendingJobs(previous => ({ ...previous, [slug]: result.job_id }))
            } else {
                showPublishResult(result)
                fetchArticles(false)
            }
        } catch (error) {
            alert(error.message)
        } finally {
            setPublishing(previous => ({ ...previous, [slug]: null }))
        }
    }

    return (
        <div className="content-manager">
            <div className="content-header">
                <h2 className="content-title">📝 文章管理</h2>
                <button
                    className="action-btn publish"
                    onClick={() => setEditingArticle({ slug: '', title: '', content: '', excerpt: '', category: '新闻', coverImage: '' })}
                >
                    + 新建文章
                </button>
            </div>

            <div style={{display:'flex', gap:'10px', marginBottom:'20px'}}>
                <button 
                    style={{padding:'8px 16px', borderRadius:'4px', background: activeTab === 'published' ? '#4f46e5' : '#e5e7eb', color: activeTab === 'published' ? 'white' : '#374151', border:'none', cursor:'pointer'}}
                    onClick={() => setActiveTab('published')}
                >已发布文章</button>
                <button 
                    style={{padding:'8px 16px', borderRadius:'4px', background: activeTab === 'drafts' ? '#4f46e5' : '#e5e7eb', color: activeTab === 'drafts' ? 'white' : '#374151', border:'none', cursor:'pointer'}}
                    onClick={() => setActiveTab('drafts')}
                >草稿箱</button>
            </div>

            {/* Articles List */}
            {loading ? (
                <div>加载中...</div>
            ) : (
                <div className="articles-list">
                    <table className="content-table">
                        <thead>
                            <tr>
                                <th>标题</th>
                                <th>分类</th>
                                <th>日期</th>
                                <th>操作</th>
                            </tr>
                        </thead>
                        <tbody>
                            {articles.length === 0 ? (
                                <tr><td colSpan="4" style={{textAlign:'center', padding:'20px'}}>暂无数据</td></tr>
                            ) : articles.map(article => (
                                <tr key={article.slug || article.id}>
                                    <td className="article-title-cell">
                                        <a href={getCanonicalArticleUrl(article.slug)} target="_blank" rel="noreferrer">{article.title}</a>
                                        {article.coverImage && (
                                            <div style={{display:'flex', alignItems:'center', gap:'10px', marginTop:'5px'}}>
                                                <img 
                                                    src={article.coverImage} 
                                                    alt={article.title} 
                                                    className="w-16 h-16 object-cover rounded shadow"
                                                    referrerPolicy="no-referrer"
                                                    style={{width: '60px', height: '40px', objectFit: 'cover'}}
                                                />
                                                <button className="action-btn" style={{padding:'2px 8px', fontSize:'0.8rem', background:'#e0f2fe', color:'#0284c7'}} onClick={() => { setEditImageArticle(article); setEditPrompt(''); }}>
                                                    🪄 重新精修图
                                                </button>
                                            </div>
                                        )}
                                    </td>
                                    <td><span className="tag">{article.category}</span></td>
                                    <td className="date-cell">{article.date}</td>
                                    <td className="actions-cell">
                                        {activeTab === 'drafts' && (
                                            <button className="action-btn publish" disabled={Boolean(publishing[article.slug] || pendingJobs[article.slug])} onClick={() => handlePublishAction(article.slug)} style={{marginRight:'5px'}}>{publishLabels[publishing[article.slug]] || (pendingJobs[article.slug] ? '排队中' : '发布')}</button>
                                        )}
                                        <button className="action-btn edit" onClick={() => setEditingArticle(article)}>编辑</button>
                                        <button className="action-btn delete" onClick={() => handleDelete(article.slug)}>删除</button>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            {/* Image Edit Modal */}
            {editImageArticle && (
                <div className="admin-modal-overlay">
                    <div className="admin-modal" style={{maxWidth: '500px'}}>
                        <h3>🪄 AI 精修封面 (Qwen-Image-Edit)</h3>
                        <p style={{fontSize: '0.9rem', color: '#666', marginBottom: '1rem'}}>
                            请输入指令让 AI 对原图进行修改，例如："修复脸部", "把头发变成红色"。
                        </p>
                        <div style={{marginBottom: '1rem', textAlign: 'center'}}>
                            <img src={editImageArticle.coverImage} alt="Current Cover" style={{maxWidth: '100%', maxHeight: '200px', borderRadius: '8px'}} />
                        </div>
                        <form onSubmit={handleEditImageSubmit} className="admin-form">
                            <div className="form-group">
                                <label>修改指令 (Prompt)</label>
                                <input
                                    required
                                    placeholder="例如：把背景换成赛博朋克风格"
                                    value={editPrompt}
                                    onChange={e => setEditPrompt(e.target.value)}
                                    disabled={editingImage}
                                />
                            </div>
                            <div className="modal-actions">
                                <button type="button" className="action-btn unpublish" onClick={() => setEditImageArticle(null)} disabled={editingImage}>取消</button>
                                <button type="submit" className="action-btn publish" disabled={editingImage}>
                                    {editingImage ? '🚀 正在修图(约需15秒)...' : '✨ 确定精修'}
                                </button>
                            </div>
                        </form>
                    </div>
                </div>
            )}

            {/* Edit Modal (Simple inline for now) */}
            {editingArticle && (
                <div className="admin-modal-overlay">
                    <div className="admin-modal">
                        <h3>{editingArticle.id ? '编辑文章' : '新建文章'}</h3>
                        <form onSubmit={handleSave} className="admin-form">
                            {!editingArticle.id && (
                                <div className="form-group">
                                    <label>URL Slug (英文唯一标识)</label>
                                    <input
                                        required
                                        value={editingArticle.slug || ''}
                                        onChange={e => setEditingArticle({ ...editingArticle, slug: e.target.value })}
                                    />
                                </div>
                            )}
                            <div className="form-group">
                                <label>标题 (Title)</label>
                                <input
                                    required
                                    value={editingArticle.title || ''}
                                    onChange={e => setEditingArticle({ ...editingArticle, title: e.target.value })}
                                />
                            </div>
                            <div className="form-group">
                                <label>分类 (Category)</label>
                                <select
                                    value={editingArticle.category || '新闻'}
                                    onChange={e => setEditingArticle({ ...editingArticle, category: e.target.value })}
                                >
                                    <option value="新闻">新闻 (News)</option>
                                    <option value="评测">评测 (Reviews)</option>
                                    <option value="新番速报">新番速报</option>
                                    <option value="漫画资讯">漫画资讯</option>
                                    <option value="排行榜">排行榜 (Rankings)</option>
                                    <option value="指南">指南 (Guides)</option>
                                </select>
                            </div>
                            <div className="form-group">
                                <label>封面图 URL (Cover Image)</label>
                                <input
                                    value={editingArticle.coverImage || ''}
                                    onChange={e => setEditingArticle({ ...editingArticle, coverImage: e.target.value })}
                                />
                            </div>
                            <div className="form-group">
                                <label>简介 (Excerpt)</label>
                                <textarea
                                    rows="3"
                                    value={editingArticle.excerpt || ''}
                                    onChange={e => setEditingArticle({ ...editingArticle, excerpt: e.target.value })}
                                />
                            </div>
                            <div className="form-group">
                                <label>正文内容 (Markdown/HTML)</label>
                                <textarea
                                    rows="8"
                                    required
                                    value={editingArticle.content || ''}
                                    onChange={e => setEditingArticle({ ...editingArticle, content: e.target.value })}
                                />
                            </div>
                            <div className="modal-actions">
                                <button type="button" className="action-btn unpublish" onClick={() => setEditingArticle(null)}>取消</button>
                                <button type="submit" className="action-btn publish">保存</button>
                            </div>
                        </form>
                    </div>
                </div>
            )}
        </div>
    )
}

export default ManageArticles
