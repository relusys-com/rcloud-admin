// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useCallback, useEffect, useMemo, useState, type ReactNode } from 'react'
import { api, ApiError, SIGN_IN_AGAIN } from '../api'
import { logout } from '../auth'
import AdminShell from '../components/AdminShell'
import ProfileForm, { PLANS, SSO, cleanProfile, emptyProfile, labelOf, profileComplete } from '../components/ProfileForm'
import DecisionNote from '../components/DecisionNote'
import StatusBadge from '../components/StatusBadge'
import TrustLine from '../components/TrustLine'
import TenantIdField from '../components/TenantIdField'
import type { EngineResult, EngineSync, Profile, Provisioning, Status, Tenant, Trust } from '../types'

const PAGE = 7
const fmt = (d?: string | null) => (d ? new Date(d).toLocaleString() : '')

function Stat({ value, label, hint, bar, active, onClick }: { value: number; label: string; hint: string; bar: string; active: boolean; onClick: () => void }) {
  return (
    <button type="button" onClick={onClick} aria-pressed={active}
      className={`rc-glass overflow-hidden text-left transition hover:bg-navy-800 ${active ? 'ring-2 ring-brand-500' : ''}`}>
      <div className="p-4">
        <div className="text-2xl font-bold">{value}</div>
        <div className="text-sm text-slate-300">{label}</div>
        <div className="text-xs text-slate-500">{hint}</div>
      </div>
      <div className={`h-1 ${bar}`} />
    </button>
  )
}

/** Why the engine did not finish, for the operator (the portal's own scrubbed text; it never contains a password). */
const createProblem = (p: Provisioning) => p.error || 'The engine did not finish creating the tenant. Press Approve again.'

type LiveProgress = { available: boolean; ok?: boolean; steps?: Record<string, { state: string; detail?: string | null }>; error?: string | null; sign_in_expired?: boolean; status?: string }

function Row({ k, children }: { k: string; children: ReactNode }) {
  return (
    <div className="grid grid-cols-[7rem_1fr] gap-2 py-1.5 text-sm">
      <dt className="text-slate-400">{k}</dt>
      <dd className="break-words">{children}</dd>
    </div>
  )
}

function Section({ title, children }: { title: string; children: ReactNode }) {
  return (
    <section className="border-t border-navy-700 px-5 py-4">
      <h3 className="mb-2 text-sm font-semibold">{title}</h3>
      {children}
    </section>
  )
}

function auditTrail(t: Tenant): { label: string; at: string; by?: string }[] {
  const a = [{ label: 'Request submitted', at: t.created_at, by: t.contact.name }, { label: 'Emailed to ops for review', at: t.created_at }]
  if (t.provisioning_profile?.set_at) a.push({ label: 'Provisioning profile set', at: t.provisioning_profile.set_at, by: t.provisioning_profile.set_by ?? undefined })
  if (t.status === 'PENDING_REVIEW') a.push({ label: 'Pending your decision', at: '' })
  else a.push({ label: t.status === 'REJECTED' ? 'Rejected' : 'Approved', at: t.decided_at ?? '', by: t.decided_by ?? undefined })
  if (t.provisioning?.state === 'failed') a.push({ label: 'Engine could not create it: press Approve again', at: t.provisioning.last_attempt_at ?? '' })
  if (t.status === 'READY') a.push({ label: 'Ready: the engine created the tenant', at: t.provisioning?.ready_at ?? '' })
  return a
}

export default function AdminRequests() {
  const [all, setAll] = useState<Tenant[]>([])
  const [filter, setFilter] = useState<'' | Status>('')
  const [q, setQ] = useState('')
  const [page, setPage] = useState(1)
  const [sel, setSel] = useState<Tenant | null>(null)
  const [profile, setProfile] = useState<Profile>(emptyProfile())
  const [note, setNote] = useState('')
  const [noteShareable, setNoteShareable] = useState(false)
  const [tenantId, setTenantId] = useState('')
  const [tenantIdOk, setTenantIdOk] = useState(false)   // the server has said this id is acceptable
  const [err, setErr] = useState('')
  const [live, setLive] = useState<LiveProgress | null>(null) // what the engine says now (read when the request is opened)
  const [creating, setCreating] = useState(false) // Approve is waiting for the engine to finish making the tenant
  const [engine, setEngine] = useState<EngineResult | null>(null) // result of the last approval / resend
  const [engineSync, setEngineSync] = useState<EngineSync | null>(null)
  const [trust, setTrust] = useState<Trust | null>(null)   // the reviewer's trust line for the open request

  const load = useCallback(async () => {
    try {
      setAll(await api<Tenant[]>('/api/admin/requests', {}, true))
      setErr('')
    } catch (e) {
      if (!(e instanceof ApiError && e.status === 401)) setErr('Could not load requests.')
    }
  }, [])
  useEffect(() => { load() }, [load])

  const counts = useMemo(() => ({
    pending: all.filter((t) => t.status === 'PENDING_REVIEW').length,
    approved: all.filter((t) => t.status === 'APPROVED' || t.status === 'READY').length,
    rejected: all.filter((t) => t.status === 'REJECTED').length,
  }), [all])

  const rows = useMemo(() => {
    const n = q.trim().toLowerCase()
    return all.filter((t) => (!filter || t.status === filter) && (!n ||
      [t.request_ref, t.tenant_id ?? '', t.organization.company_name, t.organization.official_domain ?? '', t.contact.name, t.contact.work_email]
        .some((v) => v.toLowerCase().includes(n))))
  }, [all, filter, q])
  const pages = Math.max(1, Math.ceil(rows.length / PAGE))
  const cur = Math.min(page, pages)
  const view = rows.slice((cur - 1) * PAGE, cur * PAGE)

  const pick = (f: '' | Status) => { setFilter(f); setPage(1) }

  async function open(t: Tenant) {
    setEngine(null)
    setEngineSync(null)
    setTrust(null)
    try {
      const d = await api<{ engine_sync: EngineSync | null; trust: Trust }>(`/api/admin/requests/${t.request_ref}`, {}, true)
      setTrust(d.trust)
      if (t.status === 'APPROVED' || t.status === 'READY') setEngineSync(d.engine_sync)
    } catch { /* the trust line and the engine state are simply not shown */ }
    setSel(t)
    setProfile(t.provisioning_profile ?? emptyProfile())
    setTenantId(t.tenant_id ?? '')
    setTenantIdOk(false)
    setNote('')
    setNoteShareable(false)
    setErr('')
    setLive(null)
    if (t.status === 'APPROVED' || t.status === 'READY') {          // how the engine itself says this tenant stands, read with this operator's sign-in
      try {
        const p = await api<LiveProgress>(`/api/admin/requests/${t.request_ref}/engine-progress`, {}, true, true)
        setLive(p)
        if (p.status && p.status !== t.status) { await load(); setSel((cur) => (cur && cur.request_ref === t.request_ref ? { ...cur, status: p.status as Status } : cur)) }
      } catch { /* the stored state is still shown */ }
    }
  }

  async function decide(action: 'APPROVE' | 'REJECT') {
    if (!sel || creating) return
    setErr('')
    if (action === 'APPROVE') setCreating(true)
    try {
      if (action === 'APPROVE') {
        await api(`/api/admin/requests/${sel.request_ref}/profile`, { method: 'PUT', body: JSON.stringify({ profile: cleanProfile(profile), tenant_id: tenantId }) }, true, true)
      }
      const r = await api<Tenant & { engine?: EngineResult }>(`/api/admin/requests/${sel.request_ref}/decision`, {
        method: 'POST', body: JSON.stringify({
          action, note: note.trim() || null,
          ...(action === 'APPROVE' ? { tenant_id: tenantId } : { note_shareable: noteShareable && note.trim() !== '' }),
        }),
      }, true, action === 'APPROVE')
      await load()
      if (r.provisioning?.state === 'failed') { setSel(r); setErr(createProblem(r.provisioning)) } // approved, but the engine did not finish: say why
      else if (r.engine) { setEngine(r.engine); setSel(r) } // keep the panel open to show the hand-off result
      else setSel(null)
    } catch (e) {
      setErr(e instanceof ApiError ? String(e.detail) : 'Action failed')
    } finally {
      setCreating(false)
    }
  }

  async function resend() {
    if (!sel) return
    try {
      const r = await api<{ engine: EngineResult }>(`/api/admin/requests/${sel.request_ref}/engine`, { method: 'POST' }, true)
      setEngine(r.engine)
        setEngineSync({ state: r.engine.state === 'synced' ? 'synced' : 'failed', detail: r.engine.detail, admin_email: r.engine.admin_email, attempted_at: new Date().toISOString() })
    } catch (e) {
      setErr(e instanceof ApiError ? String(e.detail) : 'Could not reach the engine')
    }
  }

  async function sendAgain() {
    if (!sel || creating) return
    setErr('')
    setCreating(true)
    try {
      const r = await api<{ status: Status; provisioning: Provisioning | null }>(`/api/admin/requests/${sel.request_ref}/provision`, { method: 'POST' }, true, true)
      setSel({ ...sel, status: r.status, provisioning: r.provisioning })
      setAll((rows) => rows.map((x) => (x.request_ref === sel.request_ref ? { ...x, status: r.status, provisioning: r.provisioning } : x)))
      if (r.provisioning?.state === 'failed') setErr(createProblem(r.provisioning))
    } catch (e) {
      setErr(e instanceof ApiError ? String(e.detail) : 'Could not reach the engine')
    } finally {
      setCreating(false)
    }
  }

  const pending = sel?.status === 'PENDING_REVIEW'

  return (
    <AdminShell>
        <header className="flex items-center justify-between border-b border-navy-700 px-8 py-3">
          <h2 className="text-sm text-slate-400">Approvals</h2>
          <input className="field !w-80" placeholder="Search approvals..." value={q} onChange={(e) => { setQ(e.target.value); setPage(1) }} />
          <div className="text-sm text-slate-300">Admin <span className="text-xs text-slate-500">Ops team</span></div>
        </header>

        <div className="flex min-h-0 flex-1">
          <main className="min-w-0 flex-1 overflow-y-auto p-8">
            <div className="mb-6 flex items-start justify-between">
              <div>
                <h1 className="text-2xl font-bold">Approvals</h1>
                <p className="text-sm text-slate-400">Review and take action on tenant onboarding requests</p>
              </div>
              <select className="field !w-auto" value={filter} onChange={(e) => { setFilter(e.target.value as '' | Status); setPage(1) }}>
                <option value="">All statuses</option><option value="PENDING_REVIEW">Pending</option>
                <option value="APPROVED">Approved</option><option value="READY">Ready</option><option value="REJECTED">Rejected</option>
              </select>
            </div>

            <div className="mb-6 grid grid-cols-2 gap-4 xl:grid-cols-4">
              <Stat value={counts.pending} label="Pending" hint="Requires your action" bar="bg-amber-500" active={filter === 'PENDING_REVIEW'} onClick={() => pick('PENDING_REVIEW')} />
              <Stat value={counts.approved} label="Approved" hint="All time" bar="bg-emerald-600" active={filter === 'APPROVED' || filter === 'READY'} onClick={() => pick('APPROVED')} />
              <Stat value={counts.rejected} label="Rejected" hint="All time" bar="bg-slate-500" active={filter === 'REJECTED'} onClick={() => pick('REJECTED')} />
              <Stat value={all.length} label="Total" hint="All requests" bar="bg-violet-500" active={filter === ''} onClick={() => pick('')} />
            </div>

            {err && !sel && <p className="err mb-3">{err}</p>}

            <div className="rc-glass overflow-x-auto">
              <table className="w-full text-left text-sm">
                <thead className="text-xs text-slate-400">
                  <tr>{['Request', 'Domain', 'Contact', 'Residency', 'Submitted', 'Status'].map((h) => <th key={h} className="px-4 py-3 font-medium">{h}</th>)}</tr>
                </thead>
                <tbody>
                  {view.map((t) => (
                    <tr key={t.request_ref} onClick={() => open(t)}
                      className={`cursor-pointer border-t border-navy-700 hover:bg-navy-800 ${sel?.request_ref === t.request_ref ? 'bg-navy-800' : ''}`}>
                      <td className="px-4 py-3"><div className="font-medium">{t.organization.company_name}</div><div className="font-mono text-xs text-slate-500">{t.request_ref}{t.tenant_id ? ` - ${t.tenant_id}` : ''}</div></td>
                      <td className="px-4 py-3 text-slate-300">{t.organization.official_domain ?? <span className="text-slate-500">not given</span>}</td>
                      <td className="px-4 py-3">{t.contact.name}<div className="text-xs text-slate-500">{t.contact.role}</div></td>
                      <td className="px-4 py-3 text-slate-300">{t.organization.data_residency === 'IN_AP_SOUTH_1' ? 'India' : t.organization.data_residency}</td>
                      <td className="px-4 py-3 text-slate-400">{fmt(t.created_at)}</td>
                      <td className="px-4 py-3"><StatusBadge status={t.status} /></td>
                    </tr>
                  ))}
                  {view.length === 0 && <tr><td colSpan={6} className="px-4 py-10 text-center text-slate-500">No requests found.</td></tr>}
                </tbody>
              </table>
              <div className="flex items-center justify-between border-t border-navy-700 px-4 py-3 text-xs text-slate-400">
                <span>Showing {rows.length === 0 ? 0 : (cur - 1) * PAGE + 1} to {Math.min(cur * PAGE, rows.length)} of {rows.length} results</span>
                <div className="flex gap-1">
                  <button className="btn btn-ghost !px-3 !py-1" disabled={cur <= 1} onClick={() => setPage(cur - 1)}>&lt;</button>
                  {Array.from({ length: pages }, (_, i) => i + 1).map((n) => (
                    <button key={n} onClick={() => setPage(n)} className={`btn !px-3 !py-1 ${n === cur ? 'btn-primary' : 'btn-ghost'}`}>{n}</button>
                  ))}
                  <button className="btn btn-ghost !px-3 !py-1" disabled={cur >= pages} onClick={() => setPage(cur + 1)}>&gt;</button>
                </div>
              </div>
            </div>
          </main>

          {/* detail panel */}
          {sel && (
            <aside className="flex w-[27rem] shrink-0 flex-col border-l border-navy-700 bg-navy-800">
              <div className="flex items-start justify-between px-5 py-4">
                <div>
                  <div className="flex items-center gap-2"><h2 className="font-mono text-base font-semibold">{sel.request_ref}</h2><StatusBadge status={sel.status} /></div>
                  <p className="mt-1 text-xs text-slate-400">Tenant onboarding &bull; Requested on {fmt(sel.created_at)}</p>
                </div>
                <button className="text-slate-400 hover:text-white" aria-label="Close" onClick={() => setSel(null)}>&times;</button>
              </div>
              <div className="min-h-0 flex-1 overflow-y-auto">
                <div className="px-5 pb-3"><TrustLine trust={trust} /></div>
                <Section title={sel.organization.company_name}>
                  <dl>
                    {sel.tenant_id && <Row k="Tenant ID"><span className="font-mono">{sel.tenant_id}</span></Row>}
                    <Row k="Domain">{sel.organization.official_domain ?? <span className="text-slate-500">not given</span>}</Row>
                    <Row k="Residency">{sel.organization.data_residency === 'IN_AP_SOUTH_1' ? 'India (ap-south-1)' : sel.organization.data_residency}</Row>
                    <Row k="Contact">{sel.contact.name}</Row>
                    <Row k="Role">{sel.contact.role}</Row>
                    <Row k="Email">{sel.contact.work_email}</Row>
                    <Row k="Email confirmed">{sel.email_verified_at
                      ? <span className="text-emerald-400">Yes, {fmt(sel.email_verified_at)}</span>
                      : <span className="text-slate-400">Not yet (the applicant has not pressed the link)</span>}</Row>
                    <Row k="Phone">{sel.contact.phone}</Row>
                    {sel.decision_note && <Row k="Note">{sel.decision_note}</Row>}
                    {sel.decision_note && sel.status === 'REJECTED' && (
                      <Row k="Shared"><span className={sel.decision_note_shareable ? 'text-amber-300' : 'text-slate-400'}>
                        {sel.decision_note_shareable ? 'Yes: the applicant is told this note' : 'No: only ops see this note'}</span></Row>
                    )}
                  </dl>
                </Section>
                {pending ? (
                  <Section title="Provisioning profile">
                    <div className="mb-3"><TenantIdField value={tenantId} onChange={setTenantId} requestRef={sel.request_ref} onValid={setTenantIdOk} /></div>
                    <ProfileForm key={sel.request_ref} value={profile} onChange={setProfile} />
                    <DecisionNote note={note} onNote={setNote} shareable={noteShareable} onShareable={setNoteShareable} />
                    {!profileComplete(profile) && <p className="mt-2 text-xs text-slate-500">Choose a tenant id, a plan, an SSO provider and a valid database quota to enable Approve.</p>}
                  </Section>
                ) : sel.provisioning_profile && (
                  <Section title="Provisioning profile">
                    <dl>
                      <Row k="Plan">{labelOf(PLANS, sel.provisioning_profile.plan)}</Row>
                      <Row k="Sign-in (SSO)">{labelOf(SSO, sel.provisioning_profile.sso_provider)}</Row>
                      <Row k="Database quota">{sel.provisioning_profile.db_quota_gb != null ? `${sel.provisioning_profile.db_quota_gb} GB` : 'not set (approved before quotas)'}</Row>
                    </dl>
                  </Section>
                )}
                {(sel.status === 'APPROVED' || sel.status === 'READY') && sel.provisioning && (
                  <Section title="Tenant creation in the engine">
                    <dl>
                      <Row k="State">
                        <span className={sel.provisioning.state === 'ready' ? 'text-emerald-400' : sel.provisioning.state === 'failed' ? 'text-amber-400' : 'text-slate-300'}>
                          {{ not_started: 'Not started', requested: 'Being created', failed: 'Failed, still approved: press Approve again', ready: 'Ready' }[sel.provisioning.state]}
                        </span>
                      </Row>
                      {Object.entries(sel.provisioning.steps).map(([name, st]) => (
                        <Row key={name} k={name}>{st.state}{st.detail ? ` (${st.detail})` : ''}</Row>
                      ))}
                      {sel.provisioning.error && <Row k="Problem">{sel.provisioning.error}</Row>}
                    </dl>
                    {live?.available && (
                      <div className="mt-2 text-sm">
                        <div className="text-xs text-slate-500">The engine says now:</div>
                        {live.ok ? Object.entries(live.steps ?? {}).map(([name, st]) => <Row key={name} k={name}>{st.state}{st.detail ? ` (${st.detail})` : ''}</Row>)
                          : <p className="text-amber-400">{live.sign_in_expired ? 'Please sign in again to see the engine\'s view.' : live.error}</p>}
                      </div>
                    )}
                    {sel.status === 'APPROVED' && <button className="btn btn-ghost mt-2" disabled={creating} onClick={sendAgain}>{creating ? 'Creating...' : 'Approve again (continue creating)'}</button>}
                    <p className="mt-2 text-xs text-slate-500">The portal never sees or keeps the first admin's password: the engine mails it to the new admin.</p>
                  </Section>
                )}
                {sel.status === 'APPROVED' && (
                  <Section title="rcloud-engine access">
                    {engine?.state === 'disabled' && <p className="text-sm text-slate-400">Engine hand-off is not configured (ENGINE_URL and ENGINE_SERVICE_SECRET).</p>}
                    {(engine || engineSync) && engine?.state !== 'disabled' && (
                      <dl>
                        <Row k="Sign in with">{engine?.admin_email || engineSync?.admin_email}</Row>
                        <Row k="Status">
                          <span className={(engine?.state ?? engineSync?.state) === 'synced' ? 'text-emerald-400' : 'text-amber-400'}>
                            {(engine?.state ?? engineSync?.state) === 'synced' ? 'Ready' : 'Not delivered'}
                          </span>{' '}
                          <span className="text-xs text-slate-500">{engine?.detail ?? engineSync?.detail}</span>
                        </Row>
                      </dl>
                    )}
                    {!engine && !engineSync && <p className="text-sm text-slate-400">Not sent to the engine yet.</p>}
                    <div className="mt-3 flex flex-wrap gap-2">
                      <button className="btn btn-ghost !px-3 !py-1.5" onClick={() => resend()}>Send to engine again</button>
                    </div>
                  </Section>
                )}
                <Section title="Audit trail">
                  <ol className="space-y-3">
                    {auditTrail(sel).map((e, i) => (
                      <li key={i} className="flex gap-3 text-sm">
                        <span className={`mt-1.5 h-2 w-2 shrink-0 rounded-full ${i === 0 ? 'bg-brand-500' : 'bg-slate-500'}`} />
                        <div className="flex-1"><div>{e.label}</div>{e.by && <div className="text-xs text-slate-500">by {e.by}</div>}</div>
                        <div className="text-xs text-slate-500">{fmt(e.at)}</div>
                      </li>
                    ))}
                  </ol>
                </Section>
              </div>
              {creating && <p className="px-5 pb-2 text-sm text-slate-300">Creating the tenant, this can take a few minutes. Keep this page open.</p>}
              {err && <p className="err px-5 pb-2">{err}{err.includes(SIGN_IN_AGAIN) && <> <button className="underline" onClick={() => logout()}>Sign in</button></>}</p>}
              {pending && (
                <div className="grid grid-cols-2 gap-3 border-t border-navy-700 p-4">
                  <button className="btn !bg-emerald-600 py-3 hover:!bg-emerald-500" disabled={!profileComplete(profile) || !tenantIdOk || creating} onClick={() => decide('APPROVE')}>{creating ? 'Creating...' : <>&#10003; Approve</>}</button>
                  <button className="btn !bg-red-600 py-3 hover:!bg-red-500" onClick={() => decide('REJECT')}>&times; Reject</button>
                </div>
              )}
            </aside>
          )}
        </div>
    </AdminShell>
  )
}
