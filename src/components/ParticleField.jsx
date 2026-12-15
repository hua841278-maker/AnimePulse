import { useEffect, useRef } from 'react'
import './ParticleField.css'

/**
 * Lightweight canvas-based particle field.
 * Renders floating neon dots that drift and connect when near.
 */
function ParticleField() {
    const canvasRef = useRef(null)

    useEffect(() => {
        const canvas = canvasRef.current
        if (!canvas) return
        const ctx = canvas.getContext('2d')

        let animId
        let particles = []
        const PARTICLE_COUNT = 55
        const MAX_DIST = 120
        const COLORS = ['#ff6b35', '#8b5cf6', '#38bdf8', '#facc15']

        function resize() {
            canvas.width = canvas.offsetWidth
            canvas.height = canvas.offsetHeight
        }

        class Particle {
            constructor() {
                this.reset()
            }
            reset() {
                this.x = Math.random() * canvas.width
                this.y = Math.random() * canvas.height
                this.vx = (Math.random() - 0.5) * 0.4
                this.vy = (Math.random() - 0.5) * 0.4
                this.r = Math.random() * 2 + 0.8
                this.color = COLORS[Math.floor(Math.random() * COLORS.length)]
                this.alpha = Math.random() * 0.5 + 0.2
                this.pulse = Math.random() * Math.PI * 2
                this.pulseSpeed = 0.02 + Math.random() * 0.02
            }
            update() {
                this.x += this.vx
                this.y += this.vy
                this.pulse += this.pulseSpeed
                if (this.x < -10 || this.x > canvas.width + 10 ||
                    this.y < -10 || this.y > canvas.height + 10) {
                    this.reset()
                }
            }
            draw() {
                const displayAlpha = this.alpha * (0.7 + 0.3 * Math.sin(this.pulse))
                ctx.beginPath()
                ctx.arc(this.x, this.y, this.r, 0, Math.PI * 2)
                ctx.fillStyle = this.color
                ctx.globalAlpha = displayAlpha
                ctx.fill()
                ctx.globalAlpha = 1
            }
        }

        function init() {
            resize()
            particles = Array.from({ length: PARTICLE_COUNT }, () => new Particle())
        }

        function connectParticles() {
            for (let i = 0; i < particles.length; i++) {
                for (let j = i + 1; j < particles.length; j++) {
                    const a = particles[i], b = particles[j]
                    const dx = a.x - b.x, dy = a.y - b.y
                    const dist = Math.sqrt(dx * dx + dy * dy)
                    if (dist < MAX_DIST) {
                        ctx.beginPath()
                        ctx.moveTo(a.x, a.y)
                        ctx.lineTo(b.x, b.y)
                        const opacity = (1 - dist / MAX_DIST) * 0.12
                        ctx.strokeStyle = a.color
                        ctx.globalAlpha = opacity
                        ctx.lineWidth = 0.6
                        ctx.stroke()
                        ctx.globalAlpha = 1
                    }
                }
            }
        }

        function animate() {
            ctx.clearRect(0, 0, canvas.width, canvas.height)
            particles.forEach(p => { p.update(); p.draw() })
            connectParticles()
            animId = requestAnimationFrame(animate)
        }

        const ro = new ResizeObserver(resize)
        ro.observe(canvas)

        init()
        animate()

        return () => {
            cancelAnimationFrame(animId)
            ro.disconnect()
        }
    }, [])

    return <canvas ref={canvasRef} className="particle-field" aria-hidden="true" />
}

export default ParticleField
