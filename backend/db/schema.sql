-- Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
-- Tenant onboarding portal schema (database: tenant_onboarding). Idempotent: safe to run repeatedly on a NEW database.
-- An existing database from before task B1 is upgraded by db/migrate_b1_request_ref.py instead.
-- Each request is one JSONB document (the same shape the API returns). request_ref (REQ-0001) is its key; tenant_id is the slug ops
-- choose at review (unique, empty until then). status is its own column so approve/reject is a single compare-and-set.

CREATE SEQUENCE IF NOT EXISTS request_ref_seq;

CREATE TABLE IF NOT EXISTS onboarding_requests (
  request_ref TEXT PRIMARY KEY,
  tenant_id   TEXT,
  status      TEXT NOT NULL CHECK (status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED', 'READY')),
  created_at  TIMESTAMPTZ NOT NULL,
  updated_at  TIMESTAMPTZ NOT NULL,
  doc         JSONB NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS onboarding_requests_tenant_id_key ON onboarding_requests (tenant_id) WHERE tenant_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS onboarding_requests_status_idx ON onboarding_requests (status, created_at DESC);

CREATE TABLE IF NOT EXISTS used_action_links (
  jti      TEXT PRIMARY KEY,
  used_at  TIMESTAMPTZ NOT NULL DEFAULT NOW()
);

CREATE TABLE IF NOT EXISTS feature_flags (
  key      TEXT PRIMARY KEY,
  enabled  BOOLEAN NOT NULL
);

-- what the engine said when an approved tenant was sent to it (no password is involved anywhere)
CREATE TABLE IF NOT EXISTS engine_sync (
  request_ref  TEXT PRIMARY KEY REFERENCES onboarding_requests (request_ref) ON DELETE CASCADE,
  state        TEXT NOT NULL CHECK (state IN ('synced', 'failed')),
  detail       TEXT,
  admin_email  TEXT,
  attempted_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
