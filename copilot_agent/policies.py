"""Access-request policy engine — decides between self-serve, auto-fulfill, and escalate.

The agent calls `evaluate_request(...)` after a tool resolves what the user
is asking for. The policy decision is *deterministic and explainable*: same
input, same output, same trail of reasoning the audit log can reference.

This is intentionally rule-based (not LLM-based). The LLM's job is to
understand the request and pick the right tool; the policy's job is to
say what happens next.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal, Optional

Outcome = Literal["self_serve", "auto_fulfill", "escalate", "deny"]


@dataclass
class PolicyDecision:
    outcome: Outcome
    reason: str
    next_action: str
    approver_role: Optional[str] = None

    def to_dict(self) -> dict[str, Any]:
        return {
            "outcome": self.outcome,
            "reason": self.reason,
            "next_action": self.next_action,
            "approver_role": self.approver_role,
        }


# ─────────────────────────────────────────────────────────
# Decision table
# ─────────────────────────────────────────────────────────
def evaluate_request(
    user: dict[str, Any],
    group: Optional[dict[str, Any]],
    kb_article: Optional[dict[str, Any]] = None,
) -> PolicyDecision:
    """Map a user + access target (group or KB article) to an outcome.

    Order of checks matters — the first matching rule wins:

      1. Account disabled                         → deny
      2. KB article marked self_service           → self_serve
      3. Group policy = auto-on-join              → auto_fulfill
      4. Group policy = self-serve                → auto_fulfill (with audit)
      5. Department-restricted, wrong dept        → deny
      6. Group policy = manager-approval          → escalate(approver_role)
      7. Group policy = compliance-approval       → escalate(approver_role)
      8. Group policy = elevated-approval         → escalate(approver_role)
      9. Group policy = exec-only                 → escalate(approver_role)
     10. Fallback                                 → escalate("it-support")
    """
    # 1. Disabled account → hard stop
    if not user.get("accountEnabled", True):
        return PolicyDecision(
            outcome="deny",
            reason="User account is disabled.",
            next_action="No action taken. If reactivation is needed, manager must open an HR ticket.",
        )

    # 2. KB self-service is the cheapest path — answer with the article
    if kb_article and kb_article.get("self_service"):
        return PolicyDecision(
            outcome="self_serve",
            reason=f"KB article {kb_article['id']} covers this — fully self-service.",
            next_action=f"Send the KB summary + body in the reply. Reference id {kb_article['id']}.",
        )

    if group is None:
        if kb_article:
            return PolicyDecision(
                outcome="escalate",
                reason=f"KB {kb_article['id']} '{kb_article['title']}' applies but requires a ticket (not self-service).",
                next_action=f"Open an IT ticket and attach the KB summary as context. Reference {kb_article['id']}.",
                approver_role="it-support",
            )
        return PolicyDecision(
            outcome="escalate",
            reason="No matching group resolved; ambiguous request needs a human.",
            next_action="Open an IT ticket and route to L1 support with the original message.",
            approver_role="it-support",
        )

    policy = group.get("policy")
    approver = group.get("approver_role")

    # 5. Department restriction
    dept_restricted = group.get("department_restricted")
    if dept_restricted and user.get("department") != dept_restricted:
        return PolicyDecision(
            outcome="deny",
            reason=f"Group {group['id']} is restricted to {dept_restricted}; user is in {user.get('department') or 'unknown'}.",
            next_action="Reply declining the request and explain the department restriction.",
        )

    # 3 & 4. Self-serve groups
    if policy in ("auto-on-join", "self-serve"):
        return PolicyDecision(
            outcome="auto_fulfill",
            reason=f"Group {group['id']} policy is '{policy}' — eligible for auto-fulfillment.",
            next_action=f"Call request_access(user_id={user['id']!r}, group_id={group['id']!r}) and confirm in chat.",
        )

    # 6–9. Approval required
    if policy in ("manager-approval", "compliance-approval", "elevated-approval", "exec-only", "manager-only", "scoped"):
        return PolicyDecision(
            outcome="escalate",
            reason=f"Group {group['id']} policy '{policy}' requires {approver or 'manager'} approval.",
            next_action=f"Open an approval request routed to {approver or 'manager'}; notify the user of expected SLA.",
            approver_role=approver or "manager",
        )

    # Special-case: elevated training requirement
    if group.get("training_required"):
        return PolicyDecision(
            outcome="escalate",
            reason=f"Group {group['id']} requires training '{group['training_required']}' before request.",
            next_action="Reply with the training requirement and the enrollment link. Suggest re-requesting after completion.",
            approver_role=approver,
        )

    # 10. Fallback
    return PolicyDecision(
        outcome="escalate",
        reason=f"Unrecognized policy '{policy}' on group {group['id']}.",
        next_action="Route to L1 IT support.",
        approver_role="it-support",
    )
