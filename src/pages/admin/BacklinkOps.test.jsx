import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

describe('Backlink outreach admin integration', () => {
  it('adds a protected admin route and sidebar entry', () => {
    const appSource = readFileSync(resolve('src/App.jsx'), 'utf8')
    const layoutSource = readFileSync(resolve('src/components/AdminLayout.jsx'), 'utf8')

    expect(appSource).toContain("const BacklinkOps = lazy(() => import('./pages/admin/BacklinkOps'))")
    expect(appSource).toContain('path="backlinks"')
    expect(layoutSource).toContain('to="/admin/backlinks"')
    expect(layoutSource).toContain('Backlink Outreach')
  })

  it('uses the backlink admin API endpoints', () => {
    const pageSource = readFileSync(resolve('src/pages/admin/BacklinkOps.jsx'), 'utf8')

    expect(pageSource).toContain('/api/admin/backlinks/config')
    expect(pageSource).toContain('/api/admin/backlinks/candidates')
    expect(pageSource).toContain('/api/admin/backlinks/generate')
    expect(pageSource).toContain('/api/admin/backlinks/campaigns')
    expect(pageSource).toContain('/publish')
    expect(pageSource).toContain('lang=zh')
  })

  it('does not preselect any external publishing platform', () => {
    const pageSource = readFileSync(resolve('src/pages/admin/BacklinkOps.jsx'), 'utf8')

    expect(pageSource).toContain('const DEFAULT_PLATFORMS = []')
  })
})
