// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useState, type ReactNode } from 'react'
import { Navigate, Route, Routes, useLocation, useNavigate } from 'react-router-dom'
import { authMode, clearToken, finishKeycloakLogin, isAuthenticated, loginWithKeycloak } from './auth'
import AdminFeatures from './pages/AdminFeatures'
import AdminLogin from './pages/AdminLogin'
import AdminDecision from './pages/AdminDecision'
import ConfirmEmail from './pages/ConfirmEmail'
import AdminRequests from './pages/AdminRequests'
import Onboard from './pages/Onboard'
import Submitted from './pages/Submitted'

function RequireAuth({ children }: { children: ReactNode }) {
  const loc = useLocation()
  const [state, setState] = useState<'checking' | 'ok' | 'login'>('checking')
  useEffect(() => {
    let live = true
    ;(async () => {
      if (await isAuthenticated()) { if (live) setState('ok'); return }
      // Keycloak mode: go straight to the realm's own sign-in page (leaves this page). Built-in mode: the development form.
      if ((await authMode()) === 'keycloak') await loginWithKeycloak(loc.pathname + loc.search)
      else if (live) setState('login')
    })()
    return () => { live = false }
  }, [loc.pathname, loc.search])
  if (state === 'login') return <Navigate to="/admin/login" replace state={{ from: loc.pathname + loc.search }} />
  return state === 'ok' ? <>{children}</> : <p className="p-10 text-slate-400">Signing in...</p>
}

/** Where Keycloak sends the browser back to with a one-time code. Completes the sign-in, then goes to the page the person wanted. */
function Callback() {
  const nav = useNavigate()
  const [err, setErr] = useState(false)
  useEffect(() => {
    finishKeycloakLogin().then((to) => nav(to, { replace: true })).catch(() => setErr(true))
  }, [nav])
  return err
    ? <p className="p-10 text-amber-400">Sign-in did not complete. <a className="underline" href="/admin/requests">Try again</a> or <a className="underline" href="/onboard">go back</a>.</p>
    : <p className="p-10 text-slate-400">Completing sign-in...</p>
}

export default function App() {
  const { pathname } = useLocation()
  // Leaving the admin area (e.g. to the register form) ends the admin session.
  useEffect(() => { if (!pathname.startsWith('/admin') && !pathname.startsWith('/auth')) void clearToken() }, [pathname])
  return (
    <Routes>
      <Route path="/" element={<Navigate to="/onboard" replace />} />
      <Route path="/onboard" element={<Onboard />} />
      <Route path="/onboard/submitted" element={<Submitted />} />
      <Route path="/onboard/confirm" element={<ConfirmEmail />} />
      <Route path="/auth/callback" element={<Callback />} />
      <Route path="/admin/login" element={<AdminLogin />} />
      <Route path="/admin/requests" element={<RequireAuth><AdminRequests /></RequireAuth>} />
      <Route path="/admin/features" element={<RequireAuth><AdminFeatures /></RequireAuth>} />
      <Route path="/admin/decision" element={<RequireAuth><AdminDecision /></RequireAuth>} />
    </Routes>
  )
}
