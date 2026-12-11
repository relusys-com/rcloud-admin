// Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
export type Status = 'PENDING_REVIEW' | 'APPROVED' | 'READY' | 'REJECTED'

export interface Profile {
  plan: string
  sso_provider: string
  db_quota_gb?: number | null   // total GB for the tenant's managed databases; absent on requests approved before B2
  set_by?: string | null
  set_at?: string | null
}

export interface ProvisioningStep { state: 'pending' | 'done' | 'failed'; detail?: string | null }
export interface Provisioning {   // the real engine's progress for an approved request (task D); never holds a password
  state: 'not_started' | 'requested' | 'failed' | 'ready'
  steps: Record<string, ProvisioningStep>
  error?: string | null
  attempts: number
  last_attempt_at?: string | null
  ready_at?: string | null
}

export interface Tenant {
  request_ref: string          // REQ-0001: the portal's handle on the request
  tenant_id?: string | null    // the slug ops choose at review; empty until then, locked at approval
  status: Status
  created_at: string
  updated_at: string
  decided_at?: string | null
  decided_by?: string | null
  decision_note?: string | null
  email_verified_at?: string | null   // when the applicant pressed the confirm button; ops see it, the applicant is never told
  decision_note_shareable?: boolean   // reject only: the applicant sees the note (plan 12.6)
  organization: { company_name: string; official_domain?: string | null; data_residency: string }   // domain is optional (plan 12.7)
  contact: { name: string; work_email: string; role: string; phone: string }
  provisioning_profile?: Profile | null
  provisioning?: Provisioning | null
}

export type TrustLevel = 'company_email' | 'mismatch' | 'free_mail' | 'no_domain'
export interface Trust { level: TrustLevel; text: string }   // advice for ops on the review page; never blocks and is never shown to the applicant

export interface EngineResult {
  state: 'synced' | 'failed' | 'disabled'
  detail: string
  admin_email: string
  created: boolean
}

export interface EngineSync {
  state: 'synced' | 'failed'
  detail: string
  admin_email: string
  attempted_at: string
}
