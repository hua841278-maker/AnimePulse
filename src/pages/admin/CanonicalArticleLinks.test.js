import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

const sourceFiles = [
  'src/pages/admin/ManageArticles.jsx',
  'src/pages/admin/Content.jsx',
  'automation/seo_indexer.py',
  'automation/ssr_renderer.py',
]

describe('canonical article URL generation', () => {
  it('does not generate bare /post article URLs outside the legacy redirect route', () => {
    const bareArticleUrlPatterns = [
      /href=\{`\/post\//,
      /href="\/post\//,
      /to=\{`\/post\//,
      /to="\/post\//,
      /SITE_URL\}\/post\//,
      /SITE_URL\}\/post\/\{/,
      /example\.com\/post\//,
      /else f"\/post\//,
      /else f"\{SITE_URL\}\/post\//,
    ]

    for (const file of sourceFiles) {
      const source = readFileSync(resolve(file), 'utf8')

      for (const pattern of bareArticleUrlPatterns) {
        expect(source, `${file} should only emit localized article URLs`).not.toMatch(pattern)
      }
    }
  })
})
