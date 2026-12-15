import { useState, useEffect } from 'react'
import { useAuth } from '../../context/AuthContext'
import { API_BASE } from '../../config'
import './Content.css'

function ManageAnime() {
    const { getAuthHeaders } = useAuth()
    const [animes, setAnimes] = useState([])
    const [loading, setLoading] = useState(true)
    const [editingAnime, setEditingAnime] = useState(null)

    const fetchAnimes = () => {
        fetch(`${API_BASE}/api/anime`)
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    setAnimes(data.anime)
                }
            })
            .catch(err => console.error('Failed to fetch animes:', err))
            .finally(() => setLoading(false))
    }

    useEffect(() => {
        fetchAnimes()
    }, [])

    const handleDelete = (id, title) => {
        if (!confirm(`确定要删除番剧《${title}》吗？`)) return

        fetch(`${API_BASE}/api/anime/${id}`, { method: 'DELETE', headers: getAuthHeaders() })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    setLoading(true)
                    fetchAnimes()
                } else {
                    alert('删除失败')
                }
            })
            .catch(err => alert('Error deleting anime: ' + err))
    }

    const handleSave = (e) => {
        e.preventDefault()
        const isNew = !editingAnime.id

        // Use mal_id as the ID for endpoint if it exists
        const endpointId = editingAnime.mal_id || editingAnime.id
        const url = isNew ? `${API_BASE}/api/anime` : `${API_BASE}/api/anime/${endpointId}`
        const method = isNew ? 'POST' : 'PUT'

        fetch(url, {
            method,
            headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify(editingAnime)
        })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    setEditingAnime(null)
                    setLoading(true)
                    fetchAnimes()
                } else {
                    alert('保存失败')
                }
            })
            .catch(err => alert('Error saving anime: ' + err))
    }

    return (
        <div className="content-manager">
            <div className="content-header">
                <h2 className="content-title">🎬 番剧管理</h2>
                <button
                    className="action-btn publish"
                    onClick={() => setEditingAnime({ title: '', synopsis: '', type: 'TV', status: 'Finished Airing', score: 0, episodes: 12, cover_image: '' })}
                >
                    + 新建番剧
                </button>
            </div>

            {loading ? (
                <div>加载中...</div>
            ) : (
                <div className="articles-list">
                    <table className="content-table">
                        <thead>
                            <tr>
                                <th>标题</th>
                                <th>类型</th>
                                <th>状态</th>
                                <th>评分</th>
                                <th>操作</th>
                            </tr>
                        </thead>
                        <tbody>
                            {animes.map(anime => (
                                <tr key={anime.mal_id || anime.id}>
                                    <td className="article-title-cell">
                                        <strong>{anime.title}</strong>
                                    </td>
                                    <td><span className="tag">{anime.type}</span></td>
                                    <td><span className={`status-badge ${anime.status === 'Currently Airing' ? 'published' : 'draft'}`}>{anime.status}</span></td>
                                    <td>⭐ {anime.score}</td>
                                    <td className="actions-cell">
                                        <button className="action-btn edit" onClick={() => setEditingAnime(anime)}>编辑</button>
                                        <button className="action-btn delete" onClick={() => handleDelete(anime.mal_id || anime.id, anime.title)}>删除</button>
                                    </td>
                                </tr>
                            ))}
                        </tbody>
                    </table>
                </div>
            )}

            {editingAnime && (
                <div className="admin-modal-overlay">
                    <div className="admin-modal">
                        <h3>{editingAnime.id ? '编辑番剧' : '全部手动新建番剧'}</h3>
                        <form onSubmit={handleSave} className="admin-form">
                            <div className="form-group grid-2">
                                <div>
                                    <label>MAL ID (如果从外部导入)</label>
                                    <input
                                        type="number"
                                        value={editingAnime.mal_id || ''}
                                        onChange={e => setEditingAnime({ ...editingAnime, mal_id: parseInt(e.target.value) || 0 })}
                                    />
                                </div>
                                <div>
                                    <label>标题 (Title)</label>
                                    <input
                                        required
                                        value={editingAnime.title || ''}
                                        onChange={e => setEditingAnime({ ...editingAnime, title: e.target.value })}
                                    />
                                </div>
                            </div>

                            <div className="form-group grid-3">
                                <div>
                                    <label>类型 (Type)</label>
                                    <select
                                        value={editingAnime.type || 'TV'}
                                        onChange={e => setEditingAnime({ ...editingAnime, type: e.target.value })}
                                    >
                                        <option value="TV">TV 版</option>
                                        <option value="Movie">剧场版</option>
                                        <option value="OVA">OVA</option>
                                    </select>
                                </div>
                                <div>
                                    <label>状态 (Status)</label>
                                    <select
                                        value={editingAnime.status || 'Finished Airing'}
                                        onChange={e => setEditingAnime({ ...editingAnime, status: e.target.value })}
                                    >
                                        <option value="Finished Airing">已完结</option>
                                        <option value="Currently Airing">连载中</option>
                                        <option value="Not yet aired">未开播</option>
                                    </select>
                                </div>
                                <div>
                                    <label>评分 (Score)</label>
                                    <input
                                        type="number" step="0.01" max="10"
                                        value={editingAnime.score || 0}
                                        onChange={e => setEditingAnime({ ...editingAnime, score: parseFloat(e.target.value) || 0 })}
                                    />
                                </div>
                            </div>

                            <div className="form-group grid-2">
                                <div>
                                    <label>总集数 (Episodes)</label>
                                    <input
                                        type="number"
                                        value={editingAnime.episodes || ''}
                                        onChange={e => setEditingAnime({ ...editingAnime, episodes: parseInt(e.target.value) || 0 })}
                                    />
                                </div>
                                <div>
                                    <label>封面 URL (Cover)</label>
                                    <input
                                        value={editingAnime.cover_image || ''}
                                        onChange={e => setEditingAnime({ ...editingAnime, cover_image: e.target.value })}
                                    />
                                </div>
                            </div>

                            <div className="form-group">
                                <label>预告片 YouTube URL (Trailer)</label>
                                <input
                                    value={editingAnime.trailer_url || ''}
                                    onChange={e => setEditingAnime({ ...editingAnime, trailer_url: e.target.value })}
                                />
                            </div>

                            <div className="form-group">
                                <label>剧情简介 (Synopsis)</label>
                                <textarea
                                    rows="4"
                                    value={editingAnime.synopsis || ''}
                                    onChange={e => setEditingAnime({ ...editingAnime, synopsis: e.target.value })}
                                />
                            </div>

                            <div className="modal-actions">
                                <button type="button" className="action-btn unpublish" onClick={() => setEditingAnime(null)}>取消</button>
                                <button type="submit" className="action-btn publish">保存</button>
                            </div>
                        </form>
                    </div>
                </div>
            )}
        </div>
    )
}

export default ManageAnime
