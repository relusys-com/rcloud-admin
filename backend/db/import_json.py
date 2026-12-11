# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""One-off, repeatable import of the v1 JSON store (data/tenants.json) into Postgres.

    DATABASE_URL=postgresql://... python db/import_json.py [path/to/tenants.json]

Existing rows are left alone (ON CONFLICT DO NOTHING), so running it again is harmless. The JSON file is not modified.
"""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from app.repository import PostgresTenantRepository  # noqa: E402


def main() -> None:
    url = os.environ.get("DATABASE_URL")
    if not url:
        sys.exit("set DATABASE_URL")
    path = sys.argv[1] if len(sys.argv) > 1 else os.path.join(os.path.dirname(__file__), "..", "..", "data", "tenants.json")
    src = json.load(open(path, encoding="utf-8"))
    repo = PostgresTenantRepository(url)
    added = skipped = 0
    from app.repository import JsonFileTenantRepository
    for raw in JsonFileTenantRepository._adopt_legacy(src).get("tenants", {}).values():   # gives old records a request_ref
        t = repo._load(raw)  # same migration the app applies on read
        if repo.get_by_ref(t.request_ref) or (t.tenant_id and repo.tenant_id_taken(t.tenant_id)):
            skipped += 1
            continue
        repo.create(t)
        added += 1
    for jti in src.get("used_jti", []):
        repo.mark_token_used(jti)
    if src.get("feature_flags"):
        repo.set_feature_flags({**repo.get_feature_flags(), **src["feature_flags"]})
    repo.close()
    print(f"imported {added} request(s), skipped {skipped} already present, {len(src.get('used_jti', []))} used link(s)")


if __name__ == "__main__":
    main()
