// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useState } from 'react'
import { api, ApiError } from '../api'
import AdminShell from '../components/AdminShell'

interface Feature { key: string; title: string; description: string; icon: string; enabled: boolean }

const ICONS: Record<string, string> = { rocket: '>', grid: '#', bolt: '~', hook: '&', db: '=', chat: '"', mail: '@', globe: 'o', book: '?' }

function Toggle({ on, onChange, label }: { on: boolean; onChange: (v: boolean) => void; label: string }) {
  return (
    <button type="button" role="switch" aria-checked={on} aria-label={label} onClick={() => onChange(!on)}
      className={`relative h-6 w-11 shrink-0 rounded-full transition ${on ? 'bg-emerald-600' : 'bg-navy-700'}`}>
      <span className={`absolute top-0.5 h-5 w-5 rounded-full bg-white transition-all ${on ? 'left-[1.375rem]' : 'left-0.5'}`} />
    </button>
  )
}

/** Mock of the hub's sidebar for a tenant, built from the enabled entries (Overview and Settings are always shown). */
function TenantPreview({ features }: { features: Feature[] }) {
  const on = features.filter((f) => f.enabled)
  return (
    <div className="overflow-hidden rounded-xl border border-navy-700 bg-navy-950">
      <div className="flex items-center gap-2 border-b border-navy-700 bg-navy-800 px-4 py-2 text-xs text-slate-400">
        <span className="h-2 w-2 rounded-full bg-red-500" /><span className="h-2 w-2 rounded-full bg-amber-400" /><span className="h-2 w-2 rounded-full bg-emerald-500" />
        <span className="ml-2">hub / console</span>
      </div>
      <div className="flex min-h-[22rem]">
        <nav className="w-44 shrink-0 space-y-1 border-r border-navy-700 p-3 text-sm">
          <div className="rc-text-gradient mb-3 px-2 font-bold">ReLU Cloud</div>
          <div className="rounded-lg bg-navy-800 px-2 py-1.5">Overview</div>
          {on.map((f) => <div key={f.key} className="rounded-lg px-2 py-1.5 text-slate-300">{ICONS[f.icon] ?? '-'} {f.title}</div>)}
          {on.length === 0 && <p className="px-2 text-xs text-slate-500">No dashboards enabled</p>}
        </nav>
        <div className="flex-1 p-5">
          <h3 className="mb-1 font-semibold">Welcome back</h3>
          <p className="mb-4 text-xs text-slate-400">Here is what is available to your organization.</p>
          <div className="grid grid-cols-2 gap-3">
            {on.map((f) => (
              <div key={f.key} className="rc-glass p-3">
                <div className="text-lg text-brand-400">{ICONS[f.icon] ?? '-'}</div>
                <div className="text-sm font-medium">{f.title}</div>
                <div className="text-xs text-slate-500">{f.description}</div>
              </div>
            ))}
          </div>
          {on.length === 0 && <div className="rounded-lg border border-dashed border-navy-700 p-8 text-center text-sm text-slate-500">Nothing to show yet.</div>}
        </div>
      </div>
    </div>
  )
}

export default function AdminFeatures() {
  const [features, setFeatures] = useState<Feature[]>([])
  const [err, setErr] = useState('')

  useEffect(() => {
    api<Feature[]>('/api/admin/features', {}, true).then(setFeatures).catch((e) => {
      if (!(e instanceof ApiError && e.status === 401)) setErr('Could not load features.')
    })
  }, [])

  async function toggle(key: string, enabled: boolean) {
    const before = features
    setFeatures(features.map((f) => (f.key === key ? { ...f, enabled } : f))) // optimistic
    try {
      setFeatures(await api<Feature[]>(`/api/admin/features/${key}`, { method: 'PUT', body: JSON.stringify({ enabled }) }, true))
      setErr('')
    } catch (e) {
      setFeatures(before)
      if (!(e instanceof ApiError && e.status === 401)) setErr('Could not save that change.')
    }
  }

  return (
    <AdminShell>
      <header className="border-b border-navy-700 px-8 py-3 text-sm text-slate-400">Tenant features</header>
      <main className="min-h-0 flex-1 overflow-y-auto p-8">
        <h1 className="text-2xl font-bold">Tenant features</h1>
        <p className="mb-6 text-sm text-slate-400">Choose what tenants see after they log in. Changes save immediately and show in the preview.</p>
        {err && <p className="err mb-3">{err}</p>}
        <div className="grid gap-6 xl:grid-cols-[26rem_1fr]">
          <div className="rc-glass divide-y divide-navy-700">
            {features.map((f) => (
              <div key={f.key} className="flex items-center gap-4 p-4">
                <div className="w-6 text-center text-lg text-brand-400">{ICONS[f.icon] ?? '-'}</div>
                <div className="min-w-0 flex-1">
                  <div className="text-sm font-medium">{f.title}</div>
                  <div className="text-xs text-slate-500">{f.description}</div>
                </div>
                <Toggle on={f.enabled} label={`${f.title} ${f.enabled ? 'enabled' : 'disabled'}`} onChange={(v) => toggle(f.key, v)} />
              </div>
            ))}
          </div>
          <div>
            <div className="mb-2 text-xs font-medium uppercase tracking-wide text-slate-500">Tenant view (preview)</div>
            <TenantPreview features={features} />
          </div>
        </div>
      </main>
    </AdminShell>
  )
}
