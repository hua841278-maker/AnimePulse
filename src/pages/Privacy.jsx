import SEOHead from '../components/SEOHead'
import './StaticPage.css'

const privacySections = [
    {
        icon: '📋',
        title: '1. 信息收集',
        content: '当您访问 AnimePulse 时，我们可能会收集以下类型的信息：',
        items: [
            { label: '自动收集的信息', desc: '包括您的 IP 地址、浏览器类型、设备信息以及您在我们网站上的访问记录（如页面停留时间、点击行为）。' },
            { label: '您主动提供的信息', desc: '例如当您注册账号、填写联系表单或在文章下发表评论时提供的邮箱地址、用户名等信息。' },
        ]
    },
    {
        icon: '🔍',
        title: '2. 信息使用',
        content: '我们收集的信息主要用于以下目的：',
        items: [
            { label: '服务优化', desc: '提供、维护和改进我们的网站服务。' },
            { label: '个性化推荐', desc: '根据您的偏好为您推荐更相关的动漫资讯和内容。' },
            { label: '客户支持', desc: '回复您的留言、反馈以及提供客户支持。' },
            { label: '数据分析', desc: '监控和分析网站流量及使用趋势，以优化用户体验。' },
        ]
    },
    {
        icon: '🤝',
        title: '3. 信息共享与披露',
        content: '我们承诺不会将您的个人信息出售给第三方。我们仅在以下情况下共享您的信息：',
        items: [
            { label: '用户同意', desc: '在获得您明确同意的情况下。' },
            { label: '法律要求', desc: '为了遵守法律法规、响应法律程序或政府的强制性要求。' },
            { label: '服务合作', desc: '与协助我们运营网站的服务提供商（如云服务器提供商）共享，这些服务提供商有义务对您的信息保密。' },
        ]
    },
    {
        icon: '🍪',
        title: '4. Cookie 及类似技术',
        content: 'AnimePulse 使用 Cookie 及类似技术来增强您的浏览体验、记住您的偏好设置并分析网站流量。您可以通过浏览器设置拒绝 Cookie，但某些网站功能可能会因此受到影响。',
        items: []
    },
    {
        icon: '🔐',
        title: '5. 数据安全',
        content: '我们采取了多项安全措施来保护您的个人信息，包括但不限于：',
        items: [
            { label: 'SSL 加密', desc: '所有数据传输均通过 HTTPS 加密通道进行。' },
            { label: '访问控制', desc: '仅授权人员可以访问用户个人信息，并受到严格的保密协议约束。' },
            { label: '定期审计', desc: '我们定期对系统进行安全审计和漏洞扫描。' },
        ]
    },
    {
        icon: '🔄',
        title: '6. 隐私政策的更新',
        content: '我们可能会不时更新本隐私政策。任何重大更改我们将通过在网站显眼位置发布通知的方式告知您。建议您定期查阅本页面以了解最新信息。',
        items: []
    },
    {
        icon: '✉️',
        title: '7. 联系我们',
        content: '如果您对本隐私政策有任何疑问或建议，请通过以下方式联系我们：',
        items: [
            { label: '隐私事务邮箱', desc: 'privacy@example.com' },
            { label: '商务合作邮箱', desc: 'business@example.com' },
        ]
    },
]

const highlights = [
    { icon: '🛡️', title: '数据保护', desc: '我们绝不出售您的个人数据' },
    { icon: '🔒', title: 'SSL 加密', desc: '全站 HTTPS 安全传输' },
    { icon: '👁️', title: '透明公开', desc: '清晰告知数据的使用方式' },
    { icon: '⚖️', title: '合规运营', desc: '遵守相关法律法规要求' },
]

function Privacy() {
    return (
        <>
            <SEOHead
                title="隐私政策 - AnimePulse"
                description="AnimePulse 重视您的隐私。请阅读我们的隐私政策以了解我们如何收集和使用信息。"
            />
            <div className="static-page">
                <div className="static-header">
                    <div className="container">
                        <h1>隐私政策</h1>
                        <p>最后更新日期：2026年5月 · 我们珍视并保护您的每一份信任</p>
                    </div>
                </div>
                
                <div className="container">
                    {/* Privacy Highlights */}
                    <div className="privacy-highlights">
                        {highlights.map((h, i) => (
                            <div key={i} className="privacy-highlight-card">
                                <span className="highlight-icon">{h.icon}</span>
                                <h4>{h.title}</h4>
                                <p>{h.desc}</p>
                            </div>
                        ))}
                    </div>

                    {/* Policy Sections */}
                    <div className="static-content">
                        {privacySections.map((section, i) => (
                            <section key={i} className="static-section privacy-section-card">
                                <h2>
                                    <span className="section-emoji">{section.icon}</span>
                                    {section.title}
                                </h2>
                                <p>{section.content}</p>
                                {section.items.length > 0 && (
                                    <ul className="privacy-list">
                                        {section.items.map((item, j) => (
                                            <li key={j}>
                                                <strong>{item.label}</strong>：{item.desc}
                                            </li>
                                        ))}
                                    </ul>
                                )}
                            </section>
                        ))}
                    </div>
                </div>
            </div>
        </>
    )
}

export default Privacy
