// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
interface Props {
  note: string
  onNote: (v: string) => void
  shareable: boolean
  onShareable: (v: boolean) => void
  /** Where the box sits: the wording says what happens to the note on each decision. */
  placeholder?: string
}

export const NOTE_MAX = 1000

/**
 * ops' note on a decision, and the choice (plan 12.6, Q9) of whether the applicant sees it. The note is always kept for ops; it reaches the applicant
 * only on a REJECTION and only when this box is ticked. Unticked is the default, so nothing is shared by accident.
 */
export default function DecisionNote({ note, onNote, shareable, onShareable, placeholder }: Props) {
  const has = note.trim().length > 0
  return (
    <div className="mt-3">
      <textarea className="field" rows={3} maxLength={NOTE_MAX} placeholder={placeholder ?? 'Decision note (optional)'} value={note}
        aria-label="Decision note" onChange={(e) => onNote(e.target.value)} />
      <div className="mt-1 flex items-start justify-between gap-3">
        <label className={`flex items-start gap-2 text-xs ${has ? 'text-slate-200' : 'text-slate-500'}`}>
          <input type="checkbox" className="mt-0.5" checked={shareable && has} disabled={!has} onChange={(e) => onShareable(e.target.checked)} />
          <span>
            Share this note with the applicant if you reject.
            <span className="block text-[11px] text-slate-500">
              {has ? 'Unticked, the note stays with ops. It is never shared when you approve.' : 'Write a note to be able to share it.'}
            </span>
          </span>
        </label>
        <span className="shrink-0 text-[11px] text-slate-500">{note.length}/{NOTE_MAX}</span>
      </div>
    </div>
  )
}
