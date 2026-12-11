// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import { useEffect, useState, type ReactNode } from 'react'
import { NavLink } from 'react-router-dom'
import { logout, operatorName } from '../auth'

const link = ({ isActive }: { isActive: boolean }) =>
  `block rounded-lg px-3 py-2 ${isActive ? 'bg-brand-600 font-medium text-white' : 'text-slate-300 hover:bg-navy-800'}`

/** Shared admin chrome: sidebar with navigation, sign out and the copyright notice. */
export default function AdminShell({ children }: { children: ReactNode }) {
  const [who, setWho] = useState('')
  useEffect(() => { operatorName().then(setWho) }, [])
  return (
    <div className="flex h-screen bg-navy-900 text-slate-100">
      <aside className="flex w-56 shrink-0 flex-col border-r border-navy-700 bg-navy-950">
        <div className="rc-text-gradient px-5 py-5 text-lg font-bold">ReLU Cloud</div>
        <nav className="flex-1 space-y-1 px-3 text-sm">
          <NavLink to="/admin/requests" className={link}>Approvals</NavLink>
          <NavLink to="/admin/features" className={link}>Tenant features</NavLink>
        </nav>
        <div className="space-y-3 border-t border-navy-700 p-4">
          {who && <p className="truncate text-xs text-slate-400" title={who}>Signed in as <span className="text-slate-200">{who}</span></p>}
          <button className="btn btn-ghost w-full" onClick={() => void logout()}>Sign out</button>
          <p className="text-[10px] leading-snug text-slate-500">Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.</p>
        </div>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">{children}</div>
    </div>
  )
}
