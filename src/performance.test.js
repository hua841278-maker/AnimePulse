import { readFileSync } from 'node:fs'
import { describe, expect, it } from 'vitest'

describe('public performance defaults', () => {
  it('does not load Google OAuth or Google Fonts on the initial app shell', () => {
    const main = readFileSync('src/main.jsx', 'utf8')
    const css = readFileSync('src/index.css', 'utf8')

    expect(main).not.toContain('GoogleOAuthProvider')
    expect(css).not.toContain('fonts.googleapis.com')
    expect(css).not.toContain('@import url(')
  })
})
