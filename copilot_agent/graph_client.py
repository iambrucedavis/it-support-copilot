"""Microsoft Graph wrapper — thin layer over msgraph-sdk for the calls the
copilot needs, with a parallel mock implementation backed by fixture JSON.

The mock implementation is the default. To switch to live Graph:
    GRAPH_MODE=live  +  Azure-CLI sign-in (or a service principal in env vars)

The copilot agent imports `get_graph_client()` and calls the same methods
either way — the choice happens at construction time.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Optional

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"


# ─────────────────────────────────────────────────────────
# Mock implementation — runs offline, no auth
# ─────────────────────────────────────────────────────────
class MockGraphClient:
    """Reads from /fixtures/*.json. Stable, deterministic, no network."""

    def __init__(self) -> None:
        self._users = {u["id"]: u for u in json.loads((FIXTURES / "users.json").read_text())["users"]}
        self._users_by_upn = {u["userPrincipalName"].lower(): u for u in self._users.values()}
        self._groups = json.loads((FIXTURES / "groups.json").read_text())["groups"]

    def get_user(self, user_id_or_upn: str) -> Optional[dict[str, Any]]:
        if user_id_or_upn in self._users:
            return self._users[user_id_or_upn]
        return self._users_by_upn.get(user_id_or_upn.lower())

    def get_user_groups(self, user_id: str) -> list[str]:
        user = self.get_user(user_id)
        return list(user.get("memberOf", [])) if user else []

    def get_group(self, group_id: str) -> Optional[dict[str, Any]]:
        if group_id not in self._groups:
            return None
        return {"id": group_id, **self._groups[group_id]}

    def get_manager(self, user_id: str) -> Optional[dict[str, Any]]:
        user = self.get_user(user_id)
        if not user or not user.get("manager"):
            return None
        return self.get_user(user["manager"])

    def add_user_to_group(self, user_id: str, group_id: str) -> dict[str, Any]:
        """Simulates the Graph POST /groups/{id}/members/$ref call.

        In mock mode this updates the in-memory record so subsequent
        get_user_groups() reflects the change within the same process.
        Persists nothing — restart resets state.
        """
        user = self.get_user(user_id)
        if not user:
            return {"ok": False, "error": "user not found"}
        if group_id not in self._groups:
            return {"ok": False, "error": "group not found"}
        if group_id in user.get("memberOf", []):
            return {"ok": True, "already_member": True}
        user.setdefault("memberOf", []).append(group_id)
        return {"ok": True, "group_id": group_id, "user_id": user_id}


# ─────────────────────────────────────────────────────────
# Live implementation — Microsoft Graph SDK
# ─────────────────────────────────────────────────────────
class LiveGraphClient:
    """Live Microsoft Graph wrapper. Constructed on demand to avoid auth
    cost when running in mock mode."""

    def __init__(self) -> None:
        # Lazy imports — the live path only runs when explicitly chosen
        from azure.identity import DefaultAzureCredential  # noqa: F401
        from msgraph import GraphServiceClient  # noqa: F401

        from azure.identity import DefaultAzureCredential
        from msgraph import GraphServiceClient

        credential = DefaultAzureCredential()
        self._client = GraphServiceClient(credentials=credential, scopes=["https://graph.microsoft.com/.default"])

    def get_user(self, user_id_or_upn: str) -> Optional[dict[str, Any]]:
        # Implementation note: msgraph-sdk uses async; for brevity this
        # is sketched. A production version awaits the SDK call.
        raise NotImplementedError("Live Graph integration is documented; portfolio demo runs in mock mode.")

    def get_user_groups(self, user_id: str) -> list[str]:
        raise NotImplementedError

    def get_group(self, group_id: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def get_manager(self, user_id: str) -> Optional[dict[str, Any]]:
        raise NotImplementedError

    def add_user_to_group(self, user_id: str, group_id: str) -> dict[str, Any]:
        raise NotImplementedError


# ─────────────────────────────────────────────────────────
# Construction
# ─────────────────────────────────────────────────────────
_singleton: Optional[Any] = None


def get_graph_client() -> Any:
    """Return the configured Graph client. Mock by default."""
    global _singleton
    if _singleton is not None:
        return _singleton
    mode = os.getenv("GRAPH_MODE", "mock").lower()
    _singleton = LiveGraphClient() if mode == "live" else MockGraphClient()
    return _singleton
