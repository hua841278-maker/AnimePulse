import { useEffect, useRef, useState, useCallback } from 'react'

/**
 * useScrollReveal
 * Adds a "visible" class to the referenced container (and optionally staggered children)
 * when the element scrolls into the viewport.
 *
 * @param {Object} options
 * @param {string}  options.selector        - Child selector to stagger (optional)
 * @param {number}  options.threshold       - IntersectionObserver threshold (default 0.1)
 * @param {number}  options.staggerDelay    - ms between each staggered child (default 80)
 * @param {boolean} options.once            - Only trigger once (default true)
 * @param {Array}   options.dependencies    - Array of variables to re-trigger observer (e.g. data arrays)
 */
export function useScrollReveal({
    selector = null,
    threshold = 0.1,
    staggerDelay = 80,
    once = true,
    dependencies = [],
} = {}) {
    const [node, setNode] = useState(null)
    const observer = useRef(null)

    const ref = useCallback((el) => {
        setNode(el)
    }, [])

    useEffect(() => {
        if (!node) return

        if (observer.current) observer.current.disconnect()

        observer.current = new IntersectionObserver(
            ([entry]) => {
                if (entry.isIntersecting) {
                    node.classList.add('reveal-visible')

                    if (selector) {
                        const children = node.querySelectorAll(selector)
                        children.forEach((child, i) => {
                            setTimeout(() => {
                                child.classList.add('reveal-visible')
                            }, i * staggerDelay)
                        })
                    }

                    if (once) observer.current.unobserve(node)
                } else if (!once) {
                    node.classList.remove('reveal-visible')
                    if (selector) {
                        node.querySelectorAll(selector).forEach(child => {
                            child.classList.remove('reveal-visible')
                        })
                    }
                }
            },
            { threshold: 0, rootMargin: '50px' }
        )

        observer.current.observe(node)
        return () => {
            if (observer.current) observer.current.disconnect()
        }
    }, [node, selector, threshold, staggerDelay, once, ...dependencies])

    return ref
}

export default useScrollReveal
