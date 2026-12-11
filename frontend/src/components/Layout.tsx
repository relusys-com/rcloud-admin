// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import type { ReactNode } from 'react'
import { Link } from 'react-router-dom'

export default function Layout({ children, wide = false }: { children: ReactNode; wide?: boolean }) {
  return (
    <div className="flex min-h-screen flex-col bg-hero-glow">
      <header className="border-b border-navy-700">
        <div className="mx-auto flex max-w-6xl items-center justify-between px-6 py-4">
          <Link to="/onboard" className="rc-text-gradient text-lg font-bold">ReLU Cloud</Link>
          <div className="flex items-center gap-4">
            <Link to="/onboard" className="text-xs text-slate-400 hover:text-slate-200">Tenant onboarding</Link>
            <Link to="/admin/requests" className="btn btn-ghost !px-3 !py-1.5">Admin</Link>
          </div>
        </div>
      </header>
      <main className={`mx-auto w-full flex-1 px-6 py-10 ${wide ? 'max-w-6xl' : 'max-w-2xl'}`}>{children}</main>
      <footer className="border-t border-navy-700 py-4 text-center text-xs text-slate-500">
        Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
      </footer>
    </div>
  )
}
