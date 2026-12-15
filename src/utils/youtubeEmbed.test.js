import { describe, expect, it } from 'vitest'
import { buildYouTubeEmbedUrl, getYouTubeId } from './youtubeEmbed'

describe('youtube embed helpers', () => {
  it('adds player parameters required by the embedded player', () => {
    const url = buildYouTubeEmbedUrl(
      'https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ',
      'https://example.com'
    )

    expect(url).toContain('https://www.youtube.com/embed/dQw4w9WgXcQ')
    expect(url).toContain('autoplay=1')
    expect(url).toContain('mute=1')
    expect(url).toContain('enablejsapi=1')
    expect(url).toContain('origin=https%3A%2F%2Fexample.com')
  })

  it('extracts IDs from common YouTube URLs', () => {
    expect(getYouTubeId('https://www.youtube.com/embed/dQw4w9WgXcQ?autoplay=1')).toBe('dQw4w9WgXcQ')
    expect(getYouTubeId('https://www.youtube.com/watch?v=dQw4w9WgXcQ')).toBe('dQw4w9WgXcQ')
    expect(getYouTubeId('https://youtu.be/dQw4w9WgXcQ')).toBe('dQw4w9WgXcQ')
  })
})
