import { readFileSync } from 'node:fs'
import { resolve } from 'node:path'
import { describe, expect, it } from 'vitest'

describe('AI settings routing controls', () => {
  it('exposes separate Flash and Pro model settings', () => {
    const source = readFileSync(resolve('src/pages/admin/AISettings.jsx'), 'utf8')

    expect(source).toContain('name="text_flash_model"')
    expect(source).toContain('name="text_pro_model"')
    expect(source).toContain('deepseek-ai/DeepSeek-V4-Flash')
    expect(source).toContain('deepseek-ai/DeepSeek-V4-Pro')
  })
})
