// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useState, type FormEvent } from 'react'
import { useNavigate } from 'react-router-dom'
import { api, ApiError } from '../api'
import Layout from '../components/Layout'
import Captcha, { useCaptchaConfig } from '../components/Captcha'

const empty = {
  company_name: '', official_domain: '', data_residency: 'IN_AP_SOUTH_1',
  name: '', work_email: '', role: '', phone: '', website: '',
}
type F = typeof empty

const LABELS: Record<string, string> = {
  company_name: 'Company name', official_domain: 'Official domain (optional)', data_residency: 'Data residency',
  name: 'Contact name', work_email: 'Work email', role: 'Role', phone: 'Phone',
}

// a bare hostname, like the backend's check: 2+ labels (1-63 chars, no leading/trailing '-'), TLD of letters only, 2+ long
const DOMAIN_RE = /^(?=.{3,253}$)([a-z0-9]([a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,63}$/i

// local part: letters, digits and . _ % + - (no leading/trailing/double dots); domain labels; TLD of 2+ letters
const EMAIL_RE = /^[a-z0-9_%+-]+(\.[a-z0-9_%+-]+)*@[a-z0-9-]+(\.[a-z0-9-]+)*\.[a-z]{2,}$/i

function validate(f: F): Partial<Record<keyof F, string>> {
  const e: Partial<Record<keyof F, string>> = {}
  if (f.company_name.trim().length < 2) e.company_name = 'Enter your company name'
  // optional: blank is fine; when given it must be a bare domain (labels of letters, digits and '-', ending in a TLD of 2+ letters)
  if (f.official_domain.trim() !== '' && !DOMAIN_RE.test(f.official_domain.trim())) e.official_domain = 'Use a bare domain such as example.com, or leave it blank'
  if (f.name.trim().length < 2) e.name = 'Enter your name'
  if (!EMAIL_RE.test(f.work_email.trim())) e.work_email = 'Enter a valid email, e.g. name@company.com'
  if (f.role.trim().length < 2) e.role = 'Enter your role'
  if (!/^[0-9]{10}$/.test(f.phone)) e.phone = 'Enter a 10-digit phone number'
  return e
}

export default function Onboard() {
  const nav = useNavigate()
  const [f, setF] = useState<F>(empty)
  const [errs, setErrs] = useState<Partial<Record<keyof F, string>>>({})
  const [review, setReview] = useState(false)
  const [busy, setBusy] = useState(false)
  const [serverErr, setServerErr] = useState('')
  const { cfg, failed: cfgFailed } = useCaptchaConfig()
  const [token, setToken] = useState('')
  const [resetN, setResetN] = useState(0)
  const needCaptcha = !!cfg?.enabled

  const setPhone = (e: { target: { value: string } }) => setF({ ...f, phone: e.target.value.replace(/\D/g, '').slice(0, 10) })
  const set = (k: keyof F) => (e: { target: { value: string } }) => setF({ ...f, [k]: e.target.value })

  function next(ev: FormEvent) {
    ev.preventDefault()
    const e = validate(f)
    setErrs(e)
    if (Object.keys(e).length === 0) setReview(true)
  }

  async function submit() {
    setBusy(true)
    setServerErr('')
    try {
      const r = await api<{ request_ref: string }>('/api/tenants/onboard', {
        method: 'POST',
        body: JSON.stringify({
          organization: { company_name: f.company_name.trim(), ...(f.official_domain.trim() ? { official_domain: f.official_domain.trim() } : {}), data_residency: f.data_residency },
          contact: { name: f.name.trim(), work_email: f.work_email.trim(), role: f.role.trim(), phone: f.phone.trim() },
          website: f.website,
          captcha_token: token,
        }),
      })
      nav(`/onboard/submitted?id=${encodeURIComponent(r.request_ref)}`)
    } catch (e) {
      setResetN((n) => n + 1)   // a token works once
      setServerErr(e instanceof ApiError && e.status === 429 ? 'Too many attempts. Please wait a minute.' :
        e instanceof ApiError && e.status === 400 ? 'The check was not completed. Please complete it again.' :
        e instanceof ApiError && e.status === 422 ? 'Some details were rejected. Please go back and check them.' :
        'Something went wrong. Please try again.')
      setBusy(false)
    }
  }

  const input = (k: keyof F, type = 'text') => (
    <div>
      <label className="label" htmlFor={k}>{LABELS[k]}</label>
      <input id={k} type={type} className="field" value={f[k]} onChange={k === 'phone' ? setPhone : set(k)}
        {...(k === 'phone' ? { inputMode: 'numeric' as const, maxLength: 10, placeholder: '10-digit number', autoComplete: 'tel-national' } : {})}
        {...(k === 'work_email' ? { placeholder: 'name@company.com', autoComplete: 'email' } : {})}
        {...(k === 'official_domain' ? { placeholder: 'example.com (if you have one)', autoComplete: 'organization' } : {})} />
      {errs[k] && <p className="err">{errs[k]}</p>}
    </div>
  )

  if (review) {
    return (
      <Layout>
        <h1 className="mb-6 text-2xl font-bold">Review your details</h1>
        <dl className="rc-glass mb-6 grid grid-cols-[10rem_1fr] gap-y-2 p-6 text-sm">
          {(Object.keys(LABELS) as (keyof F)[]).map((k) => (
            <div key={k} className="contents"><dt className="text-slate-400">{LABELS[k]}</dt><dd>{f[k] === 'IN_AP_SOUTH_1' ? 'India (ap-south-1)' : f[k].trim() === '' && k === 'official_domain' ? <span className="text-slate-500">not given</span> : f[k]}</dd></div>
          ))}
        </dl>
        {cfg && needCaptcha && <Captcha cfg={cfg} onToken={setToken} reset={resetN} />}
        {cfgFailed && <p className="err mb-3">Could not reach the service. Please reload the page.</p>}
        {serverErr && <p className="err mb-3">{serverErr}</p>}
        <div className="flex gap-3">
          <button className="btn btn-ghost" onClick={() => setReview(false)} disabled={busy}>Back</button>
          <button className="btn btn-primary" onClick={submit} disabled={busy || cfg === null || (needCaptcha && !token)}>{busy ? 'Submitting...' : 'Submit'}</button>
        </div>
      </Layout>
    )
  }

  return (
    <Layout>
      <h1 className="mb-1 text-2xl font-bold">Onboard your organization</h1>
      <p className="mb-6 text-sm text-slate-400">Tell us about your organization and a contact person. Our team handles the rest.</p>
      <form onSubmit={next} className="rc-glass space-y-4 p-6" noValidate>
        <h2 className="text-sm font-semibold text-brand-400">Organization</h2>
        {input('company_name')}
        {input('official_domain')}
        <div>
          <label className="label" htmlFor="data_residency">{LABELS.data_residency}</label>
          <select id="data_residency" className="field" value={f.data_residency} onChange={set('data_residency')}>
            <option value="IN_AP_SOUTH_1">India (ap-south-1)</option>
          </select>
        </div>
        <h2 className="pt-2 text-sm font-semibold text-brand-400">Contact</h2>
        {input('name')}
        {input('work_email', 'email')}
        {input('role')}
        {input('phone', 'tel')}
        {/* honeypot: hidden from people, bots fill it */}
        <div aria-hidden="true" style={{ position: 'absolute', left: '-9999px' }}>
          <label>Website<input tabIndex={-1} autoComplete="off" value={f.website} onChange={set('website')} /></label>
        </div>
        <button className="btn btn-primary" type="submit">Continue</button>
      </form>
    </Layout>
  )
}
