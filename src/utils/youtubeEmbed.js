export function buildYouTubeEmbedUrl(rawUrl, origin) {
    if (!rawUrl) return ''

    let embedUrl = rawUrl.replace('youtube-nocookie.com', 'youtube.com')
    const params = new URLSearchParams(embedUrl.includes('?') ? embedUrl.split('?')[1] : '')

    params.set('autoplay', params.get('autoplay') || '1')
    params.set('mute', params.get('mute') || '1')
    params.set('enablejsapi', params.get('enablejsapi') || '1')
    if (origin && !params.get('origin')) {
        params.set('origin', origin)
    }

    const baseUrl = embedUrl.split('?')[0]
    return `${baseUrl}?${params.toString()}`
}

export function getYouTubeId(url) {
    if (!url) return null
    const match = url.match(/(?:embed\/|v=|youtu\.be\/)([^?&/]+)/)
    return match ? match[1] : null
}
