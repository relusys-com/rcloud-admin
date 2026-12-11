// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { getToken, logout } from './auth'

export class ApiError extends Error {
  constructor(public status: number, public detail: unknown) {
    super(typeof detail === 'string' ? detail : 'Request failed')
  }
}

export const SIGN_IN_AGAIN = 'Please sign in again and press Approve.'

/** `keepPage`: on a 401 do not leave the page (the caller shows SIGN_IN_AGAIN and what the operator typed stays on screen). */
export async function api<T>(path: string, init: RequestInit = {}, auth = false, keepPage = false): Promise<T> {
  const headers = new Headers(init.headers)
  if (init.body) headers.set('content-type', 'application/json')
  if (auth) {
    const t = await getToken()
    if (t) headers.set('authorization', `Bearer ${t}`)
  }
  const res = await fetch(path, { ...init, headers })
  const body = await res.json().catch(() => ({}))
  if (res.status === 401 && auth && keepPage) throw new ApiError(401, SIGN_IN_AGAIN)
  if (res.status === 401 && auth) { await logout(); throw new ApiError(401, 'Session expired') }
  if (!res.ok) throw new ApiError(res.status, body.detail ?? res.statusText)
  return body as T
}
