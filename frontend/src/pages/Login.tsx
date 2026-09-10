import { useState, type FormEvent } from 'react'
import { api, ApiError } from '../api/client'
import { useSession } from '../session'

export default function Login() {
  const { signIn } = useSession()
  const [mode, setMode] = useState<'login' | 'register'>('login')
  const [email, setEmail] = useState('')
  const [password, setPassword] = useState('')
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const user = mode === 'login'
        ? await api.login(email, password)
        : await api.register(email, password)
      signIn(user)
    } catch (err) {
      setError(err instanceof ApiError ? err.message : 'Something went wrong')
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="auth-wrap">
      <h1 style={{ marginBottom: 4 }}>DigiCloset</h1>
      <p className="muted" style={{ marginTop: 0, marginBottom: 24 }}>
        Your wardrobe, digitised.
      </p>

      <form className="stack" onSubmit={submit}>
        <label>
          <span className="sr-only">Email</span>
          <input
            type="email"
            inputMode="email"
            autoComplete="email"
            placeholder="Email"
            value={email}
            onChange={(e) => setEmail(e.target.value)}
            required
          />
        </label>
        <label>
          <span className="sr-only">Password</span>
          <input
            type="password"
            autoComplete={mode === 'login' ? 'current-password' : 'new-password'}
            placeholder="Password"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            minLength={8}
            required
          />
        </label>

        {error && <div className="error">{error}</div>}

        <button className="btn btn-primary btn-block" disabled={busy}>
          {busy ? <span className="spinner" /> : mode === 'login' ? 'Sign in' : 'Create account'}
        </button>
      </form>

      <p className="center muted" style={{ marginTop: 20 }}>
        {mode === 'login' ? 'No account yet?' : 'Already have an account?'}{' '}
        <button
          type="button"
          className="chip"
          onClick={() => { setMode(mode === 'login' ? 'register' : 'login'); setError(null) }}
        >
          {mode === 'login' ? 'Register' : 'Sign in'}
        </button>
      </p>
      {mode === 'register' && (
        <p className="muted center" style={{ fontSize: 13 }}>
          Passwords need at least 8 characters.
        </p>
      )}
    </div>
  )
}
