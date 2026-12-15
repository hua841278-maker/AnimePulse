import { useCallback, useEffect, useMemo, useState } from 'react'
import { API_BASE } from '../../config'
import './BacklinkOps.css'

const DEFAULT_PLATFORMS = []

function authHeaders() {
  const token = localStorage.getItem('admin_token')
  return {
    Authorization: `Bearer ${token}`,
    'Content-Type': 'application/json',
  }
}

function statusLabel(status) {
  const labels = {
    draft: '草稿',
    ready: '待发布',
    approved: '已审批',
    publishing: '发布中',
    partial: '部分完成',
    published: '已发布',
    failed: '失败',
    skipped: '已跳过',
    dry_run: '模拟发布',
    queued: '已入队',
  }
  return labels[status] || status
}

function buildEmptyDrafts(platforms = []) {
  return Object.fromEntries(
    platforms.map((platform) => [
      platform.id,
      Object.fromEntries((platform.fields || []).map((field) => [field.name, ''])),
    ]),
  )
}

function BacklinkOps() {
  const [config, setConfig] = useState(null)
  const [configDrafts, setConfigDrafts] = useState({})
  const [candidates, setCandidates] = useState([])
  const [campaigns, setCampaigns] = useState([])
  const [selectedArticle, setSelectedArticle] = useState(null)
  const [selectedPlatforms, setSelectedPlatforms] = useState(DEFAULT_PLATFORMS)
  const [activeCampaign, setActiveCampaign] = useState(null)
  const [loading, setLoading] = useState(true)
  const [generating, setGenerating] = useState(false)
  const [publishing, setPublishing] = useState(false)
  const [savingPlatform, setSavingPlatform] = useState('')
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const [copied, setCopied] = useState('')

  const refreshConfig = useCallback(async () => {
    const res = await fetch(`${API_BASE}/api/admin/backlinks/config`, { headers: authHeaders() })
    const data = await res.json()
    setConfig(data)
    setConfigDrafts((current) => ({ ...buildEmptyDrafts(data.platforms || []), ...current }))
    return data
  }, [])

  useEffect(() => {
    let mounted = true
    async function loadData() {
      setLoading(true)
      setError('')
      try {
        const [configRes, candidatesRes, campaignsRes] = await Promise.all([
          fetch(`${API_BASE}/api/admin/backlinks/config`, { headers: authHeaders() }),
          fetch(`${API_BASE}/api/admin/backlinks/candidates?limit=30&lang=zh`, { headers: authHeaders() }),
          fetch(`${API_BASE}/api/admin/backlinks/campaigns`, { headers: authHeaders() }),
        ])
        const [configData, candidateData, campaignData] = await Promise.all([
          configRes.json(),
          candidatesRes.json(),
          campaignsRes.json(),
        ])
        if (!mounted) return
        setConfig(configData)
        setConfigDrafts(buildEmptyDrafts(configData.platforms || []))
        setCandidates(candidateData.candidates || [])
        setCampaigns(campaignData.campaigns || [])
        setSelectedArticle((candidateData.candidates || [])[0] || null)
      } catch (err) {
        if (mounted) setError(`加载外链数据失败：${err.message}`)
      } finally {
        if (mounted) setLoading(false)
      }
    }
    loadData()
    return () => {
      mounted = false
    }
  }, [])

  const platformMap = useMemo(() => {
    const map = new Map()
    for (const platform of config?.platforms || []) {
      map.set(platform.id, platform)
    }
    return map
  }, [config])

  function togglePlatform(platformId) {
    setSelectedPlatforms((current) => (
      current.includes(platformId)
        ? current.filter((id) => id !== platformId)
        : [...current, platformId]
    ))
  }

  function handleConfigChange(platformId, key, value) {
    setConfigDrafts((current) => ({
      ...current,
      [platformId]: {
        ...(current[platformId] || {}),
        [key]: value,
      },
    }))
  }

  async function savePlatformConfig(platformId) {
    setSavingPlatform(platformId)
    setError('')
    setNotice('')
    try {
      const res = await fetch(`${API_BASE}/api/admin/backlinks/config`, {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({
          platform: platformId,
          values: configDrafts[platformId] || {},
        }),
      })
      const data = await res.json()
      if (!res.ok || !data.success) {
        throw new Error(data.detail || data.error || '保存失败')
      }
      setConfig((current) => ({
        ...current,
        platforms: (current?.platforms || []).map((platform) => (
          platform.id === platformId ? data.platform : platform
        )),
      }))
      setConfigDrafts((current) => ({
        ...current,
        [platformId]: Object.fromEntries((data.platform.fields || []).map((field) => [field.name, ''])),
      }))
      setNotice(`${data.platform.name} 配置已保存，密钥不会在后台回显。`)
      await refreshConfig()
    } catch (err) {
      setError(`保存平台配置失败：${err.message}`)
    } finally {
      setSavingPlatform('')
    }
  }

  async function generateCampaign() {
    if (!selectedArticle || selectedPlatforms.length === 0) return null
    setGenerating(true)
    setError('')
    setNotice('')
    setCopied('')
    try {
      const res = await fetch(`${API_BASE}/api/admin/backlinks/generate`, {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({
          article: selectedArticle,
          platforms: selectedPlatforms,
        }),
      })
      const data = await res.json()
      if (!data.success) {
        throw new Error(data.detail || data.error || '生成失败')
      }
      setActiveCampaign(data.campaign)
      setCampaigns((items) => [data.campaign, ...items])
      return data.campaign
    } catch (err) {
      setError(`生成外链草稿失败：${err.message}`)
      return null
    } finally {
      setGenerating(false)
    }
  }

  async function updateStatus(campaign, status) {
    try {
      const res = await fetch(`${API_BASE}/api/admin/backlinks/campaigns/${campaign.id}/status`, {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ status }),
      })
      const data = await res.json()
      if (!data.success) throw new Error(data.detail || '状态更新失败')
      setCampaigns((items) => items.map((item) => (item.id === campaign.id ? data.campaign : item)))
      if (activeCampaign?.id === campaign.id) setActiveCampaign(data.campaign)
    } catch (err) {
      setError(`更新状态失败：${err.message}`)
    }
  }

  async function publishCampaign(campaign = activeCampaign) {
    if (!campaign) return
    if (!config?.publishEnabled || campaign.status !== 'approved') {
      setError('外部发布未开启，或当前草稿尚未标记为已审批。')
      return
    }
    setPublishing(true)
    setError('')
    setNotice('')
    setCopied('')
    try {
      const res = await fetch(`${API_BASE}/api/admin/backlinks/campaigns/${campaign.id}/publish`, {
        method: 'POST',
        headers: authHeaders(),
        body: JSON.stringify({ platforms: selectedPlatforms }),
      })
      const data = await res.json()
      if (!data.campaign) throw new Error(data.detail || data.error || '发布失败')
      setActiveCampaign(data.campaign)
      setCampaigns((items) => items.map((item) => (item.id === campaign.id ? data.campaign : item)))
    } catch (err) {
      setError(`自动发布失败：${err.message}`)
    } finally {
      setPublishing(false)
    }
  }

  async function copyDraft(platformId, draft) {
    const text = `${draft.title}\n\n${draft.body}`
    await navigator.clipboard.writeText(text)
    setCopied(platformId)
  }

  if (loading) {
    return (
      <div className="backlink-ops">
        <h2>中文外链工作台</h2>
        <p>正在加载外链候选和发布队列...</p>
      </div>
    )
  }

  return (
    <div className="backlink-ops">
      <div className="backlink-hero">
        <div>
          <p className="backlink-kicker">SEO 外链运营</p>
          <h2>中文外链工作台</h2>
          <p>
            为精选动漫资讯生成中文外链文案，并自动发布到已配置 API 的平台。缺少账号的平台会清楚标记为跳过，后续补全配置即可接入。
          </p>
        </div>
        <div className="hero-actions">
          <button className="secondary-action" onClick={generateCampaign} disabled={!selectedArticle || generating || publishing}>
            {generating ? '生成中...' : '只生成草稿'}
          </button>
        </div>
      </div>

      {error && <div className="backlink-alert">{error}</div>}
      {notice && <div className="backlink-notice">{notice}</div>}

      <section className="backlink-section">
        <div className="section-heading">
          <h3>平台配置</h3>
          <span>{config?.platforms?.filter((item) => item.configured).length || 0} 个已配置</span>
        </div>
        <div className="platform-grid">
          {(config?.platforms || []).map((platform) => (
            <div
              key={platform.id}
              className={`platform-card ${selectedPlatforms.includes(platform.id) ? 'selected' : ''}`}
              role="button"
              tabIndex={0}
              onClick={() => togglePlatform(platform.id)}
              onKeyDown={(event) => {
                if (event.key === 'Enter' || event.key === ' ') togglePlatform(platform.id)
              }}
            >
              <span className="platform-name">{platform.name}</span>
              <span className={`platform-status ${platform.configured ? 'ok' : 'missing'}`}>
                {platform.configured ? '可自动发布' : platform.mode === 'draft_only' ? '仅草稿' : '待配置 API'}
              </span>
              <span className="platform-mode">{platform.mode.replaceAll('_', ' ')}</span>
              {platform.missing?.length > 0 && (
                <span className="platform-missing">{platform.missing.slice(0, 2).join(', ')}</span>
              )}

              <div className="platform-fields" onClick={(event) => event.stopPropagation()}>
                {(platform.fields || []).map((field) => (
                  <label className="platform-field" key={field.name}>
                    <span>{field.name}{field.required ? '（必填）' : '（可选）'}</span>
                    <input
                      type="password"
                      value={configDrafts[platform.id]?.[field.name] || ''}
                      placeholder={field.configured ? '已配置，留空则不修改' : `请输入 ${field.name}`}
                      onChange={(event) => handleConfigChange(platform.id, field.name, event.target.value)}
                    />
                  </label>
                ))}
                {platform.fields?.length > 0 && (
                  <button
                    type="button"
                    className="platform-save"
                    disabled={savingPlatform === platform.id}
                    onClick={() => savePlatformConfig(platform.id)}
                  >
                    {savingPlatform === platform.id ? '保存中...' : '保存配置'}
                  </button>
                )}
              </div>
            </div>
          ))}
        </div>
      </section>

      <div className="backlink-grid">
        <section className="backlink-section">
          <div className="section-heading">
            <h3>文章候选</h3>
            <span>{candidates.length} 篇已排序</span>
          </div>
          <div className="candidate-list">
            {candidates.map((article) => (
              <button
                key={article.slug}
                type="button"
                className={`candidate-row ${selectedArticle?.slug === article.slug ? 'selected' : ''}`}
                onClick={() => setSelectedArticle(article)}
              >
                <span className="candidate-title">{article.title}</span>
                <span className="candidate-meta">{article.category} · 分数 {article.score}</span>
              </button>
            ))}
          </div>
        </section>

        <section className="backlink-section">
          <div className="section-heading">
            <h3>中文文案与发布结果</h3>
            <span>{activeCampaign ? statusLabel(activeCampaign.status) : '暂无活动草稿'}</span>
          </div>
          {!activeCampaign && (
            <div className="empty-state">选择一篇文章，然后生成中文外链草稿。</div>
          )}
          {activeCampaign && (
            <div className="draft-stack">
              {Object.entries(activeCampaign.drafts || {}).map(([platformId, draft]) => {
                const platform = platformMap.get(platformId)
                const publishResult = activeCampaign.publish_results?.[platformId]
                return (
                  <article className="draft-card" key={platformId}>
                    <header>
                      <div>
                        <strong>{platform?.name || platformId}</strong>
                        <span>{platform?.mode?.replaceAll('_', ' ')}</span>
                      </div>
                      <button type="button" onClick={() => copyDraft(platformId, draft)}>
                        {copied === platformId ? '已复制' : '复制'}
                      </button>
                    </header>
                    <h4>{draft.title}</h4>
                    <pre>{draft.body}</pre>
                    {publishResult && (
                      <div className={`publish-result ${publishResult.status}`}>
                        <strong>{statusLabel(publishResult.status)}</strong>
                        <span>{publishResult.message || publishResult.reason}</span>
                      </div>
                    )}
                  </article>
                )
              })}
              <div className="status-actions">
                 <button
                   type="button"
                   className="primary-action compact"
                   onClick={() => publishCampaign(activeCampaign)}
                   disabled={publishing || !config?.publishEnabled || activeCampaign.status !== 'approved'}
                 >
                   {publishing ? '自动发布中...' : '自动发布当前草稿'}
                 </button>
                 {['ready', 'approved', 'published', 'failed', 'skipped'].map((status) => (
                  <button key={status} type="button" onClick={() => updateStatus(activeCampaign, status)}>
                    标记为{statusLabel(status)}
                  </button>
                ))}
              </div>
            </div>
          )}
        </section>
      </div>

      <section className="backlink-section">
        <div className="section-heading">
          <h3>发布历史</h3>
          <span>{campaigns.length} 条记录</span>
        </div>
        <div className="campaign-table">
          {campaigns.slice(0, 12).map((campaign) => (
            <button key={campaign.id} type="button" className="campaign-row" onClick={() => setActiveCampaign(campaign)}>
              <span>{campaign.article?.title}</span>
              <span>{statusLabel(campaign.status)}</span>
              <span>{new Date(campaign.created_at).toLocaleString()}</span>
            </button>
          ))}
          {campaigns.length === 0 && <div className="empty-state">还没有外链草稿。</div>}
        </div>
      </section>
    </div>
  )
}

export default BacklinkOps
