# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""The hub entries (dashboards) that admins can switch on or off for tenants.

The catalogue is code (what exists); the enabled/disabled state is stored through the repository. It applies to every tenant. The hub reads it
(GET /api/internal/hub-features) and hides the entries that are off. Overview, Settings and Users are not here: they are always shown.
`key` is the hub's own name for the entry and must match src/console/features.ts in the hub.
"""
from dataclasses import dataclass


@dataclass(frozen=True)
class Feature:
    key: str
    title: str
    description: str
    icon: str
    default: bool


CATALOGUE: list[Feature] = [
    Feature("deploy", "AppDeploy", "Deploy an app from a repository.", "rocket", True),
    Feature("apps", "Your apps", "The tenant's running apps.", "grid", True),
    Feature("functions", "Functions", "Serverless functions.", "bolt", True),
    Feature("webhooks", "Webhooks", "Webhooks that call functions.", "hook", True),
    Feature("databases", "Managed Database", "The tenant's managed databases.", "db", True),
    Feature("chat", "Chat", "Team chat.", "chat", True),
    Feature("mail", "Mail", "Webmail for the tenant.", "mail", True),
    Feature("dns", "DNS", "The tenant's DNS records.", "globe", True),
    Feature("docs", "Docs", "Platform documentation.", "book", True),
]


def defaults() -> dict[str, bool]:
    return {f.key: f.default for f in CATALOGUE}


def merge(stored: dict[str, bool]) -> dict[str, bool]:
    """Stored values win; features added to the catalogue later fall back to their default."""
    base = defaults()
    base.update({k: bool(v) for k, v in stored.items() if k in base})
    return base
