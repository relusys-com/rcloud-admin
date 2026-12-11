# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""TenantRepository interface (the v2 swap point) and JSON file implementation."""
import json
import os
import tempfile
import threading
from abc import ABC, abstractmethod
from typing import Optional

from .domain import SsoProvider, Status, Tenant


def _migrate(raw: dict) -> dict:
    """Records saved before the profile was reduced to plan + sso_provider used a nested
    workload/security shape. Keep the two fields ReLU supports and drop the rest.
    A record from before request references existed has none; the stores give it one when they load it (see _legacy_ref)."""
    prof = raw.get("provisioning_profile")
    if isinstance(prof, dict) and ("workload" in prof or "security" in prof):
        w, sec = prof.get("workload") or {}, prof.get("security") or {}
        flat = {"plan": w.get("plan"), "sso_provider": sec.get("sso_provider"),
                "set_by": prof.get("set_by"), "set_at": prof.get("set_at")}
        # an old profile without a plan cannot satisfy the new schema; keep it only if complete
        raw = {**raw, "provisioning_profile": flat if flat["plan"] and flat["sso_provider"] else None}
        prof = raw["provisioning_profile"]
    # SSO values from before the protocol list (OKTA, ENTRA_ID, ...) are not valid any more
    if isinstance(prof, dict) and prof.get("sso_provider") not in {e.value for e in SsoProvider}:
        raw = {**raw, "provisioning_profile": None}
    return raw


class TenantRepository(ABC):
    """A request is addressed by its request_ref (REQ-0001). tenant_id is the slug ops choose at review and is unique among requests."""
    @abstractmethod
    def next_request_ref(self) -> str:
        """The next unused REQ-nnnn. Safe under concurrent calls."""
    @abstractmethod
    def create(self, tenant: Tenant) -> None: ...
    @abstractmethod
    def get_by_ref(self, request_ref: str) -> Optional[Tenant]: ...
    @abstractmethod
    def tenant_id_taken(self, tenant_id: str, except_ref: Optional[str] = None) -> bool:
        """True if another request already holds this slug."""
    @abstractmethod
    def list(self, status: Optional[Status] = None) -> list[Tenant]: ...
    @abstractmethod
    def update(self, tenant: Tenant) -> None: ...
    @abstractmethod
    def mark_email_verified(self, request_ref: str, when) -> Optional[Tenant]:
        """Record that the applicant confirmed their address, ONLY if it is not recorded yet. Returns the request, or None if there is no such
        request. Idempotent: a second call changes nothing and keeps the first time. A targeted write, so it can never be lost to (or lose)
        a concurrent decision or profile update, and update() never touches this field."""
    @abstractmethod
    def record_provisioning(self, request_ref: str, prov: dict, ready: bool = False) -> Optional[Tenant]:
        """Store what the engine reported (task D) on the request. A targeted write: it replaces ONLY the `provisioning` field, so it can never be lost
        to (or lose) a concurrent decision, and update() never touches that field. Only an APPROVED or READY request accepts it. With ready=True it
        also moves APPROVED -> READY in the same atomic step, once and only from APPROVED, and a READY request never moves back. Returns the request
        as stored, or None if there is no such request or it is not in a state that accepts provisioning."""
    @abstractmethod
    def transition_status(self, request_ref: str, from_: Status, to: Status, updates: dict) -> Optional[Tenant]:
        """Atomic compare-and-set. Returns None if current status != from_."""
    @abstractmethod
    def mark_token_used(self, jti: str) -> bool:
        """Returns False if already used."""
    @abstractmethod
    def is_token_used(self, jti: str) -> bool: ...
    @abstractmethod
    def get_feature_flags(self) -> dict[str, bool]: ...
    @abstractmethod
    def set_feature_flags(self, flags: dict[str, bool]) -> None: ...


class JsonFileTenantRepository(TenantRepository):
    """Single-instance only. Writes are serialised by a lock and atomic (temp + rename). Keyed by request_ref."""

    def __init__(self, data_dir: str):
        self._path = os.path.join(data_dir, "tenants.json")
        self._dir = data_dir
        self._lock = threading.RLock()
        os.makedirs(data_dir, exist_ok=True)

    def _read(self) -> dict:
        if not os.path.exists(self._path):
            return {"tenants": {}, "used_jti": []}
        with open(self._path, "r", encoding="utf-8") as f:
            db = json.load(f)
        return self._adopt_legacy(db)

    @staticmethod
    def _adopt_legacy(db: dict) -> dict:
        """Records keyed by the old relu-ten-<hex> id get a request_ref; the old id is kept as their tenant id (it is already a valid slug)."""
        rows = db.get("tenants", {})
        if all("request_ref" in r for r in rows.values()):
            return db
        n = max([int(r["request_ref"][4:]) for r in rows.values() if "request_ref" in r] or [0])
        out = {}
        for key, r in sorted(rows.items(), key=lambda kv: kv[1].get("created_at", "")):
            if "request_ref" not in r:
                n += 1
                r = {**r, "request_ref": f"REQ-{n:04d}", "tenant_id": r.get("tenant_id") or key}
            out[r["request_ref"]] = r
        return {**db, "tenants": out}

    def _write(self, db: dict) -> None:
        fd, tmp = tempfile.mkstemp(dir=self._dir, suffix=".tmp")
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                json.dump(db, f, indent=2)
                f.flush()
                os.fsync(f.fileno())
            os.replace(tmp, self._path)
        except BaseException:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def next_request_ref(self) -> str:
        with self._lock:
            n = max([int(r["request_ref"][4:]) for r in self._read()["tenants"].values()] or [0])
        return f"REQ-{n + 1:04d}"

    def create(self, tenant: Tenant) -> None:
        with self._lock:
            db = self._read()
            if tenant.request_ref in db["tenants"]:
                raise ValueError("duplicate request_ref")
            db["tenants"][tenant.request_ref] = json.loads(tenant.model_dump_json())
            self._write(db)

    def get_by_ref(self, request_ref: str) -> Optional[Tenant]:
        with self._lock:
            raw = self._read()["tenants"].get(request_ref)
        return Tenant.model_validate(_migrate(raw)) if raw else None

    def tenant_id_taken(self, tenant_id: str, except_ref: Optional[str] = None) -> bool:
        with self._lock:
            return any(r.get("tenant_id") == tenant_id and r["request_ref"] != except_ref for r in self._read()["tenants"].values())

    def list(self, status: Optional[Status] = None) -> list[Tenant]:
        with self._lock:
            rows = [Tenant.model_validate(_migrate(r)) for r in self._read()["tenants"].values()]
        if status:
            rows = [r for r in rows if r.status == status]
        return sorted(rows, key=lambda t: t.created_at, reverse=True)

    def update(self, tenant: Tenant) -> None:
        with self._lock:
            db = self._read()
            if tenant.request_ref not in db["tenants"]:
                raise KeyError(tenant.request_ref)
            old = db["tenants"][tenant.request_ref]
            kept = old.get("email_verified_at")            # a full-record write must not undo a confirmation
            new = json.loads(tenant.model_dump_json())
            if kept:
                new["email_verified_at"] = kept
            if old.get("provisioning") is not None:        # nor what the engine reported, nor a READY status
                new["provisioning"] = old["provisioning"]
                if old.get("status") == "READY":
                    new["status"] = "READY"
            db["tenants"][tenant.request_ref] = new
            self._write(db)

    def mark_email_verified(self, request_ref, when):
        with self._lock:
            db = self._read()
            raw = db["tenants"].get(request_ref)
            if not raw:
                return None
            if not raw.get("email_verified_at"):
                raw["email_verified_at"] = when.isoformat()
                self._write(db)
            return Tenant.model_validate(_migrate(raw))

    def record_provisioning(self, request_ref, prov, ready=False):
        with self._lock:
            db = self._read()
            raw = db["tenants"].get(request_ref)
            if not raw or raw["status"] not in ("APPROVED", "READY"):
                return None
            raw["provisioning"] = prov
            if ready and raw["status"] == "APPROVED":
                raw["status"] = "READY"
            self._write(db)
            return Tenant.model_validate(_migrate(raw))

    def transition_status(self, request_ref, from_, to, updates):
        with self._lock:
            db = self._read()
            raw = db["tenants"].get(request_ref)
            if not raw or raw["status"] != from_.value:
                return None
            if updates.get("tenant_id") and any(r.get("tenant_id") == updates["tenant_id"] and r["request_ref"] != request_ref
                                                for r in db["tenants"].values()):
                raise ValueError("tenant_id already taken")
            t = Tenant.model_validate(_migrate(raw)).model_copy(update={**updates, "status": to})
            db["tenants"][request_ref] = json.loads(t.model_dump_json())          # raw is the record just read under the lock: its confirmation is kept
            self._write(db)
            return t

    def mark_token_used(self, jti: str) -> bool:
        with self._lock:
            db = self._read()
            if jti in db["used_jti"]:
                return False
            db["used_jti"].append(jti)
            self._write(db)
            return True

    def is_token_used(self, jti: str) -> bool:
        with self._lock:
            return jti in self._read()["used_jti"]

    def get_feature_flags(self) -> dict[str, bool]:
        with self._lock:
            return dict(self._read().get("feature_flags", {}))

    def set_feature_flags(self, flags: dict[str, bool]) -> None:
        with self._lock:
            db = self._read()
            db["feature_flags"] = flags
            self._write(db)


class PostgresTenantRepository(TenantRepository):
    """Postgres store (database tenant_onboarding, see db/schema.sql). Safe on several instances: the status change is one conditional
    UPDATE under a row lock, a request_ref comes from a sequence, a tenant id is held by a unique index, and a link is marked used with
    INSERT ... ON CONFLICT DO NOTHING."""

    def __init__(self, dsn: str, min_size: int = 1, max_size: int = 5):
        from psycopg_pool import ConnectionPool
        self._pool = ConnectionPool(dsn, min_size=min_size, max_size=max_size, open=True, kwargs={"autocommit": True})
        self._pool.wait(timeout=10)

    def close(self) -> None:
        self._pool.close()

    @staticmethod
    def _doc(t: Tenant) -> str:
        return t.model_dump_json()

    @staticmethod
    def _load(doc) -> Tenant:
        return Tenant.model_validate(_migrate(doc if isinstance(doc, dict) else json.loads(doc)))

    def next_request_ref(self) -> str:
        with self._pool.connection() as c:
            return f"REQ-{c.execute('SELECT nextval(%s)', ('request_ref_seq',)).fetchone()[0]:04d}"

    def create(self, tenant: Tenant) -> None:
        with self._pool.connection() as c:
            n = c.execute(
                "INSERT INTO onboarding_requests (request_ref, tenant_id, status, created_at, updated_at, doc) "
                "VALUES (%s, %s, %s, %s, %s, %s::jsonb) ON CONFLICT (request_ref) DO NOTHING",
                (tenant.request_ref, tenant.tenant_id, tenant.status.value, tenant.created_at, tenant.updated_at, self._doc(tenant))).rowcount
        if n == 0:
            raise ValueError("duplicate request_ref")

    def get_by_ref(self, request_ref: str) -> Optional[Tenant]:
        with self._pool.connection() as c:
            row = c.execute("SELECT doc FROM onboarding_requests WHERE request_ref = %s", (request_ref,)).fetchone()
        return self._load(row[0]) if row else None

    def tenant_id_taken(self, tenant_id: str, except_ref: Optional[str] = None) -> bool:
        with self._pool.connection() as c:
            return c.execute("SELECT 1 FROM onboarding_requests WHERE tenant_id = %s AND request_ref IS DISTINCT FROM %s",
                             (tenant_id, except_ref)).fetchone() is not None

    def list(self, status: Optional[Status] = None) -> list[Tenant]:
        sql, args = "SELECT doc FROM onboarding_requests", ()
        if status:
            sql, args = sql + " WHERE status = %s", (status.value,)
        with self._pool.connection() as c:
            rows = c.execute(sql + " ORDER BY created_at DESC", args).fetchall()
        return [self._load(r[0]) for r in rows]

    def update(self, tenant: Tenant) -> None:
        with self._pool.connection() as c:
            # a full-record write must not undo a confirmation, what the engine reported, or a READY status
            n = c.execute("UPDATE onboarding_requests SET "
                          "status = CASE WHEN status = 'READY' THEN 'READY' ELSE %s END, tenant_id = %s, updated_at = %s, "
                          "doc = jsonb_set(jsonb_set("
                          "CASE WHEN (doc->>'email_verified_at') IS NOT NULL "
                          "THEN jsonb_set(%s::jsonb, '{email_verified_at}', to_jsonb(doc->>'email_verified_at')) ELSE %s::jsonb END, "
                          "'{provisioning}', COALESCE(doc->'provisioning', 'null'::jsonb)), "
                          "'{status}', to_jsonb(CASE WHEN status = 'READY' THEN 'READY' ELSE %s END)) "
                          "WHERE request_ref = %s",
                          (tenant.status.value, tenant.tenant_id, tenant.updated_at, self._doc(tenant), self._doc(tenant), tenant.status.value, tenant.request_ref)).rowcount
        if n == 0:
            raise KeyError(tenant.request_ref)

    def mark_email_verified(self, request_ref, when):
        with self._pool.connection() as c:
            # one statement, only if not yet set: concurrent confirms and concurrent decisions cannot lose or overwrite each other
            c.execute("UPDATE onboarding_requests SET doc = jsonb_set(doc, '{email_verified_at}', to_jsonb(%s::text)) "
                      "WHERE request_ref = %s AND (doc->>'email_verified_at') IS NULL", (when.isoformat(), request_ref))
            row = c.execute("SELECT doc FROM onboarding_requests WHERE request_ref = %s", (request_ref,)).fetchone()
        return self._load(row[0]) if row else None

    def record_provisioning(self, request_ref, prov, ready=False):
        import json as _json
        with self._pool.connection() as c, c.transaction():
            row = c.execute("SELECT doc, status FROM onboarding_requests WHERE request_ref = %s FOR UPDATE", (request_ref,)).fetchone()
            if not row or row[1] not in ("APPROVED", "READY"):
                return None
            new_status = "READY" if (ready and row[1] == "APPROVED") else row[1]
            c.execute("UPDATE onboarding_requests SET status = %s, "
                      "doc = jsonb_set(jsonb_set(doc, '{provisioning}', %s::jsonb), '{status}', to_jsonb(%s::text)) WHERE request_ref = %s",
                      (new_status, _json.dumps(prov), new_status, request_ref))
            doc = c.execute("SELECT doc FROM onboarding_requests WHERE request_ref = %s", (request_ref,)).fetchone()[0]
        return self._load(doc)

    def transition_status(self, request_ref, from_, to, updates):
        import psycopg
        with self._pool.connection() as c, c.transaction():
            row = c.execute("SELECT doc FROM onboarding_requests WHERE request_ref = %s AND status = %s FOR UPDATE",
                            (request_ref, from_.value)).fetchone()
            if not row:
                return None
            t = self._load(row[0]).model_copy(update={**updates, "status": to})
            try:
                c.execute("UPDATE onboarding_requests SET status = %s, tenant_id = %s, updated_at = %s, doc = %s::jsonb WHERE request_ref = %s",
                          (to.value, t.tenant_id, t.updated_at, self._doc(t), request_ref))
            except psycopg.errors.UniqueViolation as e:
                raise ValueError("tenant_id already taken") from e
            return t

    def mark_token_used(self, jti: str) -> bool:
        with self._pool.connection() as c:
            return c.execute("INSERT INTO used_action_links (jti) VALUES (%s) ON CONFLICT DO NOTHING", (jti,)).rowcount == 1

    def is_token_used(self, jti: str) -> bool:
        with self._pool.connection() as c:
            return c.execute("SELECT 1 FROM used_action_links WHERE jti = %s", (jti,)).fetchone() is not None

    def get_feature_flags(self) -> dict[str, bool]:
        with self._pool.connection() as c:
            return {k: v for k, v in c.execute("SELECT key, enabled FROM feature_flags").fetchall()}

    def set_feature_flags(self, flags: dict[str, bool]) -> None:
        with self._pool.connection() as c, c.transaction():
            for k, v in flags.items():
                c.execute("INSERT INTO feature_flags (key, enabled) VALUES (%s, %s) "
                          "ON CONFLICT (key) DO UPDATE SET enabled = EXCLUDED.enabled", (k, v))

    # ---- engine sync record (Postgres only) ----
    def record_engine_sync(self, request_ref: str, state: str, detail: str, admin_email: str) -> None:
        with self._pool.connection() as c:
            c.execute("INSERT INTO engine_sync (request_ref, state, detail, admin_email) VALUES (%s, %s, %s, %s) "
                      "ON CONFLICT (request_ref) DO UPDATE SET state = EXCLUDED.state, detail = EXCLUDED.detail, "
                      "admin_email = EXCLUDED.admin_email, attempted_at = NOW()", (request_ref, state, detail[:500], admin_email))

    def get_engine_sync(self, request_ref: str) -> Optional[dict]:
        with self._pool.connection() as c:
            r = c.execute("SELECT state, detail, admin_email, attempted_at FROM engine_sync WHERE request_ref = %s", (request_ref,)).fetchone()
        return {"state": r[0], "detail": r[1], "admin_email": r[2], "attempted_at": r[3].isoformat()} if r else None
