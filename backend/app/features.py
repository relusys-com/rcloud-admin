# Copyright (c) 2026 ReLU Technologies Private Limited. All rights reserved.
"""Tenant-facing features that admins can switch on or off.

The catalogue is code (what exists); the enabled/disabled state is stored through the repository.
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
    Feature("dashboard", "Usage dashboard", "Charts of compute, storage and API usage for the tenant.", "chart", True),
    Feature("api_keys", "API keys", "Create and revoke API keys for the tenant's applications.", "key", True),
    Feature("team", "Team members", "Invite colleagues and manage who can sign in.", "users", True),
    Feature("billing", "Billing and invoices", "View invoices and the current month's spend.", "card", False),
    Feature("support", "Support tickets", "Open and follow support requests with the ReLU team.", "help", False),
]


def defaults() -> dict[str, bool]:
    return {f.key: f.default for f in CATALOGUE}


def merge(stored: dict[str, bool]) -> dict[str, bool]:
    """Stored values win; features added to the catalogue later fall back to their default."""
    base = defaults()
    base.update({k: bool(v) for k, v in stored.items() if k in base})
    return base
