// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useState } from 'react'
import { useSearchParams } from 'react-router-dom'
import { api, ApiError } from '../api'
import Layout from '../components/Layout'
import ProfileForm, { cleanProfile, emptyProfile, profileComplete } from '../components/ProfileForm'
import DecisionNote from '../components/DecisionNote'
import StatusBadge from '../components/StatusBadge'
import TrustLine from '../components/TrustLine'
import TenantIdField from '../components/TenantIdField'
import type { Tenant, Trust } from '../types'

/** Opened from the ops email. GET is read-only; the confirm button POSTs (defeats mail scanners). */
export default function AdminDecision() {
  const token = useSearchParams()[0].get('token') ?? ''
  const [data, setData] = useState<{ action: 'APPROVE' | 'REJECT'; tenant: Tenant; trust?: Trust } | null>(null)
  const [profile, setProfile] = useState(emptyProfile())
  const [note, setNote] = useState('')
  const [noteShareable, setNoteShareable] = useState(false)
  const [tenantId, setTenantId] = useState('')
  const [tenantIdOk, setTenantIdOk] = useState(false)
  const [err, setErr] = useState('')
  const [done, setDone] = useState<Tenant | null>(null)
  const [creating, setCreating] = useState(false)

  useEffect(() => {
    api<{ action: 'APPROVE' | 'REJECT'; tenant: Tenant; trust?: Trust }>(`/api/tenants/decision?token=${encodeURIComponent(token)}`)
      .then((d) => { setData(d); if (d.tenant.provisioning_profile) setProfile(d.tenant.provisioning_profile); setTenantId(d.tenant.tenant_id ?? '') })
      .catch((e) => setErr(e instanceof ApiError ? String(e.detail) : 'Could not load this link'))
  }, [token])

  async function confirm() {
    if (!data || creating) return
    setErr('')
    setCreating(data.action === 'APPROVE')
    try {
      const t = await api<Tenant>('/api/tenants/decision', {
        method: 'POST',
        body: JSON.stringify({
          token, action: data.action, note: note.trim() || null,
          ...(data.action === 'REJECT' ? { note_shareable: noteShareable && note.trim() !== '' } : {}),
          profile: data.action === 'APPROVE' ? cleanProfile(profile) : null,
          ...(data.action === 'APPROVE' ? { tenant_id: tenantId } : {}),
        }),
      }, true, true)
      setDone(t)
    } catch (e) {
      setErr(e instanceof ApiError ? String(e.detail) : 'Decision failed')
    } finally {
      setCreating(false)
    }
  }

  if (done) {
    return (
      <Layout>
        <div className="rc-glass p-8 text-center">
          <h1 className="mb-3 text-2xl font-bold">Decision recorded</h1>
          <StatusBadge status={done.status} />
          <p className="mt-3 font-mono text-sm text-slate-400">{done.request_ref}{done.tenant_id ? ` - ${done.tenant_id}` : ''}</p>
          {done.provisioning?.state === 'failed' && <p className="err mt-3">The engine did not finish: {done.provisioning.error ?? 'no reason given'} Open the requests page and press Approve again.</p>}
        </div>
      </Layout>
    )
  }
  if (!data) return <Layout>{err ? <p className="err">{err}</p> : <p className="text-slate-400">Loading...</p>}</Layout>

  const { tenant: t, action } = data
  const approve = action === 'APPROVE'
  return (
    <Layout>
      <h1 className="mb-1 text-2xl font-bold">{approve ? 'Approve' : 'Reject'} request</h1>
      <p className="mb-6 font-mono text-xs text-slate-500">{t.request_ref}</p>
      <div className="mb-4"><TrustLine trust={data.trust} /></div>
      <dl className="rc-glass mb-6 grid grid-cols-[10rem_1fr] gap-y-2 p-6 text-sm">
        {([['Company', t.organization.company_name], ['Domain', t.organization.official_domain ?? 'not given'],
          ['Residency', t.organization.data_residency], ['Contact', t.contact.name], ['Email', t.contact.work_email],
          ['Role', t.contact.role], ['Phone', t.contact.phone]] as const).map(([k, v]) => (
          <div key={k} className="contents"><dt className="text-slate-400">{k}</dt><dd>{v}</dd></div>
        ))}
      </dl>
      {approve && <div className="mb-4"><TenantIdField value={tenantId} onChange={setTenantId} requestRef={t.request_ref} onValid={setTenantIdOk} /></div>}
      {approve && <div className="mb-6"><ProfileForm key={t.request_ref} value={profile} onChange={setProfile} /></div>}
      <div className="mb-4"><DecisionNote note={note} onNote={setNote} shareable={noteShareable} onShareable={setNoteShareable}
        placeholder={approve ? 'Note (optional, kept by ops)' : 'Reason (optional)'} /></div>
      {creating && <p className="mb-3 text-sm text-slate-300">Creating the tenant, this can take a few minutes. Keep this page open.</p>}
      {err && <p className="err mb-3">{err}</p>}
      <button className={`btn ${approve ? 'btn-primary' : 'btn-danger'}`} disabled={creating || (approve && (!profileComplete(profile) || !tenantIdOk))} onClick={confirm}>
        Confirm {approve ? 'approval' : 'rejection'}
      </button>
    </Layout>
  )
}
