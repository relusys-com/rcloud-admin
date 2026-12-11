# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""A mock of the REAL engine's tenant API (rcloud-engine app/tenant_routes.py), used for tests (task D2). It behaves like the engine where that matters:
create is resumable, a finished tenant answers 409, a 'running' tenant is read back with steps in progress, failures can be injected per call, and
every request it receives is recorded (with the bearer token) so a test can see exactly what the portal sent. Like the real engine it answers a create
only when the tenant is fully made, and the 201 body carries an `admin` block with a one-time password that the portal must ignore."""
import json

import httpx

# Deliberately NOT the names the portal used to look for: the portal must work with whatever jobs the engine lists.
STEPS = ("provision", "tenant-realm", "welcome-mail-hook", "hub-hook")
LEAKY_PLAYBOOK_TAIL = ("TASK [print admin password] ok: [localhost] => msg: Admin password: Zk8Qm2Vx7Lp4Wc9Ba3Tn5Rd1 "
                       "PLAY RECAP localhost : ok=14 changed=6 failed=1")


class MockEngine:
    def __init__(self, token="a-valid-engine-token-0123456789"):
        self.token = token
        self.tenants: dict[str, dict] = {}                 # id -> {"steps": {...}, "name", "admin_email", "db_gb"}
        self.requests: list[dict] = []                     # every request, newest last
        self.script: list = []                             # queued behaviours for the next POST calls: "ok" | ("status", n) | "timeout" | "running" | ("fail", step)
        self.leak_password = False                         # when a step fails, put a playbook tail with a password in its detail

    # ----------------------------------------------------------------------------------------------------- httpx plumbing
    def client(self) -> httpx.Client:
        return httpx.Client(transport=httpx.MockTransport(self._handle))

    def _handle(self, req: httpx.Request) -> httpx.Response:
        body = json.loads(req.content) if req.content else None
        self.requests.append({"method": req.method, "path": req.url.path, "body": body, "auth": req.headers.get("authorization", "")})
        if req.headers.get("authorization") != f"Bearer {self.token}":
            return httpx.Response(401, json={"detail": "Invalid token"})
        parts = [p for p in req.url.path.split("/") if p]
        if req.method == "POST" and parts == ["tenants"]:
            return self._post(body)
        if req.method == "GET" and len(parts) == 2 and parts[0] == "tenants":
            if parts[1] not in self.tenants:
                return httpx.Response(404, json={"detail": "No provisioning record for this tenant"})
            return httpx.Response(200, json={"tenant_id": parts[1], "steps": self.tenants[parts[1]]["steps"], "databases": []})
        return httpx.Response(404, json={"detail": "Not Found"})

    def _steps(self, state_for: dict) -> dict:
        return {n: {"state": state_for.get(n, "pending"), "detail": None} for n in STEPS}

    def _post(self, body):
        action = self.script.pop(0) if self.script else "ok"
        if isinstance(action, tuple) and action[0] == "status":
            return httpx.Response(action[1], json={"detail": self._detail_for(action[1])})
        if action == "timeout":
            raise httpx.ReadTimeout("read timed out")
        if action == "connect":
            raise httpx.ConnectError("refused")
        if action == "garbage":
            return httpx.Response(201, content=b"<html>not json</html>")
        if action == "no-steps":
            return httpx.Response(201, json={"tenant_id": body["id"], "steps": {}})
        tid = body["id"]
        if tid in self.tenants and all(v["state"] == "done" for v in self.tenants[tid]["steps"].values()):
            return httpx.Response(409, json={"detail": f"tenant '{tid}' already exists"})
        rec = self.tenants.setdefault(tid, {"name": body["name"], "admin_email": body["admin_email"], "db_gb": body.get("db_gb"), "steps": self._steps({})})
        if action == "running":
            rec["steps"] = self._steps({"provision": "done"})
        elif isinstance(action, tuple) and action[0] == "fail":
            failed = action[1]
            rec["steps"] = self._steps({n: "done" for n in STEPS[: STEPS.index(failed)]})
            rec["steps"][failed] = {"state": "failed", "detail": LEAKY_PLAYBOOK_TAIL if self.leak_password else "tenant manager step failed (500): boom"}
            # the real engine (#193) hands the one-time password over even when a LATER step failed: it is in an "admin" block next to "detail"
            return httpx.Response(502, json={"detail": rec["steps"][failed]["detail"], "admin": {"username": "admin-acme", "password": "MUST-NEVER-BE-COPIED-Zk8Qm2Vx7Lp4", "note": "Shown once"}})
        else:
            rec["steps"] = self._steps({n: "done" for n in STEPS})
        return httpx.Response(201, json={"tenant_id": tid, "steps": rec["steps"], "admin_password": "MUST-NEVER-BE-COPIED-Zk8Qm2Vx7Lp4",
                                         "admin": {"username": "admin-acme", "password": "MUST-NEVER-BE-COPIED-Zk8Qm2Vx7Lp4", "note": "Shown once"},
                                         "welcome_mail": {"sent": True, "reason": "welcome-mail-reason-text"}})

    @staticmethod
    def _detail_for(status):
        return {400: "bad input", 401: "Invalid token", 403: "Operator access required", 409: "another operation on this tenant is already running; wait for it to finish",
                502: "tenant manager unreachable: ConnectError", 503: "Tenant provisioning is not enabled on this engine"}.get(status, "error")

    # ------------------------------------------------------------------------------------------------------------- helpers
    def gets(self):
        return [r for r in self.requests if r["method"] == "GET"]

    def posts(self):
        return [r for r in self.requests if r["method"] == "POST"]

