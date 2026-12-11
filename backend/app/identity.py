# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Tenant id rules (plan 12.3). The portal has two identifiers:

  request reference  REQ-0001   the portal's own handle on a request; never sent to the engine
  tenant id (slug)   acme       chosen by ops at review; becomes the Keycloak realm, the tenant-<id> group, <id>.t.relucloud.in and the
                                tenant_id sent to the engine's POST /tenants

The slug rules are the engine's (rcloud-engine app/tenant_identity.py), copied here and kept equal by a test that compares them with
the engine's source when it is present. The portal also refuses the SDK's reserved labels, which the engine does not check for tenants.
"""
import re

TENANT_ID_RE = re.compile(r"^[a-z][a-z0-9-]{1,29}$")
# Realms that exist for the platform itself (the engine's RESERVED_IDS)
ENGINE_RESERVED_IDS = frozenset({"master", "relucloud", "relusys", "admin", "platform"})
# relucloud_sdk.urls.RESERVED_LABELS: service names that are hostnames under the platform domain, so a tenant must not take them
SDK_RESERVED_LABELS = frozenset({
    "admin", "agent", "ai-api", "alertmanager", "api", "app", "appcraft", "appdeploy", "auth", "autoconfig", "autodiscover", "billing",
    "billing-api", "calendar", "chat", "crm", "docs", "drive", "fn", "functions", "get", "grafana", "harbor", "hook", "imap", "keycloak",
    "login", "loki", "mail", "manageddb", "meet", "minio", "mlflow", "models", "mx", "nlp", "ns1", "ns2", "prometheus", "proxmox",
    "redpanda", "registry", "sa", "smtp", "static", "status", "store", "support", "teleport", "testc", "traefik", "training", "vault",
    "webhooks", "webmail", "www",
})
RESERVED = ENGINE_RESERVED_IDS | SDK_RESERVED_LABELS
REQUEST_REF_RE = re.compile(r"^REQ-[0-9]{4,}$")


class InvalidTenantId(ValueError):
    pass


def validate_tenant_id(tenant_id: str) -> str:
    """The id unchanged if valid. Never normalises: the id typed is the id created, so a typo is refused, not fixed."""
    if not isinstance(tenant_id, str) or not TENANT_ID_RE.fullmatch(tenant_id):
        raise InvalidTenantId("must be 2-30 characters: lowercase letters, digits and '-', starting with a letter")
    if tenant_id.endswith("-") or "--" in tenant_id:
        raise InvalidTenantId("must not end with '-' or contain '--'")
    if tenant_id in RESERVED:
        raise InvalidTenantId(f"'{tenant_id}' is reserved")
    return tenant_id
