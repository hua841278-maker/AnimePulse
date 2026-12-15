import React, { useState, useEffect, useRef, useCallback } from 'react';
import { API_BASE } from '../../config';
import './SystemLogs.css';

// ─── 常量 ────────────────────────────────────────────────────────
const MODULES   = ['全部', 'Scraper', 'Generator', 'Publisher'];
const LEVELS    = ['ALL', 'INFO', 'SUCCESS', 'WARN', 'ERROR'];
const INTERVALS = [{ label: '5秒', ms: 5000 }, { label: '10秒', ms: 10000 }, { label: '30秒', ms: 30000 }];

const LEVEL_META = {
  INFO:    { emoji: '🔵', label: 'INFO',    cls: 'info'    },
  SUCCESS: { emoji: '✅', label: 'SUCCESS', cls: 'success' },
  WARN:    { emoji: '🟡', label: 'WARN',    cls: 'warn'    },
  WARNING: { emoji: '🟡', label: 'WARN',    cls: 'warn'    },
  ERROR:   { emoji: '🔴', label: 'ERROR',   cls: 'error'   },
};

// ─── 辅助函数 ─────────────────────────────────────────────────────
const fmtDate = (iso) => {
  if (!iso) return '';
  const d = new Date(iso);
  return `${d.getFullYear()}/${d.getMonth()+1}/${d.getDate()} ${String(d.getHours()).padStart(2,'0')}:${String(d.getMinutes()).padStart(2,'0')}:${String(d.getSeconds()).padStart(2,'0')}`;
};

const truncate = (str, n = 60) => str && str.length > n ? str.slice(0, n) + '...' : str;

// 判断日志级别（统一 WARN/WARNING）
const normalizeLevel = (level) => {
  if (!level) return 'INFO';
  const u = level.toUpperCase();
  return u === 'WARNING' ? 'WARN' : u;
};

// ─── 结构化 details 渲染器 ─────────────────────────────────────────
function DetailCard({ details, apiBase }) {
  if (!details || Object.keys(details).length === 0) return null;

  const imgUrl = details.image_url || details.cover_image;
  const resolvedImg = imgUrl
    ? (imgUrl.startsWith('http') ? imgUrl : `${apiBase}${imgUrl}`)
    : null;

  const chips = [];
  if (details.slug)     chips.push({ icon: '🏷️', text: details.slug, cls: 'chip-slug' });
  if (details.category) chips.push({ icon: '📂', text: details.category, cls: 'chip-cat' });

  const otherKeys = Object.keys(details).filter(
    k => !['slug','category','image_url','cover_image','link'].includes(k)
  );

  return (
    <div className="log-detail-card">
      {resolvedImg && (
        <img src={resolvedImg} alt="封面" className="log-thumbnail" onError={e => e.target.style.display='none'} />
      )}
      <div className="log-detail-body">
        {chips.length > 0 && (
          <div className="detail-chips">
            {chips.map((c, i) => (
              <span key={i} className={`detail-chip ${c.cls}`}>{c.icon} {c.text}</span>
            ))}
          </div>
        )}
        {details.link && (
          <a href={details.link} target="_blank" rel="noreferrer" className="detail-link">
            🔗 {truncate(details.link, 70)}
          </a>
        )}
        {otherKeys.map(k => (
          <div key={k} className="detail-kv">
            <span className="detail-key">{k}:</span>
            <span className="detail-val">{truncate(String(details[k]), 80)}</span>
          </div>
        ))}
      </div>
    </div>
  );
}

// ─── 运行摘要条 ───────────────────────────────────────────────────
function RunSummary({ logs }) {
  const success = logs.filter(l => normalizeLevel(l.level) === 'SUCCESS').length;
  const warn    = logs.filter(l => normalizeLevel(l.level) === 'WARN').length;
  const error   = logs.filter(l => normalizeLevel(l.level) === 'ERROR').length;
  const imgs    = logs.filter(l => l.details && (l.details.image_url || l.details.cover_image)).length;

  return (
    <div className="run-summary">
      <span className="summary-item success-item">✅ 成功 <strong>{success}</strong> 条</span>
      <span className="summary-sep">·</span>
      <span className="summary-item warn-item">⚠️ 警告 <strong>{warn}</strong> 条</span>
      <span className="summary-sep">·</span>
      <span className="summary-item error-item">❌ 错误 <strong>{error}</strong> 条</span>
      <span className="summary-sep">·</span>
      <span className="summary-item img-item">🖼️ 封面图 <strong>{imgs}</strong> 张</span>
    </div>
  );
}

// ─── 主组件 ──────────────────────────────────────────────────────
export default function SystemLogs() {
  const [logs,        setLogs]        = useState([]);
  const [loading,     setLoading]     = useState(true);
  const [moduleFilter,setModuleFilter]= useState('全部');
  const [levelFilter, setLevelFilter] = useState('ALL');
  const [search,      setSearch]      = useState('');
  const [paused,      setPaused]      = useState(false);
  const [intervalMs,  setIntervalMs]  = useState(10000);
  const [newCount,    setNewCount]    = useState(0);

  const prevCountRef = useRef(0);
  const intervalRef  = useRef(null);

  const fetchLogs = useCallback(async (isAuto = false) => {
    try {
      const token = localStorage.getItem('admin_token');
      const res   = await fetch(`${API_BASE}/api/admin/system-logs?limit=200`, {
        headers: { 'Authorization': `Bearer ${token}` }
      });
      const data = await res.json();
      if (data.success) {
        setLogs(() => {
          if (isAuto && data.logs.length > prevCountRef.current) {
            setNewCount(data.logs.length - prevCountRef.current);
          }
          prevCountRef.current = data.logs.length;
          return data.logs;
        });
      }
    } catch (err) {
      console.error('Failed to fetch logs:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  // 初次加载
  useEffect(() => { fetchLogs(false); }, [fetchLogs]);

  // 自动刷新
  useEffect(() => {
    clearInterval(intervalRef.current);
    if (!paused) {
      intervalRef.current = setInterval(() => fetchLogs(true), intervalMs);
    }
    return () => clearInterval(intervalRef.current);
  }, [paused, intervalMs, fetchLogs]);

  const handleClearLogs = async () => {
    if (!window.confirm('确定要清空所有系统日志吗？')) return;
    const token = localStorage.getItem('admin_token');
    const res   = await fetch(`${API_BASE}/api/admin/system-logs/clear`, {
      method: 'POST',
      headers: { 'Authorization': `Bearer ${token}` }
    });
    const data = await res.json();
    if (data.success) { setLogs([]); prevCountRef.current = 0; setNewCount(0); }
  };

  // ── 过滤逻辑 ──
  const filtered = logs.filter(log => {
    if (moduleFilter !== '全部' && log.module !== moduleFilter) return false;
    if (levelFilter !== 'ALL' && normalizeLevel(log.level) !== levelFilter) return false;
    if (search) {
      const q = search.toLowerCase();
      const inMsg     = log.message?.toLowerCase().includes(q);
      const inDetails = JSON.stringify(log.details || {}).toLowerCase().includes(q);
      if (!inMsg && !inDetails) return false;
    }
    return true;
  });

  return (
    <div className="system-logs-container">
      {/* ── 标题栏 ── */}
      <div className="system-logs-header">
        <h1>🕷️ 爬虫系统日志</h1>
        <div className="header-actions">
          <select
            className="interval-select"
            value={intervalMs}
            onChange={e => setIntervalMs(Number(e.target.value))}
          >
            {INTERVALS.map(i => <option key={i.ms} value={i.ms}>{i.label}刷新</option>)}
          </select>
          <button
            className={`pause-btn ${paused ? 'paused' : ''}`}
            onClick={() => { setPaused(p => !p); setNewCount(0); }}
          >
            {paused ? '▶ 继续' : '⏸ 暂停'}
          </button>
          <button className="refresh-btn" onClick={() => { fetchLogs(false); setNewCount(0); }}>
            🔄 手动刷新
          </button>
          <button className="clear-logs-btn" onClick={handleClearLogs}>
            🗑️ 清空日志
          </button>
        </div>
      </div>

      {/* ── 运行摘要 ── */}
      {logs.length > 0 && <RunSummary logs={logs} />}

      {/* ── 新日志气泡 ── */}
      {newCount > 0 && paused && (
        <div className="new-logs-bubble" onClick={() => { setPaused(false); setNewCount(0); }}>
          🆕 有 {newCount} 条新日志，点击继续刷新 ↑
        </div>
      )}

      {/* ── 过滤控制栏 ── */}
      <div className="logs-filter-bar">
        {/* Module 标签 */}
        <div className="module-tabs">
          {MODULES.map(m => (
            <button
              key={m}
              className={`module-tab ${moduleFilter === m ? 'active' : ''}`}
              onClick={() => setModuleFilter(m)}
            >
              {m}
            </button>
          ))}
        </div>

        {/* Level 徽章 */}
        <div className="level-filters">
          {LEVELS.map(lv => (
            <button
              key={lv}
              className={`level-filter-btn level-${lv.toLowerCase()} ${levelFilter === lv ? 'active' : ''}`}
              onClick={() => setLevelFilter(levelFilter === lv ? 'ALL' : lv)}
            >
              {lv === 'ALL' ? '全部' : (LEVEL_META[lv]?.emoji + ' ' + lv)}
            </button>
          ))}
        </div>

        {/* 搜索框 */}
        <input
          className="log-search-box"
          type="text"
          placeholder="🔍 搜索日志..."
          value={search}
          onChange={e => setSearch(e.target.value)}
        />

        <span className="filter-count">{filtered.length} / {logs.length} 条</span>
      </div>

      {/* ── 日志列表 ── */}
      {loading && logs.length === 0 ? (
        <div className="logs-loading">
          <div className="logs-spinner" />
          <span>加载日志中...</span>
        </div>
      ) : filtered.length === 0 ? (
        <div className="no-logs">
          {search || moduleFilter !== '全部' || levelFilter !== 'ALL'
            ? '🔍 没有符合过滤条件的日志'
            : '暂无系统日志记录。'}
        </div>
      ) : (
        <div className="logs-timeline">
          {filtered.map((log, idx) => {
            const level = normalizeLevel(log.level);
            const meta  = LEVEL_META[level] || LEVEL_META.INFO;
            return (
              <div key={log.id || idx} className={`log-item level-${meta.cls}`}>
                {/* 时间轴竖线节点 */}
                <div className="log-timeline-dot" />

                <div className="log-main">
                  {/* 元信息行 */}
                  <div className="log-meta">
                    <span className="log-time">{fmtDate(log.created_at)}</span>
                    <span className={`log-level-badge badge-${meta.cls}`}>
                      {meta.emoji} {meta.label}
                    </span>
                    <span className="log-module-tag">{log.module}</span>
                  </div>

                  {/* 消息文本 */}
                  <div className="log-message">{log.message}</div>

                  {/* 结构化 details */}
                  {log.details && Object.keys(log.details).length > 0 && (
                    <DetailCard details={log.details} apiBase={API_BASE} />
                  )}
                </div>
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
