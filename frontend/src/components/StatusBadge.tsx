// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
import type { Status } from '../types'

const styles: Record<Status, string> = {
  PENDING_REVIEW: 'bg-amber-950 text-amber-300 border-amber-800',
  APPROVED: 'bg-emerald-600/20 text-emerald-400 border-emerald-600',
  READY: 'bg-sky-600/20 text-sky-300 border-sky-600',
  REJECTED: 'bg-navy-800 text-slate-400 border-navy-700',
}

export default function StatusBadge({ status }: { status: Status }) {
  return <span className={`rounded-full border px-2 py-0.5 text-xs ${styles[status]}`}>{status.replace('_', ' ')}</span>
}
