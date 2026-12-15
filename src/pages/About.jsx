import SEOHead from '../components/SEOHead'
import './StaticPage.css'

const teamMembers = [
    { name: '创始人 & 总编辑', avatar: '🎯', desc: '资深二次元研究者，10年+ 动漫深度评测经验', tag: 'Leader' },
    { name: 'AI 技术架构师', avatar: '🤖', desc: '全栈开发者，负责 AI 内容生成与 SEO 优化引擎', tag: 'Tech' },
    { name: '内容策划主管', avatar: '✍️', desc: '前业界媒体记者，擅长新番情报与行业深度分析', tag: 'Content' },
    { name: '视觉设计师', avatar: '🎨', desc: 'UI/UX 设计师，为平台打造沉浸式的二次元视觉体验', tag: 'Design' },
]

const milestones = [
    { year: '2026 Q1', event: '平台上线，首批 AI 辅助文章发布', icon: '🚀' },
    { year: '2026 Q2', event: '接入多源 RSS 实时情报流', icon: '📡' },
    { year: '2026 Q3', event: '推出热播番剧数据库 & 排行榜系统', icon: '📊' },
    { year: '2026 Q4', event: '社区互动功能上线，用户评论 & 点赞', icon: '💬' },
]

const features = [
    { icon: '⚡', title: '最新鲜的资讯', desc: '从新番定档、业界动态到声优情报，第一时间为您奉上。' },
    { icon: '🔬', title: '硬核的深度评测', desc: '拒绝浮躁，多角度解析动漫作品的剧情内核与制作水准。' },
    { icon: '🏆', title: '权威排行榜单', desc: '汇聚全网数据，帮您发现那些被埋没的神作。' },
    { icon: '📖', title: '保姆级观看指南', desc: '从入坑顺序到佳作推荐，这里都能找到答案。' },
    { icon: '🤖', title: 'AI 驱动创作', desc: '结合人工智能技术，高效产出高质量 SEO 优化内容。' },
    { icon: '🌐', title: '全平台覆盖', desc: '整合 Crunchyroll、Netflix、Bilibili 等平台的正版播放源。' },
]

function About() {
    return (
        <>
            <SEOHead
                title="关于我们 - AnimePulse"
                description="了解 AnimePulse 的创立初衷、团队介绍以及我们对动漫文化的热爱。"
            />
            <div className="static-page">
                <div className="static-header">
                    <div className="container">
                        <h1>关于 AnimePulse</h1>
                        <p>我们是热爱动漫的探索者，为您带来最纯粹的二次元资讯</p>
                    </div>
                </div>
                
                <div className="container">
                    {/* Vision Section */}
                    <div className="static-content">
                        <section className="static-section">
                            <h2>🌟 我们的愿景</h2>
                            <p>AnimePulse 致力于打造一个专业、深度且充满热情的动漫资讯聚合平台。在这个信息碎片化的时代，我们希望能够为您过滤掉噪音，提供真正有价值的动漫新闻、评测以及观看指南。</p>
                            <p>我们相信，每一部动漫作品都值得被认真对待，每一位观众都应当获得最优质的内容服务。</p>
                        </section>
                    </div>

                    {/* Features Grid */}
                    <div className="about-features-section">
                        <h2 className="section-heading">💎 我们提供什么？</h2>
                        <div className="about-features-grid">
                            {features.map((f, i) => (
                                <div key={i} className="about-feature-card">
                                    <span className="about-feature-icon">{f.icon}</span>
                                    <h3 className="about-feature-title">{f.title}</h3>
                                    <p className="about-feature-desc">{f.desc}</p>
                                </div>
                            ))}
                        </div>
                    </div>

                    {/* Team Section */}
                    <div className="about-team-section">
                        <h2 className="section-heading">👥 我们的团队</h2>
                        <p className="section-subtitle">一群由资深宅、二次元文化研究者和全栈开发者组成的团队</p>
                        <div className="about-team-grid">
                            {teamMembers.map((m, i) => (
                                <div key={i} className="about-team-card">
                                    <span className="team-avatar">{m.avatar}</span>
                                    <span className="team-tag">{m.tag}</span>
                                    <h4 className="team-name">{m.name}</h4>
                                    <p className="team-desc">{m.desc}</p>
                                </div>
                            ))}
                        </div>
                    </div>

                    {/* Roadmap / Milestones */}
                    <div className="about-roadmap-section">
                        <h2 className="section-heading">🗺️ 发展路线图</h2>
                        <div className="roadmap-timeline">
                            {milestones.map((m, i) => (
                                <div key={i} className="roadmap-item">
                                    <div className="roadmap-marker">
                                        <span className="roadmap-icon">{m.icon}</span>
                                    </div>
                                    <div className="roadmap-content">
                                        <span className="roadmap-year">{m.year}</span>
                                        <p className="roadmap-event">{m.event}</p>
                                    </div>
                                </div>
                            ))}
                        </div>
                    </div>
                </div>
            </div>
        </>
    )
}

export default About
