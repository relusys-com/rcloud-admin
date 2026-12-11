// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useState, type FormEvent } from 'react'
import { Link, useLocation, useNavigate } from 'react-router-dom'
import { api, ApiError } from '../api'
import { authMode, loginWithKeycloak, setBuiltinToken } from '../auth'
import Layout from '../components/Layout'

export default function AdminLogin() {
  const nav = useNavigate()
  const from = (useLocation().state as { from?: string } | null)?.from ?? '/admin/requests'
  const [username, setUsername] = useState('')
  const [password, setPassword] = useState('')
  const [err, setErr] = useState('')
  const [busy, setBusy] = useState(false)
  const [mode, setMode] = useState<'checking' | 'builtin'>('checking')

  // Keycloak mode has no password form: send the person to the realm's sign-in page.
  useEffect(() => {
    authMode().then((m) => (m === 'keycloak' ? loginWithKeycloak(from) : setMode('builtin')))
  }, [from])

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setErr('')
    try {
      const r = await api<{ token: string }>('/api/admin/login', { method: 'POST', body: JSON.stringify({ username, password }) })
      setBuiltinToken(r.token)
      nav(from, { replace: true })
    } catch (e) {
      setErr(e instanceof ApiError && e.status === 429 ? 'Too many attempts. Wait a minute.' : 'Invalid username or password.')
      setBusy(false)
    }
  }

  if (mode === 'checking') return <Layout><p className="text-slate-400">Redirecting to sign in...</p></Layout>

  return (
    <Layout>
      <h1 className="mb-1 text-2xl font-bold">Admin sign in</h1>
      <p className="mb-6 text-sm text-slate-400">ReLU ops team only. (Development sign-in: Keycloak is not configured.)</p>
      <form onSubmit={submit} className="rc-glass space-y-4 p-6">
        <div>
          <label className="label" htmlFor="u">Username</label>
          <input id="u" className="field" autoComplete="username" value={username} onChange={(e) => setUsername(e.target.value)} />
        </div>
        <div>
          <label className="label" htmlFor="p">Password</label>
          <input id="p" type="password" className="field" autoComplete="current-password" value={password} onChange={(e) => setPassword(e.target.value)} />
        </div>
        {err && <p className="err">{err}</p>}
        <div className="flex items-center gap-3">
          <button className="btn btn-primary" disabled={busy || !username || !password}>{busy ? 'Signing in...' : 'Sign in'}</button>
          <Link to="/onboard" className="btn btn-ghost">Back to register form</Link>
        </div>
      </form>
    </Layout>
  )
}
