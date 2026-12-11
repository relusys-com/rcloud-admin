// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useState } from 'react'
import { Link, useSearchParams } from 'react-router-dom'
import { api, ApiError } from '../api'
import Layout from '../components/Layout'

interface Preview { request_ref: string; company_name: string; already_confirmed: boolean }

type View =
  | { kind: 'loading' }
  | { kind: 'ready'; p: Preview }
  | { kind: 'done'; p: Preview; again: boolean }
  | { kind: 'bad'; expired: boolean }

/**
 * The page the emailed link opens (plan 12.6). Opening it only READS (a GET): mail scanners and link previewers open links, and must not verify
 * an address nobody read. The address is verified only when the person presses the button, which sends a POST.
 */
export default function ConfirmEmail() {
  const token = useSearchParams()[0].get('token') ?? ''
  const [view, setView] = useState<View>({ kind: 'loading' })
  const [busy, setBusy] = useState(false)
  const [err, setErr] = useState('')

  useEffect(() => {
    if (!token) { setView({ kind: 'bad', expired: false }); return }
    api<Preview>(`/api/tenants/confirm?token=${encodeURIComponent(token)}`)
      .then((p) => setView(p.already_confirmed ? { kind: 'done', p, again: true } : { kind: 'ready', p }))
      .catch((e) => setView({ kind: 'bad', expired: e instanceof ApiError && e.status === 410 }))
  }, [token])

  async function confirm() {
    setBusy(true)
    setErr('')
    try {
      const r = await api<{ request_ref: string; company_name: string; already_confirmed: boolean }>('/api/tenants/confirm', {
        method: 'POST', body: JSON.stringify({ token }),
      })
      setView({ kind: 'done', p: { request_ref: r.request_ref, company_name: r.company_name, already_confirmed: true }, again: r.already_confirmed })
    } catch (e) {
      if (e instanceof ApiError && (e.status === 400 || e.status === 410)) setView({ kind: 'bad', expired: e.status === 410 })
      else setErr(e instanceof ApiError && e.status === 429 ? 'Too many attempts. Please wait a minute and try again.' : 'Something went wrong. Please try again.')
      setBusy(false)
    }
  }

  return (
    <Layout>
      <div className="rc-glass p-8 text-center">
        {view.kind === 'loading' && <p className="text-slate-400">Loading...</p>}

        {view.kind === 'ready' && (
          <>
            <h1 className="mb-2 text-2xl font-bold">Confirm your email address</h1>
            <p className="text-slate-400">Press the button to confirm that this is your email address for the onboarding request of <b className="text-slate-200">{view.p.company_name}</b>.</p>
            <p className="mt-3 text-sm">Your reference: <code className="font-mono text-cyan-400">{view.p.request_ref}</code></p>
            {err && <p className="err mt-3">{err}</p>}
            <button className="btn btn-primary mt-6" onClick={confirm} disabled={busy}>{busy ? 'Confirming...' : 'Confirm my email address'}</button>
            <p className="mt-4 text-xs text-slate-500">If you did not make this request, you can close this page. Nothing will happen.</p>
          </>
        )}

        {view.kind === 'done' && (
          <>
            <h1 className="mb-2 text-2xl font-bold">{view.again ? 'Already confirmed' : 'Email address confirmed'}</h1>
            <p className="text-slate-400">Thank you. Confirming your address does not approve the request: our team still reviews it and will write to you with the outcome.</p>
            <p className="mt-4 text-sm">Your reference: <code className="font-mono text-cyan-400">{view.p.request_ref}</code></p>
          </>
        )}

        {view.kind === 'bad' && (
          <>
            <h1 className="mb-2 text-2xl font-bold">{view.expired ? 'This link has expired' : 'This link is not valid'}</h1>
            <p className="text-slate-400">
              {view.expired
                ? 'Confirmation links work for a limited time. Your request is still with our team; you can reply to the message we sent you if you need help.'
                : 'The link may be incomplete or have been changed. Please use the link exactly as it appears in the email.'}
            </p>
          </>
        )}

        <Link to="/onboard" className="btn btn-ghost mt-6">Back to register</Link>
      </div>
    </Layout>
  )
}
