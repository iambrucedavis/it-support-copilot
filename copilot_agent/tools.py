"""Agent tools — what the LLM can call.

Each tool returns a JSON-shaped dict the agent can reason over. Tools are
side-effect-free except `request_access`, which mutates the in-memory Graph
state (mock mode) or actually adds a group member (live mode).
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from .graph_client import get_graph_client

FIXTURES = Path(__file__).resolve().parent.parent / "fixtures"
_KB = json.loads((FIXTURES / "kb.json").read_text())["articles"]


# ─────────────────────────────────────────────────────────
# Tool 1 · lookup_user
# ─────────────────────────────────────────────────────────
def lookup_user(user_principal_name: str) -> dict[str, Any]:
    """Look up a user by UPN (work email).

    Returns the user record (id, displayName, department, jobTitle, manager,
    memberOf, accountEnabled) or {"found": false}.
    """
    user = get_graph_client().get_user(user_principal_name)
    if user is None:
        return {"found": False, "user_principal_name": user_principal_name}
    return {"found": True, **user}


# ─────────────────────────────────────────────────────────
# Tool 2 · check_group_access
# ─────────────────────────────────────────────────────────
def check_group_access(user_id: str, group_id: str) -> dict[str, Any]:
    """Check whether a user is already in a group, and surface the group's policy.

    Returns:
        {
            "user_id", "group_id",
            "is_member":  true|false,
            "group":      { displayName, policy, approver_role, ... } | null
        }
    """
    g = get_graph_client()
    user = g.get_user(user_id)
    group = g.get_group(group_id)
    return {
        "user_id": user_id,
        "group_id": group_id,
        "is_member": group_id in (user.get("memberOf", []) if user else []),
        "user_exists": user is not None,
        "group": group,
    }


# ─────────────────────────────────────────────────────────
# Tool 3 · request_access
# ─────────────────────────────────────────────────────────
def request_access(user_id: str, group_id: str, justification: str) -> dict[str, Any]:
    """Fulfill a group-membership request.

    The policy engine should already have approved auto_fulfill before this
    is called. For escalations, route to the approval system instead — do
    not call this tool.

    Args:
        user_id: target user's object ID
        group_id: target group ID
        justification: business reason — logged for audit
    """
    result = get_graph_client().add_user_to_group(user_id, group_id)
    return {**result, "justification": justification}


# ─────────────────────────────────────────────────────────
# Tool 4 · search_kb
# ─────────────────────────────────────────────────────────
def search_kb(query: str, max_results: int = 3) -> dict[str, Any]:
    """Search the IT knowledge base.

    Tag + title + summary scoring (no embeddings — deterministic and cheap).
    Returns up to `max_results` (max 5) articles ranked by relevance.
    """
    max_results = max(1, min(max_results, 5))
    q = set(re.findall(r"[a-z0-9]+", query.lower()))

    scored = []
    for art in _KB:
        title_t = set(re.findall(r"[a-z0-9]+", art["title"].lower()))
        body_t = set(re.findall(r"[a-z0-9]+", art["summary"].lower()))
        tag_t = set(t.lower() for t in art["tags"])
        score = len(q & tag_t) * 4 + len(q & title_t) * 2 + len(q & body_t)
        if score > 0:
            scored.append({**art, "score": score})

    scored.sort(key=lambda x: x["score"], reverse=True)
    return {"query": query, "results": scored[:max_results]}


# ─────────────────────────────────────────────────────────
# OpenAI / Azure OpenAI tool schemas — used by the agent
# ─────────────────────────────────────────────────────────
TOOL_SCHEMAS = [
    {
        "type": "function",
        "function": {
            "name": "lookup_user",
            "description": "Look up an employee by their work email (userPrincipalName). Always call this first to verify the user exists and get their context.",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_principal_name": {"type": "string", "description": "The work email, e.g. 'bryan.jenkins@contoso.com'"}
                },
                "required": ["user_principal_name"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "check_group_access",
            "description": "Check if a user already belongs to a group, and read the group's access policy.",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "group_id": {"type": "string"},
                },
                "required": ["user_id", "group_id"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "request_access",
            "description": "Add a user to a group. Only call this when the policy engine has already returned auto_fulfill.",
            "parameters": {
                "type": "object",
                "properties": {
                    "user_id": {"type": "string"},
                    "group_id": {"type": "string"},
                    "justification": {"type": "string", "description": "Business reason for the request — logged for audit."},
                },
                "required": ["user_id", "group_id", "justification"],
            },
        },
    },
    {
        "type": "function",
        "function": {
            "name": "search_kb",
            "description": "Search the IT knowledge base. Use this when the user's question might already be answered (password reset, MFA, VPN, etc.).",
            "parameters": {
                "type": "object",
                "properties": {
                    "query": {"type": "string"},
                    "max_results": {"type": "integer", "default": 3},
                },
                "required": ["query"],
            },
        },
    },
]

TOOL_DISPATCH = {
    "lookup_user": lookup_user,
    "check_group_access": check_group_access,
    "request_access": request_access,
    "search_kb": search_kb,
}
