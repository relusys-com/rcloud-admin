// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
// Admin sign-in. The backend says which mode it is in (/api/auth/config):
//   keycloak  OIDC authorization code flow with PKCE (S256) against the configured realm. The browser holds a short-lived ACCESS TOKEN for the
//             admin API: no password and no client secret (the client is public). When Keycloak also hands out a refresh token, it is used only to renew
//             the access token quietly shortly before it runs out (see getToken); it stays in this tab's sessionStorage and is never sent to the portal.
//   builtin   the development-only shared-password login (POST /api/admin/login).
import { UserManager, WebStorageStateStore, type User } from 'oidc-client-ts'

export interface AuthConfig {
  mode: 'keycloak' | 'builtin'
  issuer?: string
  client_id?: string
}

const BUILTIN_KEY = 'portal_admin_token'
let cfg: AuthConfig | null = null
let mgr: UserManager | null = null

export async function loadConfig(): Promise<AuthConfig> {
  if (cfg) return cfg
  try {
    const r = await fetch('/api/auth/config', { cache: 'no-store' })
    const j = await r.json()
    cfg = j?.mode === 'keycloak' && typeof j.issuer === 'string' && typeof j.client_id === 'string' ? j : { mode: 'builtin' }
  } catch {
    cfg = { mode: 'builtin' }
  }
  return cfg!
}

async function manager(): Promise<UserManager | null> {
  const c = await loadConfig()
  if (c.mode !== 'keycloak') return null
  if (!mgr) {
    mgr = new UserManager({
      authority: c.issuer!,
      client_id: c.client_id!,
      redirect_uri: `${window.location.origin}/auth/callback`,
      post_logout_redirect_uri: `${window.location.origin}/onboard`,
      response_type: 'code', // the code flow; PKCE with S256 is applied automatically
      scope: 'openid profile',
      automaticSilentRenew: false,
      // sessionStorage: the session ends when the tab closes. Never localStorage, which outlives the tab and is shared across tabs.
      userStore: new WebStorageStateStore({ store: window.sessionStorage }),
      stateStore: new WebStorageStateStore({ store: window.sessionStorage }),
    })
  }
  return mgr
}

async function currentUser(): Promise<User | null> {
  const m = await manager()
  if (!m) return null
  const u = await m.getUser()
  return u && !u.expired ? u : null
}

const RENEW_WITHIN_SECONDS = 60 // an access token with less than this left is renewed before it is used

/** Renew the operator's sign-in quietly. Only when Keycloak gave this tab a refresh token: with none there is nothing to renew with, so this returns
 *  false at once (no hidden frame, no redirect) and the caller shows "Please sign in again". Never throws. */
async function renew(m: UserManager): Promise<User | null> {
  try {
    const u = await m.getUser()
    if (!u?.refresh_token) return null
    return await m.signinSilent()
  } catch {
    return null
  }
}

export async function getToken(): Promise<string | null> {
  const c = await loadConfig()
  if (c.mode !== 'keycloak') return sessionStorage.getItem(BUILTIN_KEY)
  const m = await manager()
  if (!m) return null
  const u = await m.getUser()
  if (u && !u.expired && (u.expires_in ?? 0) > RENEW_WITHIN_SECONDS) return u.access_token
  const renewed = await renew(m)
  if (renewed && !renewed.expired) return renewed.access_token
  return u && !u.expired ? u.access_token : null // renewal was not possible: use what is left, if anything
}

export async function isAuthenticated(): Promise<boolean> {
  return !!(await getToken())
}

export async function authMode(): Promise<'keycloak' | 'builtin'> {
  return (await loadConfig()).mode
}

/** The name to show for the signed-in operator (Keycloak mode), or '' */
export async function operatorName(): Promise<string> {
  const u = await currentUser()
  return (u?.profile?.preferred_username as string | undefined) || (u?.profile?.email as string | undefined) || ''
}

/** Only a same-site path may be returned to after sign-in: never an absolute URL, so the callback cannot be turned into an open redirect. */
export function safeReturnPath(p: unknown): string {
  return typeof p === 'string' && /^\/(?!\/)[^\s\\]*$/.test(p) && p.startsWith('/admin') ? p : '/admin/requests'
}

export async function loginWithKeycloak(returnTo: string): Promise<void> {
  const m = await manager()
  if (m) await m.signinRedirect({ state: { returnTo: safeReturnPath(returnTo) } })
}

export async function finishKeycloakLogin(): Promise<string> {
  const m = await manager()
  if (!m) throw new Error('Keycloak sign-in is not enabled')
  const u = await m.signinRedirectCallback()
  const s = u.state as { returnTo?: string } | undefined
  return safeReturnPath(s?.returnTo)
}

export const setBuiltinToken = (t: string) => sessionStorage.setItem(BUILTIN_KEY, t)

/** Drop the local session without leaving the page (used when the person goes back to the public pages). */
export async function clearToken(): Promise<void> {
  sessionStorage.removeItem(BUILTIN_KEY)
  const m = await manager()
  if (m) await m.removeUser()
}

export async function logout(): Promise<void> {
  const c = await loadConfig()
  if (c.mode === 'keycloak') {
    const m = await manager()
    if (m) {
      try { await m.signoutRedirect() } catch { await m.removeUser(); window.location.href = '/onboard' }
      return
    }
  }
  sessionStorage.removeItem(BUILTIN_KEY)
  window.location.href = '/admin/login'
}
