import { useState } from 'react'
import './Generator.css'

const topicTemplates = [
    { id: 'news', label: '新番资讯', template: '[新番名称] 第 [集数] 集：剧情概述与看点分析' },
    { id: 'ranking', label: '推荐榜单', template: '不容错过的 [特定类型] 动漫：[年代] 推荐榜单' },
    { id: 'character', label: '角色解析', template: '[动漫名称] 人气角色 [角色名称]：背景故事与能力分析' },
    { id: 'analysis', label: '专题讨论', template: '探讨 [动漫名称] 中的 [特定主题]：深度分析' },
    { id: 'guide', label: '观看指南', template: '如何欣赏 [经典动漫]：观看顺序与关键时间线' }
]

const writingStyles = [
    { id: 'professional', label: '专业评论', desc: '严谨分析，适合深度评测' },
    { id: 'casual', label: '轻松活泼', desc: '亲切语气，适合新闻资讯' },
    { id: 'enthusiastic', label: '热血激昂', desc: '充满激情，适合热血番介绍' }
]

function AdminGenerator() {
    const [topic, setTopic] = useState('')
    const [selectedTemplate, setSelectedTemplate] = useState('')
    const [selectedStyle, setSelectedStyle] = useState('professional')
    const [keywords, setKeywords] = useState('')
    const [isGenerating, setIsGenerating] = useState(false)
    const [generatedContent, setGeneratedContent] = useState(null)

    const handleGenerate = async () => {
        setIsGenerating(true)

        // Simulate AI generation delay
        setTimeout(() => {
            setGeneratedContent({
                title: topic || '《咒术回战》第三季前瞻：死滅回遊篇的黑暗序章',
                excerpt: '死滅回遊篇作为咒术回战的转折点，将为我们展示更加残酷的战斗和深刻的主题探讨...',
                content: '## TL;DR 关键要点\n\n- 死滅回遊篇是咒术回战系列的重要转折点\n- 新角色登场将带来全新的战斗体验\n- 五条悟封印后的剧情走向令人期待\n\n## 正文内容\n\n这里是 AI 生成的完整文章内容...'
            })
            setIsGenerating(false)
        }, 2000)
    }

    const handleSaveDraft = () => {
        alert('草稿已保存！')
    }

    const handlePublish = () => {
        alert('文章已发布！')
    }

    return (
        <div className="generator">
            <h2 className="generator-title">🤖 AI 文章生成器</h2>
            <p className="generator-desc">输入主题关键词，让 AI 为您生成高质量的 SEO 优化文章</p>

            <div className="generator-form">
                {/* Topic Input */}
                <div className="form-group">
                    <label htmlFor="topic">文章主题</label>
                    <input
                        type="text"
                        id="topic"
                        placeholder="例如：鬼灭之刃第四季评测"
                        value={topic}
                        onChange={(e) => setTopic(e.target.value)}
                        className="form-input"
                    />
                </div>

                {/* Template Selection */}
                <div className="form-group">
                    <label>选择模板</label>
                    <div className="template-grid">
                        {topicTemplates.map(t => (
                            <button
                                key={t.id}
                                className={`template-btn ${selectedTemplate === t.id ? 'active' : ''}`}
                                onClick={() => setSelectedTemplate(t.id)}
                            >
                                <span className="template-label">{t.label}</span>
                                <span className="template-example">{t.template}</span>
                            </button>
                        ))}
                    </div>
                </div>

                {/* Writing Style */}
                <div className="form-group">
                    <label>写作风格</label>
                    <div className="style-options">
                        {writingStyles.map(s => (
                            <label key={s.id} className={`style-option ${selectedStyle === s.id ? 'active' : ''}`}>
                                <input
                                    type="radio"
                                    name="style"
                                    value={s.id}
                                    checked={selectedStyle === s.id}
                                    onChange={(e) => setSelectedStyle(e.target.value)}
                                />
                                <span className="style-label">{s.label}</span>
                                <span className="style-desc">{s.desc}</span>
                            </label>
                        ))}
                    </div>
                </div>

                {/* Keywords */}
                <div className="form-group">
                    <label htmlFor="keywords">SEO 关键词（可选）</label>
                    <input
                        type="text"
                        id="keywords"
                        placeholder="用逗号分隔多个关键词"
                        value={keywords}
                        onChange={(e) => setKeywords(e.target.value)}
                        className="form-input"
                    />
                </div>

                {/* Generate Button */}
                <button
                    className={`btn btn-primary generate-btn ${isGenerating ? 'loading' : ''}`}
                    onClick={handleGenerate}
                    disabled={isGenerating}
                >
                    {isGenerating ? '⏳ 生成中...' : '✨ 一键生成'}
                </button>
            </div>

            {/* Generated Content Preview */}
            {generatedContent && (
                <div className="generated-preview">
                    <h3>生成结果预览</h3>

                    <div className="preview-card">
                        <div className="preview-header">
                            <h4>{generatedContent.title}</h4>
                            <p className="preview-excerpt">{generatedContent.excerpt}</p>
                        </div>

                        <div className="preview-content">
                            <pre>{generatedContent.content}</pre>
                        </div>

                        <div className="preview-actions">
                            <button className="btn btn-secondary" onClick={handleSaveDraft}>
                                💾 保存为草稿
                            </button>
                            <button className="btn btn-primary" onClick={handlePublish}>
                                🚀 立即发布
                            </button>
                        </div>
                    </div>
                </div>
            )}
        </div>
    )
}

export default AdminGenerator
