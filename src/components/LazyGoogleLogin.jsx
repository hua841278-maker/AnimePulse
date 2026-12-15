import { useEffect, useState } from 'react'
import './LazyGoogleLogin.css'

const clientId = import.meta.env.VITE_GOOGLE_CLIENT_ID || ''

export default function LazyGoogleLogin({
  onSuccess,
  onError,
  buttonLabel = 'Sign in with Google',
  loadingLabel = 'Loading Google...',
  buttonClassName = '',
  wrapperClassName = '',
  ...googleLoginProps
}) {
  const [activated, setActivated] = useState(false)
  const [googleAuth, setGoogleAuth] = useState(null)
  const [loadError, setLoadError] = useState('')

  useEffect(() => {
    if (!activated || googleAuth || loadError) return undefined

    let cancelled = false
    import('@react-oauth/google')
      .then((mod) => {
        if (!cancelled) {
          setGoogleAuth({
            GoogleOAuthProvider: mod.GoogleOAuthProvider,
            GoogleLogin: mod.GoogleLogin,
          })
        }
      })
      .catch(() => {
        if (!cancelled) {
          setLoadError('Google sign-in is unavailable. Please try again later.')
          if (onError) onError()
        }
      })

    return () => {
      cancelled = true
    }
  }, [activated, googleAuth, loadError, onError])

  if (!activated) {
    return (
      <button
        type="button"
        className={`lazy-google-login-button ${buttonClassName}`.trim()}
        onClick={() => setActivated(true)}
        aria-label={buttonLabel}
      >
        <span className="lazy-google-login-mark">G</span>
        <span>{buttonLabel}</span>
      </button>
    )
  }

  if (loadError || !clientId) {
    return (
      <button
        type="button"
        className={`lazy-google-login-button ${buttonClassName}`.trim()}
        disabled
      >
        <span className="lazy-google-login-mark">G</span>
        <span>{loadError || 'Google sign-in is not configured.'}</span>
      </button>
    )
  }

  if (!googleAuth) {
    return (
      <button
        type="button"
        className={`lazy-google-login-button ${buttonClassName}`.trim()}
        disabled
      >
        <span className="lazy-google-login-mark">G</span>
        <span>{loadingLabel}</span>
      </button>
    )
  }

  const { GoogleOAuthProvider, GoogleLogin } = googleAuth

  return (
    <div className={wrapperClassName}>
      <GoogleOAuthProvider clientId={clientId}>
        <GoogleLogin
          onSuccess={onSuccess}
          onError={onError}
          {...googleLoginProps}
        />
      </GoogleOAuthProvider>
    </div>
  )
}
