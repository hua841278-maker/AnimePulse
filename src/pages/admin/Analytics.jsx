import { useState, useEffect } from 'react'
import { API_BASE } from '../../config'
import {
  LineChart, Line, BarChart, Bar, XAxis, YAxis, CartesianGrid,
  Tooltip as RechartsTooltip, ResponsiveContainer, PieChart, Pie, Cell, Legend
} from 'recharts'
import './Analytics.css'

const COLORS = ['#4285f4', '#22d3ee', '#ff6b35', '#7c3aed', '#10b981', '#f59e0b', '#ec4899', '#14b8a6']

// 国家旗帜 emoji 映射
const countryFlag = (country) => {
  const map = {
    'China': '🇨🇳', 'Japan': '🇯🇵', 'United States': '🇺🇸', 'South Korea': '🇰🇷',
    'Taiwan': '🇹🇼', 'Hong Kong': '🇭🇰', 'United Kingdom': '🇬🇧', 'Canada': '🇨🇦',
    'Australia': '🇦🇺', 'Germany': '🇩🇪', 'France': '🇫🇷', 'Singapore': '🇸🇬',
    'Malaysia': '🇲🇾', 'Thailand': '🇹🇭', 'Vietnam': '🇻🇳', 'Indonesia': '🇮🇩',
  }
  return map[country] || '🌐'
}

// 健康度徽章
const HealthBadge = ({ value, thresholds, labels }) => {
  let level = 'good', emoji = '✅'
  if (value >= thresholds[1]) { level = 'danger'; emoji = '🔴' }
  else if (value >= thresholds[0]) { level = 'warn'; emoji = '🟡' }
  return (
    <span className={`health-badge health-${level}`}>
      {emoji} {labels ? labels[level] : value}
    </span>
  )
}

// KPI 小卡片
const KpiCard = ({ icon, value, label, sub, color }) => (
  <div className="kpi-card">
    <span className="kpi-icon">{icon}</span>
    <div className="kpi-body">
      <span className="kpi-value" style={color ? { color } : {}}>{value}</span>
      <span className="kpi-label">{label}</span>
      {sub && <span className="kpi-sub">{sub}</span>}
    </div>
  </div>
)

// 分节标题
const SectionTitle = ({ icon, title }) => (
  <div className="analytics-section-title">
    <span className="section-icon">{icon}</span>
    <h3>{title}</h3>
    <div className="section-divider" />
  </div>
)

function AdminAnalytics() {
  const [stats, setStats] = useState(null)
  const [ext, setExt] = useState(null)
  const [loading, setLoading] = useState(true)

  useEffect(() => {
    const token = localStorage.getItem('admin_token')
    const headers = { 'Authorization': `Bearer ${token}` }

    Promise.all([
      fetch(`${API_BASE}/api/stats`, { headers }).then(r => r.json()),
      fetch(`${API_BASE}/api/admin/stats/extended`, { headers }).then(r => r.json()),
    ])
      .then(([s, e]) => {
        if (s.success) setStats(s.stats)
        if (e.success) setExt(e.data)
      })
      .catch(err => console.error('Analytics fetch failed', err))
      .finally(() => setLoading(false))
  }, [])

  if (loading) return (
    <div className="analytics">
      <div className="analytics-loading">
        <div className="loading-spinner" />
        <p>正在加载数据看板...</p>
      </div>
    </div>
  )

  if (!stats) return <div className="analytics"><h2>加载失败，请刷新重试</h2></div>

  const { todayViews, uniqueVisitors, topPages, trafficSources, dailyViews } = stats

  return (
    <div className="analytics">
      <h2 className="analytics-title">📊 实时数据分析看板</h2>

      {/* ── 概览 KPI ────────────────────────────────── */}
      <div className="analytics-overview">
        <div className="overview-card">
          <span className="overview-icon">👁️</span>
          <div className="overview-info">
            <span className="overview-value">{todayViews.toLocaleString()}</span>
            <span className="overview-label">今日总浏览量</span>
          </div>
        </div>
        <div className="overview-card">
          <span className="overview-icon">👤</span>
          <div className="overview-info">
            <span className="overview-value">{uniqueVisitors.toLocaleString()}</span>
            <span className="overview-label">总独立访客</span>
          </div>
        </div>
        <div className="overview-card">
          <span className="overview-icon">🔥</span>
          <div className="overview-info">
            <span className="overview-value">{topPages.length > 0 ? topPages[0].views : 0}</span>
            <span className="overview-label">最高单篇浏览</span>
          </div>
        </div>
        {ext && (
          <>
            <div className="overview-card">
              <span className="overview-icon">❤️</span>
              <div className="overview-info">
                <span className="overview-value">{ext.totalLikes.toLocaleString()}</span>
                <span className="overview-label">总点赞数</span>
              </div>
            </div>
            <div className="overview-card">
              <span className="overview-icon">📧</span>
              <div className="overview-info">
                <span className="overview-value">{ext.totalSubscribers.toLocaleString()}</span>
                <span className="overview-label">邮件订阅总数</span>
              </div>
            </div>
          </>
        )}
      </div>

      {/* ── 流量趋势 & 来源 ────────────────────────── */}
      <div className="analytics-grid">
        <div className="analytics-card">
          <h3>📈 30天流量趋势</h3>
          <div style={{ height: '280px' }}>
            <ResponsiveContainer>
              <LineChart data={dailyViews} margin={{ top: 10, right: 30, left: 0, bottom: 0 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                <XAxis dataKey="date" stroke="#94a3b8" tick={{ fontSize: 11 }} />
                <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} />
                <RechartsTooltip contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }} itemStyle={{ color: '#22d3ee' }} />
                <Line type="monotone" dataKey="views" stroke="#22d3ee" strokeWidth={3} dot={{ r: 3 }} activeDot={{ r: 6 }} />
              </LineChart>
            </ResponsiveContainer>
          </div>
        </div>

        <div className="analytics-card">
          <h3>🌐 流量来源占比</h3>
          <div style={{ height: '280px' }}>
            {trafficSources && trafficSources.length > 0 ? (
              <ResponsiveContainer>
                <PieChart>
                  <Pie data={trafficSources} cx="50%" cy="50%" innerRadius={60} outerRadius={90}
                    paddingAngle={4} dataKey="count" nameKey="source"
                    label={({ source, percent }) => `${source} ${(percent * 100).toFixed(0)}%`}
                    labelLine={false}>
                    {trafficSources.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
                  </Pie>
                  <RechartsTooltip contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }} />
                </PieChart>
              </ResponsiveContainer>
            ) : <p className="no-data">暂无来源数据</p>}
          </div>
        </div>
      </div>

      {/* ── 热门文章 ────────────────────────────────── */}
      <div className="analytics-card" style={{ marginBottom: '2rem' }}>
        <h3>🔥 热门文章排行</h3>
        <table className="top-articles-table">
          <thead>
            <tr><th>#</th><th>文章标题</th><th>总浏览量</th></tr>
          </thead>
          <tbody>
            {topPages.map((p, i) => (
              <tr key={i}>
                <td className="rank-cell">{i + 1}</td>
                <td className="title-cell"><a href={p.page} target="_blank" rel="noreferrer" style={{ color: 'inherit' }}>{p.page}</a></td>
                <td className="views-cell" style={{ color: '#fbbf24', fontWeight: 'bold' }}>{p.views.toLocaleString()}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      {/* ══ 扩展数据（需要后端 extended API）══════════════ */}
      {ext && (
        <>
          {/* ── 内容效率 & 互动深度 ──────────────────── */}
          <SectionTitle icon="📄" title="内容效率 & 互动深度" />
          <div className="kpi-row">
            <KpiCard icon="📅" value={ext.todayPublished} label="今日新发" color="#22d3ee" />
            <KpiCard icon="🗓️" value={ext.weekPublished} label="本周新发" color="#4285f4" />
            <KpiCard icon="⏱️" value={`${ext.avgReadTime} 分钟`} label="平均阅读时长" />
            <KpiCard icon="❤️" value={ext.totalLikes.toLocaleString()} label="总点赞数" color="#ec4899" />
            <KpiCard icon="💬" value={ext.totalComments.toLocaleString()} label="总评论数" color="#f59e0b" />
          </div>

          <div className="analytics-grid" style={{ marginBottom: '2rem' }}>
            <div className="analytics-card">
              <h3>🏆 点赞最高 Top 5</h3>
              <table className="top-articles-table">
                <thead><tr><th>#</th><th>文章</th><th>❤️ 点赞</th></tr></thead>
                <tbody>
                  {ext.topLikedArticles.map((a, i) => (
                    <tr key={i}>
                      <td className="rank-cell">{i + 1}</td>
                      <td className="title-cell" style={{ fontSize: '0.88rem' }}>{a.title?.slice(0, 40)}...</td>
                      <td style={{ color: '#ec4899', fontWeight: 'bold' }}>{a.likes}</td>
                    </tr>
                  ))}
                  {ext.topLikedArticles.length === 0 && (
                    <tr><td colSpan={3} className="no-data">暂无点赞数据</td></tr>
                  )}
                </tbody>
              </table>
            </div>

            <div className="analytics-card">
              <h3>🗂️ 分类占比</h3>
              <div style={{ height: '260px' }}>
                {ext.categoryBreakdown.length > 0 ? (
                  <ResponsiveContainer>
                    <PieChart>
                      <Pie data={ext.categoryBreakdown} cx="50%" cy="50%" innerRadius={50} outerRadius={85}
                        paddingAngle={4} dataKey="count" nameKey="category">
                        {ext.categoryBreakdown.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
                      </Pie>
                      <Legend formatter={(v) => <span style={{ color: '#94a3b8', fontSize: '0.8rem' }}>{v}</span>} />
                      <RechartsTooltip contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }} />
                    </PieChart>
                  </ResponsiveContainer>
                ) : <p className="no-data">暂无分类数据</p>}
              </div>
            </div>
          </div>

          {/* ── AI 成本看板 ──────────────────────────── */}
          <SectionTitle icon="🤖" title="AI 成本看板" />
          <div className="kpi-row" style={{ marginBottom: '1rem' }}>
            <KpiCard icon="🔢" value={(ext.monthTokens || 0).toLocaleString()} label="本月 Token 总量" color="#7c3aed" />
            <KpiCard icon="📊" value={(ext.avgTokensPerArticle || 0).toLocaleString()} label="平均每篇 Token" />
            <KpiCard icon="🧾" value={ext.tokenByModel.length} label="使用模型数" />
          </div>

          <div className="analytics-card" style={{ marginBottom: '2rem' }}>
            <h3>🤖 各模型 Token 消耗（本月）</h3>
            <div style={{ height: '260px' }}>
              {ext.tokenByModel.length > 0 ? (
                <ResponsiveContainer>
                  <BarChart data={ext.tokenByModel} margin={{ top: 10, right: 20, left: 0, bottom: 60 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                    <XAxis dataKey="model" stroke="#94a3b8" tick={{ fontSize: 10 }} angle={-30} textAnchor="end" interval={0} />
                    <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} />
                    <RechartsTooltip
                      contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }}
                      formatter={(v, n) => [v.toLocaleString(), n === 'tokens' ? 'Tokens' : '调用次数']}
                    />
                    <Bar dataKey="tokens" fill="#7c3aed" radius={[4, 4, 0, 0]} name="tokens" />
                  </BarChart>
                </ResponsiveContainer>
              ) : <p className="no-data">本月暂无 AI 调用记录</p>}
            </div>
          </div>

          {/* ── 订阅增长 & 爬虫效率 ─────────────────── */}
          <SectionTitle icon="📧" title="订阅增长 & 爬虫效率" />
          <div className="analytics-grid" style={{ marginBottom: '2rem' }}>
            <div className="analytics-card">
              <h3>📧 近30天新增订阅趋势</h3>
              <div className="kpi-row" style={{ marginBottom: '1rem', padding: 0 }}>
                <KpiCard icon="👥" value={ext.totalSubscribers} label="总订阅数" color="#10b981" />
              </div>
              <div style={{ height: '200px' }}>
                {ext.newSubscribersLast30.length > 0 ? (
                  <ResponsiveContainer>
                    <LineChart data={ext.newSubscribersLast30} margin={{ top: 5, right: 20, left: 0, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                      <XAxis dataKey="date" stroke="#94a3b8" tick={{ fontSize: 10 }} />
                      <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} allowDecimals={false} />
                      <RechartsTooltip contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }} itemStyle={{ color: '#10b981' }} />
                      <Line type="monotone" dataKey="count" stroke="#10b981" strokeWidth={2} dot={{ r: 3 }} />
                    </LineChart>
                  </ResponsiveContainer>
                ) : <p className="no-data">近30天暂无新增订阅</p>}
              </div>
            </div>

            <div className="analytics-card">
              <h3>🕷️ 爬虫管道状态</h3>
              <div className="kpi-row" style={{ flexWrap: 'wrap', gap: '0.75rem', padding: 0, marginBottom: '1.2rem' }}>
                <KpiCard icon="📥" value={ext.scrapedTotal} label="总爬取" />
                <KpiCard icon="✅" value={ext.scrapedProcessed} label="已处理" color="#10b981" />
                <KpiCard icon="⏳" value={ext.scrapedPending} label="待处理"
                  color={ext.scrapedPending > 20 ? '#ef4444' : ext.scrapedPending > 5 ? '#f59e0b' : '#10b981'} />
              </div>
              <h4 style={{ color: '#94a3b8', fontSize: '0.85rem', marginBottom: '0.75rem' }}>RSS 来源分布</h4>
              <div style={{ height: '160px' }}>
                {ext.scrapeSourceDist.length > 0 ? (
                  <ResponsiveContainer>
                    <PieChart>
                      <Pie data={ext.scrapeSourceDist} cx="50%" cy="50%" outerRadius={65}
                        dataKey="count" nameKey="source">
                        {ext.scrapeSourceDist.map((_, i) => <Cell key={i} fill={COLORS[i % COLORS.length]} />)}
                      </Pie>
                      <Legend formatter={(v) => <span style={{ color: '#94a3b8', fontSize: '0.75rem' }}>{v}</span>} />
                      <RechartsTooltip contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }} />
                    </PieChart>
                  </ResponsiveContainer>
                ) : <p className="no-data">暂无爬虫数据</p>}
              </div>
            </div>
          </div>

          {/* ── 用户行为 ────────────────────────────── */}
          <SectionTitle icon="🕐" title="用户行为分析" />
          <div className="analytics-grid" style={{ marginBottom: '2rem' }}>
            <div className="analytics-card">
              <h3>⏰ 24小时访问热力分布</h3>
              <div style={{ height: '240px' }}>
                <ResponsiveContainer>
                  <BarChart data={ext.hourlyViews} margin={{ top: 5, right: 20, left: 0, bottom: 0 }}>
                    <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                    <XAxis dataKey="hour" stroke="#94a3b8" tick={{ fontSize: 10 }}
                      tickFormatter={(h) => `${h}:00`} />
                    <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} />
                    <RechartsTooltip
                      contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }}
                      labelFormatter={(h) => `${h}:00 ~ ${h + 1}:00`}
                      itemStyle={{ color: '#f59e0b' }}
                    />
                    <Bar dataKey="views" fill="#f59e0b" radius={[3, 3, 0, 0]} />
                  </BarChart>
                </ResponsiveContainer>
              </div>
            </div>

            <div className="analytics-card">
              <h3>🔄 回访率分析</h3>
              <div className="return-rate-display">
                <div className="return-rate-circle">
                  <span className="return-rate-value">{ext.returnVisitorRate}%</span>
                  <span className="return-rate-label">回访率</span>
                </div>
                <div className="return-rate-desc">
                  <p>
                    {ext.returnVisitorRate >= 30
                      ? '🌟 回访率优秀！内容粘性强，用户忠诚度高。'
                      : ext.returnVisitorRate >= 15
                        ? '📈 回访率良好，继续产出高质量内容。'
                        : '💡 回访率偏低，建议增加内容互动性和更新频率。'}
                  </p>
                  <div className="return-bar-bg">
                    <div className="return-bar-fill"
                      style={{
                        width: `${Math.min(ext.returnVisitorRate, 100)}%`,
                        background: ext.returnVisitorRate >= 30 ? '#10b981' : ext.returnVisitorRate >= 15 ? '#f59e0b' : '#ef4444'
                      }} />
                  </div>
                </div>
              </div>
            </div>
          </div>

          {/* ── 内容健康度 ──────────────────────────── */}
          <SectionTitle icon="🏥" title="内容健康度预警" />
          <div className="analytics-grid" style={{ marginBottom: '2rem' }}>
            <div className="analytics-card">
              <h3>⚠️ 健康度指标</h3>
              <div className="health-list">
                <div className="health-item">
                  <span className="health-label">🖼️ 无封面图文章</span>
                  <HealthBadge value={ext.noImageArticles} thresholds={[5, 20]}
                    labels={{ good: `${ext.noImageArticles} 篇（良好）`, warn: `${ext.noImageArticles} 篇（注意）`, danger: `${ext.noImageArticles} 篇（需修复）` }} />
                </div>
                <div className="health-item">
                  <span className="health-label">📝 草稿堆积数</span>
                  <HealthBadge value={ext.draftBacklog} thresholds={[10, 30]}
                    labels={{ good: `${ext.draftBacklog} 篇（正常）`, warn: `${ext.draftBacklog} 篇（偏多）`, danger: `${ext.draftBacklog} 篇（过多）` }} />
                </div>
                <div className="health-item">
                  <span className="health-label">⏳ 待处理爬虫条目</span>
                  <HealthBadge value={ext.scrapedPending} thresholds={[10, 30]}
                    labels={{ good: `${ext.scrapedPending} 条（正常）`, warn: `${ext.scrapedPending} 条（积压）`, danger: `${ext.scrapedPending} 条（严重积压）` }} />
                </div>
              </div>
            </div>

            <div className="analytics-card">
              <h3>📅 最近7天发布节奏</h3>
              <div style={{ height: '220px' }}>
                {ext.last7DaysPublished.length > 0 ? (
                  <ResponsiveContainer>
                    <BarChart data={ext.last7DaysPublished} margin={{ top: 5, right: 20, left: 0, bottom: 0 }}>
                      <CartesianGrid strokeDasharray="3 3" stroke="#334155" />
                      <XAxis dataKey="date" stroke="#94a3b8" tick={{ fontSize: 10 }} />
                      <YAxis stroke="#94a3b8" tick={{ fontSize: 11 }} allowDecimals={false} />
                      <RechartsTooltip contentStyle={{ backgroundColor: '#1e293b', border: 'none', borderRadius: '8px' }} itemStyle={{ color: '#4285f4' }} />
                      <Bar dataKey="count" fill="#4285f4" radius={[4, 4, 0, 0]} name="发布篇数" />
                    </BarChart>
                  </ResponsiveContainer>
                ) : <p className="no-data">近7天暂无发布记录</p>}
              </div>
            </div>
          </div>

          {/* ── 访客地理分布 ──────────────────────── */}
          <SectionTitle icon="🌍" title="访客地理分布" />
          <div className="analytics-card" style={{ marginBottom: '2rem' }}>
            <h3>🌍 访客国家/地区 Top 10</h3>
            {ext.visitorGeo.length > 0 ? (
              <table className="geo-table">
                <thead>
                  <tr><th>#</th><th>国家/地区</th><th>访客数</th><th>占比</th></tr>
                </thead>
                <tbody>
                  {(() => {
                    const total = ext.visitorGeo.reduce((s, r) => s + r.count, 0) || 1
                    return ext.visitorGeo.map((r, i) => (
                      <tr key={i}>
                        <td className="rank-cell">{i + 1}</td>
                        <td>
                          <span className="country-flag">{countryFlag(r.country)}</span>
                          {r.country}
                        </td>
                        <td style={{ fontWeight: 'bold', color: '#22d3ee' }}>{r.count}</td>
                        <td>
                          <div className="geo-bar-wrap">
                            <div className="geo-bar" style={{ width: `${Math.round(r.count / total * 100)}%` }} />
                            <span className="geo-pct">{Math.round(r.count / total * 100)}%</span>
                          </div>
                        </td>
                      </tr>
                    ))
                  })()}
                </tbody>
              </table>
            ) : (
              <div className="no-data-block">
                <p>🌐 地理分布数据积累中...</p>
                <p style={{ fontSize: '0.85rem', color: '#64748b' }}>
                  新访客的 IP 数据将在后续请求中逐步积累，请稍后查看。
                </p>
              </div>
            )}
          </div>
        </>
      )}
    </div>
  )
}

export default AdminAnalytics
