// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import type { Trust, TrustLevel } from '../types'

const STYLE: Record<TrustLevel, string> = {
  company_email: 'border-emerald-700 bg-emerald-600/10 text-emerald-300',
  mismatch: 'border-amber-700 bg-amber-950/50 text-amber-300',
  free_mail: 'border-amber-800 bg-amber-950/30 text-amber-300',
  no_domain: 'border-amber-800 bg-amber-950/30 text-amber-300',
}
const TITLE: Record<TrustLevel, string> = {
  company_email: 'Company email',
  mismatch: 'Domain mismatch',
  free_mail: 'Free-mail address',
  no_domain: 'No domain given',
}

/** The reviewer's trust line (plan 12.7). Advice only: it never disables a button. Shown to ops, never to the applicant. */
export default function TrustLine({ trust }: { trust?: Trust | null }) {
  if (!trust) return null
  return (
    <div role="note" className={`rounded-lg border px-3 py-2 text-xs ${STYLE[trust.level]}`}>
      <div className="font-semibold">{TITLE[trust.level]}</div>
      <div className="opacity-90">{trust.text}</div>
    </div>
  )
}
