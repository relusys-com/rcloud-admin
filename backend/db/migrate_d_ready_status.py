# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Task D: allow the READY status (plan 12.6: reachable only from APPROVED, only once).

    DATABASE_URL=postgresql://... python db/migrate_d_ready_status.py

Idempotent: widens the status CHECK constraint on onboarding_requests to include READY, and does nothing if it already does. One transaction, so a
failure changes nothing. No row is touched.
"""
import os
import sys

import psycopg


def main() -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("set DATABASE_URL")
    with psycopg.connect(url) as c:
        with c.transaction():
            row = c.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conname = 'onboarding_requests_status_check'").fetchone()
            if row and "READY" in row[0]:
                print("already migrated")
                return
            c.execute("ALTER TABLE onboarding_requests DROP CONSTRAINT IF EXISTS onboarding_requests_status_check")
            c.execute("ALTER TABLE onboarding_requests ADD CONSTRAINT onboarding_requests_status_check "
                      "CHECK (status IN ('PENDING_REVIEW', 'APPROVED', 'REJECTED', 'READY'))")
    print("migrated: READY is now an allowed status")


if __name__ == "__main__":
    main()
