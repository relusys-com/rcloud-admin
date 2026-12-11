// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useRef, useState } from 'react'
import { api } from '../api'

// The challenge for the public form (task G1). It asks the portal whether a CAPTCHA is on (and for the PUBLIC site key), loads the provider's script only
// then, and hands the token up. The token is single use: after a failed submit the parent bumps `reset` and a new challenge is shown. The secret key is
// never in the browser.
interface Cfg { enabled: boolean; provider?: string; site_key?: string; script?: string; global?: string }
type Widget = { render: (el: HTMLElement, o: Record<string, unknown>) => string; reset: (id?: string) => void; remove?: (id?: string) => void }

export function useCaptchaConfig() {
  const [cfg, setCfg] = useState<Cfg | null>(null)
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    api<{ captcha: Cfg }>('/api/public/config').then((r) => setCfg(r.captcha)).catch(() => setFailed(true))
  }, [])
  return { cfg, failed }
}

export default function Captcha({ cfg, onToken, reset }: { cfg: Cfg; onToken: (t: string) => void; reset: number }) {
  const box = useRef<HTMLDivElement>(null)
  const id = useRef<string | undefined>(undefined)
  const [loadErr, setLoadErr] = useState(false)

  useEffect(() => {
    if (!cfg.enabled || !cfg.script || !cfg.global || !cfg.site_key) return
    let gone = false
    const draw = () => {
      const w = (window as unknown as Record<string, Widget | undefined>)[cfg.global!]
      if (gone || !w || !box.current || id.current !== undefined) return
      id.current = w.render(box.current, {
        sitekey: cfg.site_key, theme: 'dark',
        callback: (t: string) => onToken(t), 'expired-callback': () => onToken(''), 'error-callback': () => onToken(''),
      })
    }
    if ((window as unknown as Record<string, unknown>)[cfg.global]) { draw(); return () => { gone = true } }
    const s = document.createElement('script')
    s.src = cfg.script; s.async = true; s.defer = true; s.onload = draw; s.onerror = () => setLoadErr(true)
    document.head.appendChild(s)
    return () => { gone = true }
  }, [cfg, onToken])

  useEffect(() => {
    const w = cfg.global ? (window as unknown as Record<string, Widget | undefined>)[cfg.global] : undefined
    if (reset > 0 && w && id.current !== undefined) { onToken(''); w.reset(id.current) }
  }, [reset]) // eslint-disable-line react-hooks/exhaustive-deps

  return (
    <div className="mb-4">
      <div ref={box} />
      {loadErr && <p className="err">The check could not be loaded. Please reload the page and try again.</p>}
    </div>
  )
}
