const MIN_DESCRIPTION_LENGTH = 120
const MAX_DESCRIPTION_LENGTH = 160
const MAX_TITLE_LENGTH = 68

const CATEGORY_COPY = {
    zh: {
        新闻资讯: {
            title: '新闻资讯 - 动漫资讯与专题更新 | AnimePulse',
            description: 'AnimePulse 新闻资讯频道持续追踪动画企划、声优阵容、制作公司、预告片、档期变动、漫画改编、活动发布和行业动态，为动漫粉丝提供清晰可靠的每日资讯摘要与背景说明，并整理播出平台、作品看点和后续更新脉络，方便读者快速判断哪些消息值得继续关注。',
        },
        新番速报: {
            title: '新番速报 - 首播日期与预告片 | AnimePulse',
            description: 'AnimePulse 新番速报汇总即将开播动画的首播日期、官方视觉图、PV 预告、制作阵容、平台情报、剧集看点和追番提醒，帮助观众快速掌握本季新番重点。',
        },
        排行榜: {
            title: '动漫排行榜 - 人气作品与趋势榜单 | AnimePulse',
            description: 'AnimePulse 排行榜整理热门动画、人气角色、季度新番、粉丝讨论、作品趋势和榜单变化，以清晰排名与背景说明帮助读者发现值得关注的动漫内容，并补充热度来源、讨论焦点、上榜原因和后续观察方向。',
        },
        影视情报: {
            title: '影视情报 - 动画电影与预告更新 | AnimePulse',
            description: 'AnimePulse 影视情报聚焦动画电影、剧场版、真人改编、官方预告、视觉图发布、制作消息和上映动态，为影像内容爱好者提供及时更新与看点整理。',
        },
        漫画资讯: {
            title: '漫画资讯 - 连载与动画化消息 | AnimePulse',
            description: 'AnimePulse 漫画资讯追踪热门漫画连载、单行本发售、作者动态、动画化企划、改编情报和作品热度，帮助读者了解漫画作品后续发展与重点消息。',
        },
        游戏资讯: {
            title: '游戏资讯 - 动漫游戏与联动活动 | AnimePulse',
            description: 'AnimePulse 游戏资讯覆盖动漫改编游戏、手游更新、角色公开、联动活动、发售日期、版本内容和玩家关注话题，为粉丝提供简洁明了的资讯整理。',
        },
        经典老番: {
            title: '经典老番 - 怀旧动画与补番指南 | AnimePulse',
            description: 'AnimePulse 经典老番频道回顾值得重看的动画作品、角色魅力、时代背景、观看顺序、补番建议和作品影响，帮助新老粉丝重新发现经典动画。',
        },
        行业动态: {
            title: '行业动态 - 动画公司、活动与市场消息 | AnimePulse',
            description: 'AnimePulse 行业动态关注动画公司、制作人、声优、音乐发行、展会活动、周边商品、平台策略和市场趋势，为读者补充作品之外的产业信息。',
        },
    },
    en: {
        新闻资讯: {
            title: 'Anime News - Latest Industry Updates | AnimePulse',
            description: 'Read the latest anime news, production updates, casting reveals, trailer releases and industry coverage from AnimePulse, updated for global fans.',
        },
        新番速报: {
            title: 'New Anime Seasons - Premieres and Trailers | AnimePulse',
            description: 'Track new anime seasons, premiere dates, key visuals, official trailers, episode previews and streaming updates in one AnimePulse news hub.',
        },
        排行榜: {
            title: 'Anime Rankings - Popular Series and Charts | AnimePulse',
            description: 'Explore AnimePulse rankings for trending anime, character popularity, seasonal charts and fan discussion topics with clear editorial context.',
        },
        影视情报: {
            title: 'Anime Trailers and Screen News | AnimePulse',
            description: 'Follow anime trailers, film announcements, live-action updates, visual reveals and production news with concise AnimePulse coverage.',
        },
        漫画资讯: {
            title: 'Manga News - Releases and Adaptation Updates | AnimePulse',
            description: 'Catch up on manga serialization news, volume releases, adaptation announcements and creator updates curated for AnimePulse readers.',
        },
        游戏资讯: {
            title: 'Anime Game News - Releases and Events | AnimePulse',
            description: 'Discover anime game releases, mobile updates, crossover events, character reveals and launch coverage from AnimePulse.',
        },
        经典老番: {
            title: 'Classic Anime - Retro Reviews and Guides | AnimePulse',
            description: 'Revisit classic anime with AnimePulse retrospectives, viewing guides, character notes and context for long-running fan favorites.',
        },
        行业动态: {
            title: 'Anime Industry News - Studios, Events and Music | AnimePulse',
            description: 'Follow anime industry news including studio updates, events, music releases, creator stories, merchandise and market trends.',
        },
    },
}

function stripHtml(value = '') {
    return String(value).replace(/<[^>]+>/g, ' ')
}

function collapseWhitespace(value = '') {
    return String(value).replace(/\s+/g, ' ').trim()
}

export function normalizeMetaTitle(title = '', maxLength = MAX_TITLE_LENGTH) {
    const cleanTitle = collapseWhitespace(stripHtml(title))
    if (cleanTitle.length <= maxLength) return cleanTitle

    const siteSuffix = ' | AnimePulse'
    const hasSuffix = cleanTitle.endsWith(siteSuffix)
    const suffix = hasSuffix ? siteSuffix : ''
    const body = hasSuffix ? cleanTitle.slice(0, -siteSuffix.length) : cleanTitle
    const target = Math.max(24, maxLength - suffix.length - 1)
    const slice = body.slice(0, target + 1)
    const boundary = Math.max(slice.lastIndexOf(' '), slice.lastIndexOf(' - '), slice.lastIndexOf(': '))
    const trimmed = (boundary >= 30 ? slice.slice(0, boundary) : body.slice(0, target)).trim()

    return `${trimmed}…${suffix}`
}

function isMostlyChinese(value = '') {
    return /[\u4e00-\u9fff]/.test(value)
}

function clipAtSentence(value) {
    if (value.length <= MAX_DESCRIPTION_LENGTH) return value
    const slice = value.slice(0, MAX_DESCRIPTION_LENGTH + 1)
    const boundary = Math.max(
        slice.lastIndexOf('. '),
        slice.lastIndexOf('! '),
        slice.lastIndexOf('? '),
        slice.lastIndexOf('。'),
        slice.lastIndexOf('；'),
        slice.lastIndexOf('，')
    )
    if (boundary >= MIN_DESCRIPTION_LENGTH) {
        return slice.slice(0, boundary + 1).trim()
    }
    return `${slice.slice(0, MAX_DESCRIPTION_LENGTH - 1).trim()}…`
}

export function normalizeMetaDescription(description, {
    title = '',
    fallbackText = '',
    category = '',
} = {}) {
    const base = collapseWhitespace(stripHtml(description))
    const fallback = collapseWhitespace(stripHtml(fallbackText))
    const useChinese = isMostlyChinese([base, title, fallback, category].join(' '))
    const parts = []

    if (base) parts.push(base)
    if (base.length < MIN_DESCRIPTION_LENGTH && title) {
        parts.push(useChinese ? `本文聚焦${title}。` : `This AnimePulse article covers ${title}.`)
    }
    if (base.length < MIN_DESCRIPTION_LENGTH && category) {
        parts.push(useChinese ? `所属栏目：${category}。` : `Category: ${category}.`)
    }
    if (base.length < MIN_DESCRIPTION_LENGTH && fallback) {
        parts.push(fallback)
    }
    if (parts.length === 0) {
        parts.push(useChinese
            ? 'AnimePulse 提供动漫新闻、预告片更新、排行榜、作品评测和观看指南，帮助粉丝快速了解最新动画企划与行业动态。'
            : 'AnimePulse provides anime news, trailer updates, rankings, reviews and viewing guides for fans following the latest industry stories.')
    }

    let combined = collapseWhitespace(parts.join(' '))
    if (combined.length < MIN_DESCRIPTION_LENGTH) {
        combined = collapseWhitespace(useChinese
            ? `${combined} 获取动画开播日期、制作阵容、官方视觉图、剧情看点、行业消息和粉丝讨论重点。`
            : `${combined} Get concise context on anime releases, trailers, production updates, rankings and fan discussion from AnimePulse.`)
    }
    return clipAtSentence(combined)
}

export function buildCategorySeoMeta({
    category = '',
    label = '',
    englishTitle = '',
    lang = 'en',
} = {}) {
    const copy = CATEGORY_COPY[lang]?.[category] || CATEGORY_COPY.en[category]
    if (copy) return copy

    const display = lang === 'zh'
        ? (label || category || '动漫资讯')
        : (englishTitle || label || category || 'Anime News')
    return {
        title: lang === 'zh'
            ? `${display} - 动漫资讯与专题更新 | AnimePulse`
            : `${display} - Anime News and Updates | AnimePulse`,
        description: normalizeMetaDescription('', {
            title: display,
            category: display,
            fallbackText: lang === 'zh'
                ? `浏览 AnimePulse 关于${display}的报道，包括动漫新闻、预告片、排行榜、评测、发售日期和粉丝关注的背景信息。`
                : `Browse AnimePulse coverage for ${display}, including anime news, trailers, rankings, reviews, release dates and fan-focused context.`,
        }),
    }
}
