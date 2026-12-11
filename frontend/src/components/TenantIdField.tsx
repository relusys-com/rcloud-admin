// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api'

// The same shape as the engine's rule (rcloud-engine app/tenant_identity.py). This only saves a round trip: the backend checks again.
const RE = /^[a-z][a-z0-9-]{1,29}$/

/** Instant, local part of the check. Returns a reason, or '' when the shape is fine (reserved and taken names are the server's call). */
export function localReason(v: string): string {
  if (!v) return ''
  if (!RE.test(v)) return "2-30 characters: lowercase letters, digits and '-', starting with a letter"
  if (v.endsWith('-') || v.includes('--')) return "must not end with '-' or contain '--'"
  return ''
}

interface Props {
  value: string
  onChange: (v: string) => void
  requestRef: string
  /** Called with true only once the server has said this id is acceptable, so the page can keep Approve disabled until then. */
  onValid: (ok: boolean) => void
  disabled?: boolean
}

/** The tenant id (slug) ops choose at review: becomes the Keycloak realm, the tenant-<id> group and <id>.t.relucloud.in. Not normalised. */
export default function TenantIdField({ value, onChange, requestRef, onValid, disabled }: Props) {
  const [reason, setReason] = useState('')
  const [checking, setChecking] = useState(false)
  const seq = useRef(0)

  useEffect(() => {
    const mine = ++seq.current
    const local = localReason(value)
    if (!value || local) {
      setReason(local)
      setChecking(false)
      onValid(false)
      return
    }
    setChecking(true)
    onValid(false)
    const t = setTimeout(async () => {
      try {
        const r = await api<{ ok: boolean; reason: string }>(`/api/admin/tenant-id-check?tenant_id=${encodeURIComponent(value)}&request_ref=${encodeURIComponent(requestRef)}`, {}, true)
        if (mine !== seq.current) return // a newer keystroke superseded this answer
        setReason(r.ok ? '' : r.reason)
        onValid(r.ok)
      } catch {
        if (mine !== seq.current) return
        setReason('Could not check this id right now')
        onValid(false)
      } finally {
        if (mine === seq.current) setChecking(false)
      }
    }, 300)
    return () => clearTimeout(t)
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [value, requestRef])

  const ok = !!value && !reason && !checking
  return (
    <div>
      <label className="label" htmlFor="tenant-id">Tenant ID</label>
      <input id="tenant-id" className="field font-mono" value={value} disabled={disabled} autoComplete="off" spellCheck={false}
        placeholder="e.g. acme" maxLength={30} onChange={(e) => onChange(e.target.value)} />
      <p className={`mt-1 text-[11px] ${reason ? 'text-amber-400' : ok ? 'text-emerald-400' : 'text-slate-500'}`}>
        {reason || (checking ? 'Checking...' : ok ? 'Available.' : 'Becomes the tenant\'s realm and <id>.t.relucloud.in. It cannot change after approval.')}
      </p>
    </div>
  )
}
