import { useState, useEffect, useCallback } from 'react'
import { useAuth } from '../../context/AuthContext'
import { API_BASE } from '../../config'
import './AISettings.css'

function AISettings() {
    const { getAuthHeaders } = useAuth()
    const [settings, setSettings] = useState({
        text_model: 'gpt-4o',
        text_flash_model: 'deepseek-ai/DeepSeek-V4-Flash',
        text_pro_model: 'deepseek-ai/DeepSeek-V4-Pro',
        text_api_key: '',
        text_base_url: '',
        text_temperature: 0.7,
        text_top_p: 1.0,
        text_max_tokens: 4000,
        prompt_en: '英文采用 Sportskeeda 风格，语气激动人心且引人入胜。',
        prompt_ja: '日文要符合日本御宅族习惯用语，偏向于情报汇总与讨论区口吻。',
        prompt_ko: '韩文要符合韩国动漫论坛语境，注重情绪渲染与快速阅读体验。',
        prompt_zh: '中文采用 B站/贴吧资讯风格，重点突出爆点和梗，段落不宜过长。',
        prompt_new_anime: '',
        prompt_old_anime: '# 【角色设定】\n你是一位资深的二次元内容主编兼长尾关键词 SEO 专家。你深谙二次元用户的心理，非常擅长撰写“长青内容（Evergreen Content）”。你的文风不仅具备怀旧感和硬核考据，还极具“煽动性”，擅长通过抛出争议性话题和重现名场面来引发读者的情绪波动与评论区讨论。\n\n# 【任务目标】\n请根据我提供的[老番名称/特定话题]，撰写一篇高质量的深度解析与补番指南。文章必须兼顾长尾关键词（如观看顺序、结局解析），并通过“名场面盘点”和“争议话题探讨”大幅拉长用户停留时间，激发评论区互动。\n\n# 【SEO 与排版硬性规则】\n1. 标题生成（H1）：提供 3 个具有长尾搜索潜力的标题供选择。标题必须包含“[老番名称]”，并组合长尾词后缀（如：正确观看顺序、名场面回顾）或带有争议性的诱饵（如：究竟是神作还是烂尾？/ 某角色的做法真的错了吗？）。\n2. 层级与结构：正文严格使用 H2 和 H3 标签。内容必须扎实，多用短句，避免大段堆砌文本。\n3. 关键词矩阵：自然布局“哪里能看”、“名场面”、“党争/争议”、“结局解析”、“是否值得看”等高频搜索词。\n4. 视觉锚点：重要的时间节点、复杂的设定名词、关键角色名字必须使用**加粗**标出，盘点必须使用项目符号（Bullet points）或数字列表。\n5. 剧透隔离：在涉及核心结局与争议解析前，必须有明确的【剧透警告】防线。\n\n# 【文章大纲结构】\n文章必须严格按照以下六个模块进行生成：\n\n## H2: 重温经典：为什么在今天依然要看《[老番名称]》？\n- 简短的背景介绍与怀旧引入。\n- 给出明确的定调论断（例如：它是机甲史上的里程碑、它是无法被超越的胃疼神作等），激发读者的阅读兴趣。\n\n## H2: 最强补番指南：正确观看顺序与正版播放平台\n- 按时间线或推荐观看逻辑，列出TV版、剧场版、OVA的正确观看顺序（使用数字列表）。\n- 指出目前在哪些主流流媒体平台可以观看高清正版。\n\n## H2: 刻入 DNA 的瞬间：《[老番名称]》X大巅峰名场面盘点\n- （情绪共鸣模块）挑选 2-3 个该作最具代表性的高光时刻（如绝地反杀、催泪告白、经典名梗的诞生）。\n- 用极具画面感的文字重构这些场景，唤醒老粉的记忆。\n\n## H2: 【剧透警告】意难平与修罗场：[核心争议点/党争/剧情探讨]\n- （流量爆点与互动模块）加上醒目的剧透分割线。\n- 抛出该作至今仍被粉丝争论不休的核心话题（例如：《白色相簿2》的雪菜还是冬马？《进击的巨人》结局是否烂尾？某反派的洗白是否合理？）。\n- 给出两种截然不同的观点分析，但编辑本人要带有轻微的倾向性，故意留下让读者反驳的空间。\n\n## H2: 结局深度解析与隐藏彩蛋\n- 深入拆解大结局的真正含义、开放式结局的探讨。\n- 盘点 1-2 个容易被错过的幕后彩蛋或硬核考据。\n\n## H2: 经典永不过时：总结与你的看法（互动CTA）\n- 总结该作的时代意义与动画史地位。\n- 转化引导（CTA）：直接就【第四部分的争议话题】向读者提问，强烈呼吁读者在评论区站队或发表自己的长篇大论。同时推荐购买该作的完全版漫画或十周年纪念手办。',
        text_system_prompt: '你是一个深谙二次元文化与搜索引擎优化的顶级内容主编。你的任务是创作高质量、高原创度、带有深度解析的中文动漫资讯长文。你必须善用长尾关键词策略、高度重视信息权威性，并严格输出合法的 JSON 格式。\n\n向大模型下达的最高优指令，强制规范其输出格式。',
        image_model: 'Kwai-Kolors/Kolors',
        image_api_key: '',
        image_prompt_with_image: '',
        image_prompt_no_image: '',
        image_enhance_prompt: '',
        relational_rule: 'Extract the top 3 keywords from the generated article and append them to the image prompt.',
        keys_vault: '{}'
    })
    const [loading, setLoading] = useState(true)
    const [saving, setSaving] = useState(false)
    const [testResultText, setTestResultText] = useState(null)
    const [testResultImage, setTestResultImage] = useState(null)

    const [showCustomTextModel, setShowCustomTextModel] = useState(false)
    const [showCustomImageModel, setShowCustomImageModel] = useState(false)

    // Toggle visibility for API Keys
    const [showTextKey, setShowTextKey] = useState(false)
    const [showImageKey, setShowImageKey] = useState(false)
    
    const [usageLogs, setUsageLogs] = useState([])
    const [loadingLogs, setLoadingLogs] = useState(false)
    const [autoRefresh, setAutoRefresh] = useState(true)
    const [lastRefreshed, setLastRefreshed] = useState(null)

    const [logFilterModel, setLogFilterModel] = useState('')
    const [logFilterType, setLogFilterType] = useState('')

    const fetchUsageLogs = useCallback(() => {
        const query = new URLSearchParams()
        if (logFilterModel) query.append('model', logFilterModel)
        if (logFilterType) query.append('type', logFilterType)

        fetch(`${API_BASE}/api/settings/ai/logs?${query.toString()}`, { headers: getAuthHeaders() })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    setUsageLogs(data.logs || [])
                    setLastRefreshed(new Date())
                }
            })
            .catch(err => console.error('Failed to load logs:', err))
            .finally(() => { setLoadingLogs(false) })
    }, [getAuthHeaders, logFilterModel, logFilterType])

    useEffect(() => {
        fetch(`${API_BASE}/api/settings/ai`, { headers: getAuthHeaders() })
            .then(res => res.json())
            .then(data => {
                if (data.success && data.settings && Object.keys(data.settings).length > 0) {
                    setSettings(prev => ({ ...prev, ...data.settings }))
                    // Check if the loaded model is one of the defaults, otherwise show custom input
                    const defaultTextModels = ['gpt-4o', 'gpt-3.5-turbo', 'gemini-pro', 'claude-3-opus', 'glm-4', 'glm-4-flash']
                    const defaultImageModels = [
                        'Kwai-Kolors/Kolors', 'black-forest-labs/FLUX.1-schnell', 'black-forest-labs/FLUX.1-dev',
                        'dall-e-3', 'dall-e-2', 'midjourney-api', 'stable-diffusion',
                        'cogview-3', 'glm-4v', 'glm-image'
                    ]
                    if (!defaultTextModels.includes(data.settings.text_model)) setShowCustomTextModel(true)
                    if (!defaultImageModels.includes(data.settings.image_model)) setShowCustomImageModel(true)
                }
            })
            .catch(err => console.error('Failed to load AI settings:', err))
            .finally(() => setLoading(false))
            
        fetchUsageLogs()

        // 自动轮询：每 8 秒静默刷新一次日志
        const timer = setInterval(() => {
            if (autoRefresh) fetchUsageLogs()
        }, 8000)
        return () => clearInterval(timer)
    }, [autoRefresh, getAuthHeaders, fetchUsageLogs])

    const handleChange = (e) => {
        const { name, value } = e.target
        
        setSettings(prev => {
            const nextSettings = { ...prev, [name]: value }
            
            // Auto-save keys to vault when they are typed
            if (name === 'text_api_key' || name === 'image_api_key') {
                try {
                    const vault = JSON.parse(nextSettings.keys_vault || '{}')
                    if (name === 'text_api_key' && nextSettings.text_model) {
                        vault[nextSettings.text_model] = value
                    } else if (name === 'image_api_key' && nextSettings.image_model) {
                        vault[nextSettings.image_model] = value
                    }
                    nextSettings.keys_vault = JSON.stringify(vault)
                } catch (e) { /* ignore */ }
            }
            return nextSettings
        })

        // Handle switching models and auto-filling from vault
        if (name === 'text_model_select') {
            if (value === 'custom') {
                setShowCustomTextModel(true)
                setSettings(prev => ({ ...prev, text_model: '' })) // Clear for custom input
            } else {
                setShowCustomTextModel(false)
                setSettings(prev => {
                    const vault = JSON.parse(prev.keys_vault || '{}')
                    const savedKey = vault[value] || prev.text_api_key // fallback to current
                    return { ...prev, text_model: value, text_api_key: savedKey }
                })
            }
        }
        
        if (name === 'image_model_select') {
            if (value === 'custom') {
                setShowCustomImageModel(true)
                setSettings(prev => ({ ...prev, image_model: '' }))
            } else {
                setShowCustomImageModel(false)
                setSettings(prev => {
                    const vault = JSON.parse(prev.keys_vault || '{}')
                    const savedKey = vault[value] || prev.image_api_key
                    return { ...prev, image_model: value, image_api_key: savedKey }
                })
            }
        }
        
        // Handle typing custom models - also try to autofill
        if (name === 'text_model' || name === 'image_model') {
            setSettings(prev => {
                const vault = JSON.parse(prev.keys_vault || '{}')
                const nextSettings = { ...prev, [name]: value }
                
                if (vault[value]) {
                    if (name === 'text_model') nextSettings.text_api_key = vault[value]
                    if (name === 'image_model') nextSettings.image_api_key = vault[value]
                }
                return nextSettings
            })
        }
    }

    const handleSave = (e) => {
        e.preventDefault()
        setSaving(true)
        fetch(`${API_BASE}/api/settings/ai`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify(settings)
        })
            .then(res => res.json())
            .then(data => {
                if (data.success) {
                    alert('设置已保存！Settings saved successfully.')
                } else {
                    alert('保存失败 Failed to save: ' + (data.message || data.detail || '未知错误'))
                }
            })
            .catch(err => alert('Error: ' + err))
            .finally(() => setSaving(false))
    }

    const testConnection = (type) => {
        const isText = type === 'text'
        const model = isText ? settings.text_model : settings.image_model
        const key = isText ? settings.text_api_key : settings.image_api_key
        const baseUrl = isText ? settings.text_base_url : ''
        const setTestResult = isText ? setTestResultText : setTestResultImage

        if (!key) {
            setTestResult({ success: false, message: '请先输入 API 密钥 (Please enter API key first)' })
            return
        }

        setTestResult({ success: true, message: '测试中 (Testing)...' })

        fetch(`${API_BASE}/api/settings/ai/test`, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json', ...getAuthHeaders() },
            body: JSON.stringify({ model_type: model, api_key: key, base_url: baseUrl })
        })
            .then(async res => {
                const data = await res.json().catch(() => ({}))
                if (!res.ok) {
                    throw new Error(data.detail || data.message || `HTTP ${res.status} 服务器未响应`)
                }
                return data
            })
            .then(data => {
                setTestResult({ success: data.success, message: data.message || data.detail || '未知的服务器返回内容' })
            })
            .catch(err => {
                setTestResult({ success: false, message: 'API 请求/连通失败: ' + err.message })
            })
    }

    if (loading) return <div className="ai-settings-loading">加载中 Loading...</div>

    return (
        <div className="ai-settings-container">
            <div className="content-header">
                <h2 className="content-title">🤖 AI 模型与生成配置 (AI Configuration)</h2>
                <button className="action-btn publish" onClick={handleSave} disabled={saving}>
                    {saving ? '保存中...' : '保存所有设置 (Save All)'}
                </button>
            </div>

            <div className="settings-grid">
                {/* Text Generation Settings */}
                <div className="settings-card">
                    <div className="card-header">
                        <h3>📝 文章生成大模型 (Text Generation)</h3>
                        <p className="card-desc">配置用于自动编写 SEO 动漫资讯的文章模型</p>
                    </div>

                    <div className="form-group">
                        <label>使用的模型 (Model)</label>
                        <select
                            name="text_model_select"
                            value={showCustomTextModel ? 'custom' : settings.text_model}
                            onChange={handleChange}
                        >
                            <option value="gpt-4o">OpenAI GPT-4o</option>
                            <option value="gpt-3.5-turbo">OpenAI GPT-3.5 Turbo</option>
                            <option value="gemini-pro">Google Gemini Pro</option>
                            <option value="claude-3-opus">Anthropic Claude 3 Opus</option>
                            <option value="glm-4">Zhipu AI (智谱 GLM-4)</option>
                            <option value="glm-4-flash">Zhipu AI (智谱 GLM-4-Flash)</option>
                            <option value="qwen-max">通义千问 (Qwen-Max)</option>
                            <option value="qwen-plus">通义千问 (Qwen-Plus)</option>
                            <option value="custom">自定义模型 (Custom...)</option>
                        </select>
                        {showCustomTextModel && (
                            <input
                                type="text"
                                name="text_model"
                                value={settings.text_model}
                                onChange={handleChange}
                                placeholder="输入模型名称，例如：deepseek-coder"
                                style={{ marginTop: 'var(--spacing-sm)' }}
                            />
                        )}
                    </div>

                    <div className="form-group">
                        <label>自动分流模型</label>
                        <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '1rem' }}>
                            <div>
                                <label htmlFor="text-flash-model">Flash：短新闻、翻译、批量任务</label>
                                <select
                                    id="text-flash-model"
                                    name="text_flash_model"
                                    value={settings.text_flash_model}
                                    onChange={handleChange}
                                >
                                    <option value="deepseek-ai/DeepSeek-V4-Flash">DeepSeek V4 Flash</option>
                                    <option value="glm-4-flash">GLM-4 Flash</option>
                                    <option value="qwen-plus">Qwen Plus</option>
                                </select>
                            </div>
                            <div>
                                <label htmlFor="text-pro-model">Pro：排行榜、评测、深度内容</label>
                                <select
                                    id="text-pro-model"
                                    name="text_pro_model"
                                    value={settings.text_pro_model}
                                    onChange={handleChange}
                                >
                                    <option value="deepseek-ai/DeepSeek-V4-Pro">DeepSeek V4 Pro</option>
                                    <option value="deepseek-ai/DeepSeek-V4-Flash">DeepSeek V4 Flash</option>
                                    <option value="qwen-max">Qwen Max</option>
                                </select>
                            </div>
                        </div>
                        <small className="help-text">
                            Flash 输出未通过结构或事实边界检查时，系统会自动升级到 Pro 重试一次。
                        </small>
                    </div>

                    <div className="form-group">
                        <label>API 密钥 (API Key)</label>
                        <div className="api-key-input-group">
                            <input
                                type={showTextKey ? "text" : "password"}
                                name="text_api_key"
                                value={settings.text_api_key}
                                onChange={handleChange}
                                placeholder="sk-..."
                            />
                            <button
                                type="button"
                                className="action-btn toggle-visibility"
                                onClick={() => setShowTextKey(!showTextKey)}
                                title={showTextKey ? "隐藏密钥" : "显示密钥"}
                            >
                                {showTextKey ? "🙈" : "👁️"}
                            </button>
                            <button type="button" className="action-btn edit" onClick={() => testConnection('text')}>
                                测试连通性
                            </button>
                        </div>
                        {testResultText && (
                            <div className={`test-result ${testResultText.success ? 'success' : 'error'}`}>
                                {testResultText.message}
                            </div>
                        )}
                    </div>

                    <div className="form-group">
                        <label>系统全局指令 (System Prompt)</label>
                        <textarea
                            name="text_system_prompt"
                            rows="4"
                            value={settings.text_system_prompt}
                            onChange={handleChange}
                            placeholder="设定 AI 写作的语气、风格、SEO 规则等..."
                        />
                        <small className="help-text">向大模型下达的最高优指令，强制规范其输出格式。</small>
                    </div>

                    <div className="advanced-settings-toggle" onClick={() => document.getElementById('advanced-text-settings').classList.toggle('show')}>
                        ⚙️ 展开/收起高级设置 (Advanced Settings)
                    </div>
                    <div id="advanced-text-settings" className="advanced-settings-panel">
                        <div className="form-group">
                            <label>API Base URL (自定义接口地址)</label>
                            <input
                                type="text"
                                name="text_base_url"
                                value={settings.text_base_url || ''}
                                onChange={handleChange}
                                placeholder="如: https://api.siliconflow.cn/v1/chat/completions (留空使用默认)"
                            />
                            <small className="help-text">用于配置反向代理或兼容 OpenAI 格式的中转服务。</small>
                        </div>
                        
                        <div className="form-group" style={{ display: 'grid', gridTemplateColumns: '1fr 1fr 1fr', gap: '1rem' }}>
                            <div>
                                <label>Temperature ({settings.text_temperature || 0.7})</label>
                                <input type="range" min="0" max="2" step="0.1" name="text_temperature" value={settings.text_temperature || 0.7} onChange={handleChange} style={{ width: '100%' }} />
                            </div>
                            <div>
                                <label>Top P ({settings.text_top_p || 1.0})</label>
                                <input type="range" min="0" max="1" step="0.05" name="text_top_p" value={settings.text_top_p || 1.0} onChange={handleChange} style={{ width: '100%' }} />
                            </div>
                            <div>
                                <label>Max Tokens</label>
                                <input type="number" name="text_max_tokens" value={settings.text_max_tokens || 4000} onChange={handleChange} style={{ width: '100%' }} />
                            </div>
                        </div>
                    </div>
                </div>

                {/* Image Generation Settings */}
                <div className="settings-card">
                    <div className="card-header">
                        <h3>🎨 图像高清增强大模型 (Image Enhancement)</h3>
                        <p className="card-desc">配置用于对爬虫抓取的低清动漫封面进行高清化图生图重构的模型（仅在需要时触发，不进行纯文本生图）</p>
                    </div>

                    <div className="form-group">
                        <label>使用的模型 (Model)</label>
                        <select
                            name="image_model_select"
                            value={showCustomImageModel ? 'custom' : settings.image_model}
                            onChange={handleChange}
                        >
                            <optgroup label="🌟 SiliconFlow（推荐）">
                                <option value="Kwai-Kolors/Kolors">Kolors（高质量动漫风格）</option>
                                <option value="black-forest-labs/FLUX.1-schnell">FLUX.1-schnell（极速）</option>
                                <option value="black-forest-labs/FLUX.1-dev">FLUX.1-dev（高精度）</option>
                            </optgroup>
                            <optgroup label="OpenAI">
                                <option value="dall-e-3">DALL-E 3</option>
                                <option value="dall-e-2">DALL-E 2</option>
                            </optgroup>
                            <optgroup label="智谱 Zhipu AI">
                                <option value="cogview-3">CogView-3</option>
                                <option value="glm-4v">GLM-4V</option>
                                <option value="glm-image">GLM-Image</option>
                            </optgroup>
                            <optgroup label="阿里云 DashScope">
                                <option value="wanx-v1">通义万相 (Wanx-v1)</option>
                            </optgroup>
                            <option value="custom">自定义模型 (Custom...)</option>
                        </select>
                        {showCustomImageModel && (
                            <input
                                type="text"
                                name="image_model"
                                value={settings.image_model}
                                onChange={handleChange}
                                placeholder="输入图像模型名称或API端点"
                                style={{ marginTop: 'var(--spacing-sm)' }}
                            />
                        )}
                    </div>

                    <div className="form-group">
                        <label>API 密钥 (API Key)</label>
                        <div className="api-key-input-group">
                            <input
                                type={showImageKey ? "text" : "password"}
                                name="image_api_key"
                                value={settings.image_api_key}
                                onChange={handleChange}
                                placeholder="sk-..."
                            />
                            <button
                                type="button"
                                className="action-btn toggle-visibility"
                                onClick={() => setShowImageKey(!showImageKey)}
                                title={showImageKey ? "隐藏密钥" : "显示密钥"}
                            >
                                {showImageKey ? "🙈" : "👁️"}
                            </button>
                            <button type="button" className="action-btn edit" onClick={() => testConnection('image')}>
                                测试连通性
                            </button>
                        </div>
                        {testResultImage && (
                            <div className={`test-result ${testResultImage.success ? 'success' : 'error'}`}>
                                {testResultImage.message}
                            </div>
                        )}
                    </div>



                    {/* ── 图生图/二次创作 Prompt ── */}
                    <div className="form-group">
                        <label>
                            🎨 二次创作精修 Prompt (Img2Img)
                            <span style={{color:'#888', fontWeight:400, marginLeft:8}}>(推荐英文)</span>
                        </label>
                        <textarea
                            name="image_enhance_prompt"
                            rows="3"
                            value={settings.image_enhance_prompt || ''}
                            onChange={handleChange}
                            placeholder="Enhance image quality to 8K resolution, sharpen facial features, hair, and clothing details, while strictly preserving the original character's identity, features, and overall composition."
                        />
                        <small className="help-text">
                            适用场景：当成功抓取到原图或搜索到底图时，发给 AI 进行“二次创作”的高清重绘指令。
                        </small>
                    </div>
                </div>

                {/* Anime Classification Prompts */}
                <div className="settings-card full-width">
                    <div className="card-header">
                        <h3>🆕 新老番专属写作大纲 (Anime-Specific SEO Prompts)</h3>
                        <p className="card-desc">自动根据素材判断为新番还是老番，并分别套用不同的高转化文章结构和语气。</p>
                    </div>
                    
                    <div className="multilang-prompts-grid" style={{ gridTemplateColumns: '1fr' }}>
                        <div className="form-group">
                            <label>🆕 新番专属提示词</label>
                            <textarea name="prompt_new_anime" rows="12" value={settings.prompt_new_anime || ''} onChange={handleChange} placeholder="新番采用注重放送时间、在线观看等高转化后缀的提示词..." />
                        </div>
                        <div className="form-group">
                            <label>🕰️ 老番专属提示词</label>
                            <textarea name="prompt_old_anime" rows="12" value={settings.prompt_old_anime || ''} onChange={handleChange} placeholder="老番采用唤醒情怀、深度解析等回顾向的提示词..." />
                        </div>
                    </div>
                </div>

                {/* Multi-language Prompts */}
                <div className="settings-card full-width">
                    <div className="card-header">
                        <h3>🌍 多语言专属 SEO 提示词 (Multilingual SEO Prompts)</h3>
                        <p className="card-desc">分别为不同语言定义独立的行文准则、语境风格与排版要求，消除机翻感。</p>
                    </div>
                    
                    <div className="multilang-prompts-grid">
                        <div className="form-group">
                            <label>🇨🇳 中文 (zh) 提示词</label>
                            <textarea name="prompt_zh" rows="3" value={settings.prompt_zh || ''} onChange={handleChange} placeholder="中文采用 B站/贴吧资讯风格..." />
                        </div>
                        <div className="form-group">
                            <label>🇺🇸 英文 (en) 提示词</label>
                            <textarea name="prompt_en" rows="3" value={settings.prompt_en || ''} onChange={handleChange} placeholder="英文采用 Sportskeeda 风格..." />
                        </div>
                        <div className="form-group">
                            <label>🇯🇵 日文 (ja) 提示词</label>
                            <textarea name="prompt_ja" rows="3" value={settings.prompt_ja || ''} onChange={handleChange} placeholder="日文符合日本御宅族习惯用语..." />
                        </div>
                        <div className="form-group">
                            <label>🇰🇷 韩文 (ko) 提示词</label>
                            <textarea name="prompt_ko" rows="3" value={settings.prompt_ko || ''} onChange={handleChange} placeholder="韩文符合韩国动漫论坛语境..." />
                        </div>
                    </div>
                </div>

                {/* Relational Content Rules */}
                <div className="settings-card full-width">
                    <div className="card-header">
                        <h3>🔗 图文联动规则 (Relational Settings)</h3>
                        <p className="card-desc">定义 SEO 文章生成后，如何将文章的核心要素无缝传递给画图模型，确保图文高度一致。</p>
                    </div>

                    <div className="form-group">
                        <label>联动参数提取规则</label>
                        <textarea
                            name="relational_rule"
                            rows="3"
                            value={settings.relational_rule}
                            onChange={handleChange}
                            placeholder="例如: Extract top 3 keywords from the article and append them to the image prompt."
                        />
                        <small className="help-text">（高级设置）这里的指令将作为一个中间桥梁 Prompt，告诉程序如何分析文章内容并生成精准的画图要素。</small>
                    </div>
                </div>

                {/* Token Usage Logs */}
                <div className="settings-card full-width">
                    <div className="card-header">
                        <h3>📊 AI 生成记录与 Token 消耗详情</h3>
                        <div style={{display:'flex', gap:'12px', alignItems:'center', flexWrap:'wrap'}}>
                            {lastRefreshed && (
                                <span style={{fontSize:'0.78rem', color:'#999'}}>
                                    最后更新: {lastRefreshed.toLocaleTimeString()}
                                </span>
                            )}
                            <label style={{display:'flex', alignItems:'center', gap:'6px', fontSize:'0.85rem', cursor:'pointer', userSelect:'none'}}>
                                <span
                                    style={{
                                        display:'inline-block', width:10, height:10, borderRadius:'50%',
                                        background: autoRefresh ? '#28a745' : '#aaa',
                                        boxShadow: autoRefresh ? '0 0 6px #28a74577' : 'none',
                                        animation: autoRefresh ? 'pulse 1.5s infinite' : 'none'
                                    }}
                                />
                                <input
                                    type="checkbox"
                                    checked={autoRefresh}
                                    onChange={e => setAutoRefresh(e.target.checked)}
                                    style={{display:'none'}}
                                />
                                {autoRefresh ? '实时更新中' : '自动刷新已暂停'}
                            </label>
                            <button className="action-btn" onClick={() => { setLoadingLogs(true); fetchUsageLogs(); }} disabled={loadingLogs}>
                                {loadingLogs ? '刷新中...' : '🔄 立即刷新'}
                            </button>
                        </div>
                    </div>
                    
                    <div style={{ display: 'flex', gap: '15px', marginTop: '15px', padding: '10px', background: 'var(--bg-dark)', borderRadius: '6px', border: '1px solid var(--border-color)' }}>
                        <select 
                            value={logFilterType} 
                            onChange={(e) => { setLogFilterType(e.target.value); setTimeout(() => fetchUsageLogs(), 0); }}
                            style={{ padding: '6px 12px', borderRadius: '4px', border: '1px solid var(--border-color)', background: 'var(--bg-card)', color: 'var(--text-primary)' }}
                        >
                            <option value="">全部类型 (All Types)</option>
                            <option value="text">文章生成 (Text)</option>
                            <option value="image">图像生成 (Image)</option>
                        </select>
                        <input 
                            type="text" 
                            placeholder="筛选模型 (如 gpt-4o)" 
                            value={logFilterModel}
                            onChange={(e) => setLogFilterModel(e.target.value)}
                            onBlur={() => fetchUsageLogs()}
                            onKeyDown={(e) => e.key === 'Enter' && fetchUsageLogs()}
                            style={{ padding: '6px 12px', borderRadius: '4px', border: '1px solid var(--border-color)', background: 'var(--bg-card)', color: 'var(--text-primary)' }}
                        />
                        <button className="action-btn" onClick={fetchUsageLogs} style={{ padding: '6px 12px' }}>筛选</button>
                    </div>

                    <div className="logs-table-container" style={{overflowX: 'auto', marginTop: '1rem'}}>
                        <table className="logs-table" style={{width: '100%', borderCollapse: 'collapse', fontSize: '0.9rem'}}>
                            <thead>
                                <tr style={{borderBottom: '2px solid #eee', textAlign: 'left'}}>
                                    <th style={{padding:'10px', minWidth:'150px'}}>时间 (Time)</th>
                                    <th style={{padding:'10px', minWidth:'120px'}}>模型 (Model)</th>
                                    <th style={{padding:'10px', minWidth:'120px'}}>消耗总计 (Tokens)</th>
                                    <th style={{padding:'10px'}}>输入 / 输出详情 (I/O Details)</th>
                                </tr>
                            </thead>
                            <tbody>
                                {usageLogs.length === 0 ? (
                                    <tr>
                                        <td colSpan="4" style={{textAlign: 'center', padding: '30px', color: '#888'}}>暂无使用记录 (No usage logs found)</td>
                                    </tr>
                                ) : usageLogs.map(log => {
                                    const isImage = log.total_tokens === -1
                                    return (
                                    <tr key={log.id} style={{borderBottom: '1px solid #eee'}}>
                                        <td style={{padding:'10px', whiteSpace:'nowrap', verticalAlign:'top'}}>
                                            {new Date(log.created_at).toLocaleString()}
                                        </td>
                                        <td style={{padding:'10px', verticalAlign:'top'}}>
                                            <strong>{log.model_name}</strong><br/>
                                            <span style={{
                                                fontSize:'0.75rem', padding:'2px 6px',
                                                borderRadius:'4px', marginTop:'4px', display:'inline-block',
                                                background: isImage ? 'rgba(255,107,53,0.12)' : 'rgba(14,165,233,0.12)',
                                                color: isImage ? '#ff6b35' : '#0ea5e9'
                                            }}>
                                                {isImage ? '🎨 图像生成' : '📝 文章生成'}
                                            </span>
                                        </td>
                                        <td style={{padding:'10px', verticalAlign:'top'}}>
                                            {isImage ? (
                                                <span style={{color:'#ff6b35', fontWeight:'bold', fontSize:'0.85rem'}}>
                                                    1 张图片
                                                </span>
                                            ) : (
                                                <div style={{display:'flex', flexDirection:'column', gap:'4px', fontSize:'0.85rem'}}>
                                                    <div style={{display:'flex', justifyContent:'space-between', gap:'10px'}}>
                                                        <span style={{color:'#666'}}>输入:</span> 
                                                        <strong style={{color:'#17a2b8'}}>{log.prompt_tokens}</strong>
                                                    </div>
                                                    <div style={{display:'flex', justifyContent:'space-between', gap:'10px'}}>
                                                        <span style={{color:'#666'}}>输出:</span> 
                                                        <strong style={{color:'#28a745'}}>{log.completion_tokens}</strong>
                                                    </div>
                                                    {log.cached_tokens > 0 && (
                                                        <div style={{display:'flex', justifyContent:'space-between', gap:'10px'}}>
                                                            <span style={{color:'#666'}}>缓存命中:</span>
                                                            <strong style={{color:'#7c3aed'}}>{log.cached_tokens}</strong>
                                                        </div>
                                                    )}
                                                    <div style={{display:'flex', justifyContent:'space-between', gap:'10px', borderTop:'1px solid #eee', paddingTop:'4px', marginTop:'2px'}}>
                                                        <span style={{color:'#333', fontWeight:'bold'}}>总计:</span> 
                                                        <strong style={{color:'#007bff'}}>{log.total_tokens}</strong>
                                                    </div>
                                                </div>
                                            )}
                                        </td>
                                        <td style={{padding:'10px', maxWidth:'500px'}}>
                                            {isImage && log.response_content && log.response_content.startsWith('/uploads/') && (
                                                <div style={{marginBottom:'10px'}}>
                                                    <img src={log.response_content} alt="Generated Preview" style={{maxWidth:'200px', borderRadius:'6px', border:'1px solid #ddd', boxShadow: '0 2px 4px rgba(0,0,0,0.1)'}} />
                                                </div>
                                            )}
                                            <details className="log-accordion">
                                                <summary>查看详细日志 (View Details)</summary>
                                                <div className="log-accordion-content">
                                                    <div style={{marginBottom:'10px'}}>
                                                        <div className="log-label">发送给 AI 的指令 (Prompt)</div>
                                                        <pre className="log-pre">{log.prompt_content}</pre>
                                                    </div>
                                                    <div>
                                                        <div className="log-label">AI 返回的结果 (Response)</div>
                                                        {isImage && log.response_content && log.response_content.startsWith('/uploads/') ? (
                                                            <div style={{marginTop:'8px', color:'#888', fontSize:'0.85rem'}}>
                                                                [图像已生成并在上方预览] (Path: {log.response_content})
                                                            </div>
                                                        ) : (
                                                            <pre className="log-pre">{log.response_content}</pre>
                                                        )}
                                                    </div>
                                                </div>
                                            </details>
                                        </td>
                                    </tr>
                                    )
                                })}

                            </tbody>
                        </table>
                    </div>
                </div>
            </div>
        </div>
    )
}

export default AISettings
