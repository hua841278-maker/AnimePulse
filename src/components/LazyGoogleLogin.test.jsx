import { fireEvent, render, screen } from '@testing-library/react'
import { afterAll, beforeAll, describe, expect, it, vi } from 'vitest'

let LazyGoogleLogin

beforeAll(async () => {
  vi.stubEnv('VITE_GOOGLE_CLIENT_ID', 'local-test-fixture.apps.googleusercontent.com')
  const component = await import('./LazyGoogleLogin')
  LazyGoogleLogin = component.default
})

afterAll(() => vi.unstubAllEnvs())

describe('LazyGoogleLogin', () => {
  it('renders a local button before loading Google Identity', () => {
    render(<LazyGoogleLogin onSuccess={() => {}} onError={() => {}} />)

    const button = screen.getByRole('button', { name: /google/i })
    expect(button).toBeInTheDocument()
    expect(screen.queryByText(/loading/i)).not.toBeInTheDocument()
  })

  it('shows a loading state only after the user asks to sign in', () => {
    render(<LazyGoogleLogin onSuccess={() => {}} onError={() => {}} />)

    fireEvent.click(screen.getByRole('button', { name: /google/i }))

    expect(screen.getByText(/loading/i)).toBeInTheDocument()
  })
})
