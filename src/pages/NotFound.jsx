import { Link } from 'react-router-dom'
import SEOHead from '../components/SEOHead'
import './NotFound.css'

const suggestedPages = [
    { icon: '🏠', label: '返回首页', path: '/', desc: '浏览最新动漫资讯' },
    { icon: '🎬', label: '热播番剧', path: '/anime', desc: '发现当季热门作品' },
    { icon: '📰', label: '新闻资讯', path: '/news', desc: '了解业界最新动态' },
    { icon: '🏆', label: '排行榜', path: '/rankings', desc: '查看人气番剧榜单' },
]

function NotFound() {
    return (
        <>
            <SEOHead
                title="404 页面未找到 - AnimePulse"
                description="您访问的页面不存在，请检查链接或返回首页。"
                noIndex={true}
            />
            <div className="notfound-page">
                {/* Animated background particles */}
                <div className="notfound-particles">
                    {[...Array(6)].map((_, i) => (
                        <span key={i} className="particle" style={{ animationDelay: `${i * 0.7}s` }} />
                    ))}
                </div>

                <div className="notfound-content">
                    <div className="notfound-glitch" data-text="404">404</div>
                    <div className="notfound-emoji">😵‍💫</div>
                    <h1 className="notfound-title">迷路了？这里什么都没有...</h1>
                    <p className="notfound-desc">
                        您寻找的页面可能已被移除、名称已更改，或暂时无法访问。
                        <br />就像追番时突然断更一样令人遗憾 💔
                    </p>

                    <div className="notfound-suggestions">
                        <h3>试试这些页面：</h3>
                        <div className="suggestions-grid">
                            {suggestedPages.map((page, i) => (
                                <Link key={i} to={page.path} className="suggestion-card">
                                    <span className="suggestion-icon">{page.icon}</span>
                                    <span className="suggestion-label">{page.label}</span>
                                    <span className="suggestion-desc">{page.desc}</span>
                                </Link>
                            ))}
                        </div>
                    </div>

                    <Link to="/" className="btn btn-primary notfound-btn">
                        🎌 回到首页
                    </Link>
                </div>
            </div>
        </>
    )
}

export default NotFound
