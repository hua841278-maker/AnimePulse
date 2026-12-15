import { act, renderHook } from '@testing-library/react'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { MASCOT_MIN_DELAY_MS, useDelayedMascot } from './useDelayedMascot'

describe('useDelayedMascot', () => {
    beforeEach(() => {
        vi.useFakeTimers()
        vi.stubGlobal('requestAnimationFrame', (cb) => window.setTimeout(() => cb(performance.now()), 0))
        vi.stubGlobal('cancelAnimationFrame', (id) => window.clearTimeout(id))
        vi.stubGlobal('requestIdleCallback', (cb) => window.setTimeout(() => cb({
            didTimeout: false,
            timeRemaining: () => 50,
        }), 0))
        vi.stubGlobal('cancelIdleCallback', (id) => window.clearTimeout(id))
    })

    afterEach(() => {
        vi.useRealTimers()
        vi.unstubAllGlobals()
    })

    it('keeps the mascot hidden until the public content has had time to render', () => {
        const { result } = renderHook(() => useDelayedMascot('/zh/post/test'))

        expect(result.current).toBe(false)

        act(() => {
            vi.advanceTimersByTime(MASCOT_MIN_DELAY_MS - 1)
        })

        expect(result.current).toBe(false)

        act(() => {
            vi.advanceTimersByTime(1)
            vi.runOnlyPendingTimers()
        })

        expect(result.current).toBe(true)
    })

    it('restarts the delay when the visitor changes route', () => {
        const { result, rerender } = renderHook(
            ({ path }) => useDelayedMascot(path),
            { initialProps: { path: '/zh' } },
        )

        act(() => {
            vi.advanceTimersByTime(MASCOT_MIN_DELAY_MS)
            vi.runOnlyPendingTimers()
        })
        expect(result.current).toBe(true)

        rerender({ path: '/zh/post/slow-cold-start' })
        expect(result.current).toBe(false)

        act(() => {
            vi.advanceTimersByTime(MASCOT_MIN_DELAY_MS - 1)
            vi.runOnlyPendingTimers()
        })

        expect(result.current).toBe(false)
    })
})
