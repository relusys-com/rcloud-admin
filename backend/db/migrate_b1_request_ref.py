# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task B1: requests are keyed by request_ref (REQ-0001); tenant_id becomes the slug ops choose, unique and nullable.

    DATABASE_URL=postgresql://... python db/migrate_b1_request_ref.py

Idempotent: a database already migrated is left alone. Existing rows keep their old id as their tenant_id (it is already a valid
engine slug) and get a REQ-nnnn reference in creation order. Runs in one transaction, so a failure changes nothing.
"""
import json
import os
import sys

import psycopg


def main() -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("set DATABASE_URL")
    with psycopg.connect(url) as c:
        with c.transaction():
            cols = {r[0] for r in c.execute("SELECT column_name FROM information_schema.columns WHERE table_name = 'onboarding_requests'")}
            if "request_ref" in cols:
                print("already migrated")
                return
            c.execute("ALTER TABLE engine_sync DROP CONSTRAINT IF EXISTS engine_sync_tenant_id_fkey")
            c.execute("ALTER TABLE engine_sync RENAME COLUMN tenant_id TO request_ref")
            c.execute("ALTER TABLE onboarding_requests ADD COLUMN request_ref TEXT")
            rows = c.execute("SELECT tenant_id, doc FROM onboarding_requests ORDER BY created_at, tenant_id").fetchall()
            old_to_ref = {}
            for n, (old_id, doc) in enumerate(rows, start=1):
                ref = f"REQ-{n:04d}"
                old_to_ref[old_id] = ref
                doc = {**(doc if isinstance(doc, dict) else json.loads(doc)), "request_ref": ref, "tenant_id": old_id}
                c.execute("UPDATE onboarding_requests SET request_ref = %s, doc = %s::jsonb WHERE tenant_id = %s", (ref, json.dumps(doc), old_id))
            for old_id, ref in old_to_ref.items():
                c.execute("UPDATE engine_sync SET request_ref = %s WHERE request_ref = %s", (ref, old_id))
            c.execute("ALTER TABLE onboarding_requests DROP CONSTRAINT onboarding_requests_pkey")
            c.execute("ALTER TABLE onboarding_requests ALTER COLUMN request_ref SET NOT NULL")
            c.execute("ALTER TABLE onboarding_requests ADD PRIMARY KEY (request_ref)")
            c.execute("ALTER TABLE onboarding_requests ALTER COLUMN tenant_id DROP NOT NULL")
            c.execute("CREATE UNIQUE INDEX onboarding_requests_tenant_id_key ON onboarding_requests (tenant_id) WHERE tenant_id IS NOT NULL")
            c.execute("ALTER TABLE engine_sync ADD CONSTRAINT engine_sync_request_ref_fkey "
                      "FOREIGN KEY (request_ref) REFERENCES onboarding_requests (request_ref) ON DELETE CASCADE")
            c.execute("CREATE SEQUENCE IF NOT EXISTS request_ref_seq")
            c.execute("SELECT setval('request_ref_seq', %s, %s)", (max(len(rows), 1), len(rows) > 0))
    print(f"migrated {len(rows)} request(s)")


if __name__ == "__main__":
    main()
