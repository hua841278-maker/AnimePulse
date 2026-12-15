import { render, screen } from '@testing-library/react'
import { describe, expect, it, vi, beforeEach, afterEach } from 'vitest'
import ChibiMascot from './ChibiMascot'

describe('ChibiMascot', () => {
  beforeEach(() => {
    vi.spyOn(window, 'requestAnimationFrame').mockImplementation(() => 1)
    vi.spyOn(window, 'cancelAnimationFrame').mockImplementation(() => {})
  })

  afterEach(() => {
    vi.restoreAllMocks()
  })

  it('does not request the heavy mascot image on the initial render', () => {
    render(<ChibiMascot isDragging={false} clickTrigger={0} expressionState="idle" />)

    expect(screen.queryByAltText('Chibi Mascot')).not.toBeInTheDocument()
    expect(screen.getByTestId('chibi-mascot-placeholder')).toBeInTheDocument()
  })
})
