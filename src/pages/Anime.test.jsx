import { describe, expect, it } from 'vitest'
import { getAnimeRobots } from './Anime'

describe('Anime page robots', () => {
    it('only noindexes after loading completes with an empty source list', () => {
        expect(getAnimeRobots(true, [])).toBe('')
        expect(getAnimeRobots(false, [{ mal_id: 1 }])).toBe('')
        expect(getAnimeRobots(false, [])).toBe('noindex, follow')
    })
})
