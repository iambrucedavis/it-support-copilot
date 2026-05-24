"""IT Support Copilot — the agent that runs per Teams turn.

Three modes:
  - azure   : Azure OpenAI (production default for a Microsoft shop)
  - openai  : public OpenAI API (development convenience)
  - offline : deterministic rule-based router — no LLM call, runs without
              keys, useful for CI and screenshot-driven portfolio demos

Mode is chosen by env var COPILOT_MODE; defaults to 'offline'.

The agent loop is a vanilla tool-call loop:
  1. Send user message + system instruction
  2. Model may return tool_calls — execute them, append results
  3. Loop until the model returns a normal assistant message
  4. After the final message, run the policy engine on what was resolved
  5. Return both the assistant text and the structured policy decision
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from typing import Any, Optional

from .policies import PolicyDecision, evaluate_request
from .tools import TOOL_DISPATCH, TOOL_SCHEMAS

SYSTEM_INSTRUCTION = """You are Contoso's IT Support Copilot, deployed inside Microsoft Teams.

Your job for every conversation:

1. Identify the requesting user — call lookup_user(work_email) first if you
   don't already have the user's record from the Teams context.
2. Understand what they're asking. Common patterns:
   - "How do I X" / "I can't X" → call search_kb first
   - "I need access to <thing>" → call check_group_access on the relevant
     group; the policy engine downstream will decide auto-fulfill vs escalate
   - "Reset my <password|MFA>" → search_kb for the self-service path
3. Use tools — don't guess. If you don't know the group ID, search_kb to find
   the canonical doc that references it, or ask the user a short clarifying
   question.
4. After tool calls, summarize for the user in 2–4 sentences. Be specific:
   reference KB article ids, name the approver if escalating, give an ETA when
   you know it. Don't apologize when you're helping efficiently.

Never:
  - Invent group IDs, user emails, or KB article numbers.
  - Call request_access without the policy engine returning auto_fulfill —
    the runtime guards against this anyway.
  - Disclose another user's record without an audit-loggable reason.

When you have enough information, end your turn with a short reply.
The runtime will compute the access-policy outcome from your tool calls
and append it to the Teams response.
"""


@dataclass
class TurnResult:
    reply: str
    tool_calls: list[dict[str, Any]] = field(default_factory=list)
    policy: Optional[PolicyDecision] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "reply": self.reply,
            "tool_calls": self.tool_calls,
            "policy": self.policy.to_dict() if self.policy else None,
        }


# ─────────────────────────────────────────────────────────
# Public entry point
# ─────────────────────────────────────────────────────────
def run_turn(user_message: str, user_upn: Optional[str] = None) -> TurnResult:
    """Run one conversational turn.

    Args:
        user_message: What the user typed in Teams.
        user_upn:     If supplied, the Teams context already knows the user —
                      saves a lookup. Optional.
    """
    mode = os.getenv("COPILOT_MODE", "offline").lower()
    if mode == "azure":
        return _run_llm_turn(user_message, user_upn, provider="azure")
    if mode == "openai":
        return _run_llm_turn(user_message, user_upn, provider="openai")
    return _run_offline_turn(user_message, user_upn)


# ─────────────────────────────────────────────────────────
# LLM-backed turn (Azure OpenAI / OpenAI public)
# ─────────────────────────────────────────────────────────
def _run_llm_turn(user_message: str, user_upn: Optional[str], provider: str) -> TurnResult:
    from openai import AzureOpenAI, OpenAI

    if provider == "azure":
        client = AzureOpenAI(
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
            azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
        )
        model = os.getenv("AZURE_OPENAI_DEPLOYMENT", "gpt-4o-mini")
    else:
        client = OpenAI(api_key=os.environ["OPENAI_API_KEY"])
        model = os.getenv("OPENAI_MODEL", "gpt-4o-mini")

    context = f"Teams user context: {user_upn}\n\n" if user_upn else ""
    messages: list[dict[str, Any]] = [
        {"role": "system", "content": SYSTEM_INSTRUCTION},
        {"role": "user", "content": context + user_message},
    ]

    trace: list[dict[str, Any]] = []
    last_resolved_user: dict[str, Any] | None = None
    last_resolved_group: dict[str, Any] | None = None
    last_kb: dict[str, Any] | None = None

    for _ in range(6):  # bounded loop — guards against runaway tool use
        response = client.chat.completions.create(
            model=model,
            messages=messages,
            tools=TOOL_SCHEMAS,
            tool_choice="auto",
        )
        msg = response.choices[0].message

        if not msg.tool_calls:
            # Final assistant message
            policy = _resolve_policy(last_resolved_user, last_resolved_group, last_kb)
            return TurnResult(reply=msg.content or "", tool_calls=trace, policy=policy)

        # Append the assistant turn with tool calls
        messages.append({
            "role": "assistant",
            "content": msg.content,
            "tool_calls": [tc.model_dump() for tc in msg.tool_calls],
        })

        for tc in msg.tool_calls:
            name = tc.function.name
            args = json.loads(tc.function.arguments or "{}")
            trace.append({"tool": name, "arguments": args})
            try:
                result = TOOL_DISPATCH[name](**args)
            except Exception as e:
                result = {"error": str(e)}

            # Track what got resolved for the policy engine
            if name == "lookup_user" and result.get("found"):
                last_resolved_user = result
            if name == "check_group_access" and result.get("group"):
                last_resolved_group = result["group"]
                if not last_resolved_user and result.get("user_exists"):
                    last_resolved_user = _safe_lookup(result.get("user_id"))
            if name == "search_kb" and result.get("results"):
                last_kb = result["results"][0]

            messages.append({
                "role": "tool",
                "tool_call_id": tc.id,
                "content": json.dumps(result),
            })

    # Loop budget exhausted
    policy = _resolve_policy(last_resolved_user, last_resolved_group, last_kb)
    return TurnResult(
        reply="I've gathered context but couldn't resolve this in one turn. Routing to IT support.",
        tool_calls=trace,
        policy=policy,
    )


def _safe_lookup(user_id: str | None) -> dict[str, Any] | None:
    if not user_id:
        return None
    from .graph_client import get_graph_client
    return get_graph_client().get_user(user_id)


def _resolve_policy(
    user: dict[str, Any] | None,
    group: dict[str, Any] | None,
    kb: dict[str, Any] | None,
) -> PolicyDecision | None:
    if not user:
        return None
    return evaluate_request(user=user, group=group, kb_article=kb)


# ─────────────────────────────────────────────────────────
# Offline router — deterministic, no LLM
# ─────────────────────────────────────────────────────────
# Recognizes a handful of canonical phrasings end-to-end. Intentionally
# narrow: real users won't match every variant, which is honest about
# why production needs an LLM. But the demo always works.

GROUP_KEYWORDS = {
    "g-vpn-users": ["vpn"],
    "g-prod-deploy": ["prod deploy", "production deploy", "deploy access"],
    "g-eng-staff": ["staff engineer", "g-eng-staff", "staff plus"],
    "g-finance-sox": ["sox", "sox reviewer"],
    "g-m365-e5": ["m365 e5", "e5 license", "office e5"],
}

# Each phrase is a *set of tokens* that must ALL be present in the message
# (in any order, anywhere). More forgiving than contiguous-string match —
# "reset my password" matches the {reset, password} set.
KB_KEYWORDS = {
    "KB-IT-001": [{"reset", "password"}, {"forgot", "password"}],
    "KB-IT-002": [{"install", "software"}, {"company", "portal"}, {"install", "app"}],
    "KB-IT-003": [{"vpn"}],
    "KB-IT-006": [{"reset", "mfa"}, {"lost", "authenticator"}, {"new", "phone", "mfa"}],
    "KB-IT-007": [{"laptop", "broken"}, {"new", "laptop"}, {"replace", "laptop"}, {"laptop", "dead"}],
}


def _run_offline_turn(user_message: str, user_upn: Optional[str]) -> TurnResult:
    text = user_message.lower()
    tokens = set(re.findall(r"[a-z0-9]+", text))
    trace: list[dict[str, Any]] = []

    # Extract a UPN from the message if one is present
    if not user_upn:
        m = re.search(r"[a-z0-9._-]+@[a-z0-9.-]+", user_message)
        if m:
            user_upn = m.group(0)

    user = None
    if user_upn:
        result = TOOL_DISPATCH["lookup_user"](user_principal_name=user_upn)
        trace.append({"tool": "lookup_user", "arguments": {"user_principal_name": user_upn}})
        if result.get("found"):
            user = result

    # KB match — token-set: every token in the keyword set must appear in the message
    kb_hit = None
    for kb_id, keyword_sets in KB_KEYWORDS.items():
        match = next((ks for ks in keyword_sets if ks.issubset(tokens)), None)
        if match:
            query = " ".join(sorted(match))
            res = TOOL_DISPATCH["search_kb"](query=query, max_results=1)
            trace.append({"tool": "search_kb", "arguments": {"query": query}})
            if res["results"]:
                kb_hit = res["results"][0]
            break

    # Group match
    group_hit = None
    if user:
        for gid, kws in GROUP_KEYWORDS.items():
            if any(kw in text for kw in kws):
                check = TOOL_DISPATCH["check_group_access"](user_id=user["id"], group_id=gid)
                trace.append({"tool": "check_group_access", "arguments": {"user_id": user["id"], "group_id": gid}})
                group_hit = check["group"]
                break

    if not user:
        return TurnResult(
            reply="I couldn't identify you — please include your work email or run this from inside Teams.",
            tool_calls=trace,
            policy=None,
        )

    policy = evaluate_request(user=user, group=group_hit, kb_article=kb_hit)

    if policy.outcome == "self_serve" and kb_hit:
        reply = f"Try this: {kb_hit['summary']} (ref {kb_hit['id']})"
    elif policy.outcome == "auto_fulfill" and group_hit:
        fulfill = TOOL_DISPATCH["request_access"](
            user_id=user["id"],
            group_id=group_hit["id"],
            justification=f"Request via IT Copilot · message: {user_message[:120]}",
        )
        trace.append({"tool": "request_access", "arguments": {"user_id": user["id"], "group_id": group_hit["id"]}})
        if fulfill.get("ok"):
            reply = f"Done — added you to {group_hit.get('displayName', group_hit['id'])}. Your manager has been notified for the audit trail."
        else:
            reply = f"Couldn't fulfill: {fulfill.get('error', 'unknown error')}"
    elif policy.outcome == "escalate":
        reply = f"This needs {policy.approver_role} approval — I've routed the request. Reason: {policy.reason}"
    elif policy.outcome == "deny":
        reply = f"I can't fulfill this request. {policy.reason}"
    else:
        reply = "Got it — let me hand this off to IT support to confirm what you need."

    return TurnResult(reply=reply, tool_calls=trace, policy=policy)
