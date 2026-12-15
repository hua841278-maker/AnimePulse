import { useEffect, useState } from 'react'

export const MASCOT_MIN_DELAY_MS = 12000
const MASCOT_IDLE_TIMEOUT_MS = 8000

export function useDelayedMascot(routeKey, disabled = false) {
    const [showMascot, setShowMascot] = useState(false)

    useEffect(() => {
        setShowMascot(false)
        if (disabled) return undefined

        let delayId
        let idleId
        let cancelled = false

        delayId = window.setTimeout(() => {
            if (cancelled) return

            const schedule = window.requestIdleCallback || ((cb) => window.setTimeout(cb, 2500))
            idleId = schedule(() => {
                if (!cancelled) setShowMascot(true)
            }, { timeout: MASCOT_IDLE_TIMEOUT_MS })
        }, MASCOT_MIN_DELAY_MS)

        return () => {
            cancelled = true
            window.clearTimeout(delayId)
            if (idleId) {
                const cancel = window.cancelIdleCallback || window.clearTimeout
                cancel(idleId)
            }
        }
    }, [routeKey, disabled])

    return showMascot
}
