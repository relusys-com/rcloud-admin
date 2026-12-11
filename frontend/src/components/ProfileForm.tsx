// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useState } from 'react'
import type { Profile } from '../types'

// Only what ReLU's platform docs support:
//  - plan: tenant-provisioning.md (Starter / Growth / Scale)
//  - SSO: keycloak.md "IdP Federation" - the protocol the tenant's identity system speaks, or Keycloak's own users
export const PLANS: [string, string][] = [['starter', 'Starter'], ['growth', 'Growth'], ['scale', 'Scale']]
export const SSO: [string, string][] = [
  ['OIDC', 'OIDC (e.g. Entra ID, Google Workspace, Okta)'],
  ['SAML', 'SAML 2.0'],
  ['LDAP', 'LDAP / Active Directory'],
  ['RADIUS', 'RADIUS'],
  ['KEYCLOAK_BUILTIN', 'Keycloak built-in users'],
]

// The database quota: the engine's POST /tenants takes whole GB, at least 1, and defaults to 10. The upper limit is the portal's own sanity
// check (a mistyped extra zero), mirrored from the backend; ops can raise a quota later with the engine's PATCH /tenants/{id}/quota.
export const DEFAULT_DB_QUOTA_GB = 10
export const MAX_DB_QUOTA_GB = 1000
// The most each plan may be given (mirrors PLAN_MAX_DB_QUOTA_GB in the backend, which enforces it too).
export const PLAN_MAX_DB_QUOTA_GB: Record<string, number> = { starter: 10, growth: 50, scale: 200 }
const capFor = (plan: string) => PLAN_MAX_DB_QUOTA_GB[plan] ?? MAX_DB_QUOTA_GB

/** '' for empty, else the reason the typed text is not an acceptable quota. Whole numbers only: no decimals, signs or exponents. */
export function quotaReason(text: string, plan = ""): string {
  if (text === '') return 'Enter a quota in GB'
  if (!/^[0-9]+$/.test(text)) return 'Whole GB only (digits, no decimals)'
  const n = Number(text)
  if (n < 1) return 'At least 1 GB'
  if (n > capFor(plan)) return plan ? `The ${plan} plan allows at most ${capFor(plan)} GB` : `At most ${MAX_DB_QUOTA_GB} GB here (ops can raise it later)`
  return ''
}

export const labelOf = (list: [string, string][], v?: string | null) => list.find(([k]) => k === v)?.[1] ?? v ?? '-'

function Select({ label, value, onChange, options, hint }: { label: string; value: string; onChange: (v: string) => void; options: [string, string][]; hint: string }) {
  return (
    <div>
      <label className="label">{label}</label>
      <select className="field" value={value} onChange={(e) => onChange(e.target.value)}>
        <option value="">Select...</option>
        {options.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
      </select>
      <p className="mt-1 text-[11px] text-slate-500">{hint}</p>
    </div>
  )
}

export const emptyProfile = (): Profile => ({ plan: '', sso_provider: '', db_quota_gb: DEFAULT_DB_QUOTA_GB })
const quotaOk = (p: Profile) => typeof p.db_quota_gb === 'number' && quotaReason(String(p.db_quota_gb), p.plan) === ''
export const profileComplete = (p: Profile): boolean => !!(p.plan && p.sso_provider && quotaOk(p))
export const cleanProfile = (p: Profile): Profile => ({ plan: p.plan, sso_provider: p.sso_provider, db_quota_gb: p.db_quota_gb })

export default function ProfileForm({ value, onChange }: { value: Profile; onChange: (p: Profile) => void }) {
  // Keep what is typed as text, so '' and '1.' can be shown and explained; the profile only ever holds a whole number or nothing.
  const [quotaText, setQuotaText] = useState(value.db_quota_gb == null ? '' : String(value.db_quota_gb))
  const reason = quotaReason(quotaText, value.plan)
  return (
    <div className="rc-glass space-y-4 p-5">
      <Select label="Plan" value={value.plan} options={PLANS} onChange={(v) => onChange({ ...value, plan: v, db_quota_gb: quotaReason(quotaText, v) === '' ? Number(quotaText) : null })}
        hint="Sets the tenant's limits: agents, custom domains and storage." />
      <Select label="Sign-in method (SSO)" value={value.sso_provider} options={SSO} onChange={(v) => onChange({ ...value, sso_provider: v })}
        hint="The protocol the tenant's identity system speaks; it decides what details ops collect." />
      <div>
        <label className="label" htmlFor="db-quota">Database quota (GB)</label>
        <input id="db-quota" className="field" inputMode="numeric" autoComplete="off" value={quotaText}
          onChange={(e) => {
            const t = e.target.value.trim()
            setQuotaText(t)
            onChange({ ...value, db_quota_gb: quotaReason(t, value.plan) === '' ? Number(t) : null })
          }} />
        <p className={`mt-1 text-[11px] ${reason ? 'text-amber-400' : 'text-slate-500'}`}>
          {reason || `Total storage for the tenant's managed databases. Default ${DEFAULT_DB_QUOTA_GB} GB.${value.plan ? ` Most for the ${value.plan} plan: ${capFor(value.plan)} GB.` : ' Pick a plan to see its maximum.'}`}
        </p>
      </div>
    </div>
  )
}
