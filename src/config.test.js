import { describe, expect, it } from 'vitest'
import { resolveApiBase } from './config.js'

describe('API_BASE', () => {
  it('uses localhost only during development when VITE_API_BASE is unset', () => {
    expect(resolveApiBase({ DEV: true })).toBe('http://localhost:3001')
  })

  it('uses same-origin API calls in production when VITE_API_BASE is unset', async () => {
    expect(resolveApiBase({ DEV: false })).toBe('')
  })

  it('honors an explicit VITE_API_BASE override', () => {
    expect(resolveApiBase({ DEV: false, VITE_API_BASE: 'https://api.example.com' })).toBe('https://api.example.com')
  })
})
