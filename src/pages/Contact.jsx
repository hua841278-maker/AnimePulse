import { useState } from 'react'
import { API_BASE } from '../config'
import SEOHead from '../components/SEOHead'
import './StaticPage.css'

const contactMethods = [
    { icon: '📧', label: '商务合作邮箱', value: 'info@example.com', href: 'mailto:info@example.com' },
    { icon: '📩', label: '用户反馈邮箱', value: 'info@example.com', href: 'mailto:info@example.com' },
    { icon: '📍', label: '办公地址', value: '二次元时空观测站 (虚拟地址)', href: null },
]

const socialLinks = [
    { name: 'Twitter / X', icon: '𝕏', color: '#1DA1F2' },
    { name: 'Bilibili', icon: 'B', color: '#00A1D6' },
    { name: 'YouTube', icon: '▶', color: '#FF0000' },
    { name: 'Discord', icon: '💬', color: '#5865F2' },
]

const messageTypes = ['一般反馈', '内容纠错', '商务合作', '功能建议', '其他']

function Contact() {
    const [formData, setFormData] = useState({ name: '', email: '', type: '一般反馈', message: '' })
    const [submitted, setSubmitted] = useState(false)
    const [submitting, setSubmitting] = useState(false)
    const [errorMsg, setErrorMsg] = useState('')

    const handleChange = (e) => {
        setFormData(prev => ({ ...prev, [e.target.name]: e.target.value }))
    }

    const handleSubmit = async (e) => {
        e.preventDefault()
        setSubmitting(true)
        setErrorMsg('')
        try {
            const response = await fetch(`${API_BASE}/api/contact`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(formData)
            })
            const data = await response.json().catch(() => null)
            
            if (response.ok && data?.success) {
                setSubmitted(true)
                setFormData({ name: '', email: '', type: '一般反馈', message: '' })
                setTimeout(() => setSubmitted(false), 5000)
            } else {
                setErrorMsg(data?.detail || data?.message || "留言发送失败，请稍后再试。")
            }
        } catch (err) {
            setErrorMsg("网络错误，请稍后再试。")
        } finally {
            setSubmitting(false)
        }
    }

    return (
        <>
            <SEOHead
                title="联系我们 - AnimePulse"
                description="有任何建议、合作意向或反馈？欢迎随时联系 AnimePulse 团队。"
            />
            <div className="static-page">
                <div className="static-header">
                    <div className="container">
                        <h1>联系我们</h1>
                        <p>期待听到您的声音，让我们共同进步</p>
                    </div>
                </div>
                
                <div className="container">
                    <div className="static-content contact-layout">
                        <div className="contact-info">
                            <h2>联系方式</h2>
                            <p>无论您是想反馈问题、提供新闻线索，还是寻求商业合作，都可以通过以下方式联系我们。</p>
                            
                            <ul className="contact-list">
                                {contactMethods.map((m, i) => (
                                    <li key={i}>
                                        <strong>{m.icon} {m.label}：</strong>
                                        {m.href ? (
                                            <a href={m.href}>{m.value}</a>
                                        ) : (
                                            <span>{m.value}</span>
                                        )}
                                    </li>
                                ))}
                            </ul>

                            <div className="social-links">
                                <h3>关注我们</h3>
                                <div className="social-icons">
                                    {socialLinks.map((s, i) => (
                                        <a key={i} href="#" className="social-icon" title={s.name}
                                           style={{ '--hover-color': s.color }}>
                                            <span className="social-icon-symbol">{s.icon}</span>
                                            <span>{s.name}</span>
                                        </a>
                                    ))}
                                </div>
                            </div>
                        </div>

                        <div className="contact-form-wrapper">
                            <h2>在线留言</h2>
                            {submitted ? (
                                <div className="form-success">
                                    <span className="success-icon">✅</span>
                                    <h3>留言已发送！</h3>
                                    <p>感谢您的反馈，我们会尽快回复您。</p>
                                </div>
                            ) : (
                                <form className="contact-form" onSubmit={handleSubmit}>
                                    <div className="form-group">
                                        <label>您的称呼</label>
                                        <input type="text" name="name" placeholder="请输入您的名字或昵称" 
                                               value={formData.name} onChange={handleChange} required />
                                    </div>
                                    <div className="form-group">
                                        <label>电子邮箱</label>
                                        <input type="email" name="email" placeholder="example@domain.com" 
                                               value={formData.email} onChange={handleChange} required />
                                    </div>
                                    <div className="form-group">
                                        <label>留言类型</label>
                                        <select name="type" value={formData.type} onChange={handleChange}>
                                            {messageTypes.map(t => (
                                                <option key={t}>{t}</option>
                                            ))}
                                        </select>
                                    </div>
                                    <div className="form-group">
                                        <label>留言内容</label>
                                        <textarea name="message" rows="5" placeholder="请详细描述您的诉求..." 
                                                  value={formData.message} onChange={handleChange} required></textarea>
                                    </div>
                                    <button type="submit" className="submit-btn" disabled={submitting}>
                                        {submitting ? '发送中...' : '🚀 发送留言'}
                                    </button>
                                    {errorMsg && <div style={{ color: '#ff4d4f', marginTop: '10px', fontSize: '0.85rem' }}>{errorMsg}</div>}
                                </form>
                            )}
                        </div>
                    </div>
                </div>
            </div>
        </>
    )
}

export default Contact
