# it-support-copilot

**A Microsoft Teams copilot that handles internal IT requests end-to-end.**
Bot Framework on the Teams side, Azure OpenAI for reasoning, Microsoft Graph for everything identity, an in-process policy engine that decides between self-serve / auto-fulfill / escalate / deny.

Runs against a real tenant when given credentials, runs offline against fixture data by default — so the demo always works.

---

## What it does

A user DMs the copilot in Teams. The agent figures out who they are, what they're asking, then resolves the right next step:

| Outcome | When | Example |
|---|---|---|
| **`self_serve`** | A KB article fully answers the question | "How do I reset my password?" → article + link |
| **`auto_fulfill`** | The user is eligible for the group/access without approval | "I need VPN access" → adds them to the VPN group, audits the action |
| **`escalate`** | Approval is required by a named role | "I need prod deploy access" → opens approval request routed to VP Engineering |
| **`deny`** | Hard rule violation (disabled account, wrong department, etc.) | A Sales rep asking for Finance · SOX → denied with reason |

The split between LLM reasoning and rule-based policy is deliberate. The LLM understands the request and picks tools; the policy engine decides what happens — deterministic, auditable, not subject to prompt injection.

---

## Architecture

```
   Teams                                  Container App (Azure)
 ┌────────┐    POST /api/messages    ┌────────────────────────────┐
 │  User  │ ───────────────────────▶ │   FastAPI · Bot Framework  │
 └────────┘                           │            │                │
                                      │            ▼                │
                                      │      agent.run_turn         │
                                      │      ┌───────────┐          │
                                      │      │   tools   │ ─┐       │
                                      │      └───────────┘  │       │
                                      │                     │       │
                                      │     Azure OpenAI ◀──┘       │
                                      │     (gpt-4o-mini)           │
                                      │            │                │
                                      │            ▼                │
                                      │     policies.evaluate       │
                                      │     ┌──────────────┐        │
                                      │     │ deterministic │       │
                                      │     │ rules        │        │
                                      │     └──────────────┘        │
                                      └──────────┬─────────────────┘
                                                  │
                ┌─────────────────────────────────┼─────────────────┐
                ▼                                 ▼                 ▼
        Microsoft Graph              Application Insights      Teams reply
        (managed identity)           (every tool call          (with policy
        - User.Read.All               + policy decision         decision footer)
        - GroupMember.ReadWrite       audited)
```

---

## Quick start — local demo (no Azure)

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt

# REPL mode — pick a user, ask questions
python scripts/demo_chat.py --user bryan.jenkins@contoso.com

# Or replay a saved transcript
python scripts/demo_chat.py --replay examples/conversations/vpn-self-serve.transcript.json
```

Default mode is **offline** — no LLM, no Microsoft Graph, no API keys. The deterministic router handles a handful of canonical requests so the demo runs anywhere. Switch to LLM mode by setting `COPILOT_MODE=openai` (with `OPENAI_API_KEY`) or `COPILOT_MODE=azure` (with `AZURE_OPENAI_*` env vars).

Four sample transcripts ship in `examples/conversations/`:

- `vpn-self-serve` — self-fulfillment via auto-on-join policy
- `password-self-serve` — KB article reply
- `prod-deploy-escalate` — elevated-approval escalation
- `finance-sox-deny` — department-restricted hard deny

---

## Running against a real tenant

Two changes:

1. Set `GRAPH_MODE=live` and authenticate (`az login` or service principal env vars). The Graph client uses `DefaultAzureCredential` — works with managed identity in production, with Azure CLI locally.
2. Set `COPILOT_MODE=azure` and configure your Azure OpenAI deployment.

```bash
export GRAPH_MODE=live
export COPILOT_MODE=azure
export AZURE_OPENAI_ENDPOINT=https://your-aoi.openai.azure.com
export AZURE_OPENAI_API_KEY=...
export AZURE_OPENAI_DEPLOYMENT=gpt-4o-mini

uvicorn copilot_agent.server:app --port 8000
```

For the full Teams deployment story (Bot Service registration, Container Apps, Bicep templates), see `deploy/README.md`.

---

## The four tools

| Tool | Purpose | Side effects |
|---|---|---|
| `lookup_user(upn)` | Resolve a UPN to a user record (department, manager, group memberships) | None |
| `check_group_access(user_id, group_id)` | Is the user in the group? What's the group's access policy? | None |
| `request_access(user_id, group_id, justification)` | Add user to group (only after policy returns auto_fulfill) | **Mutates Graph** |
| `search_kb(query)` | Find the top KB articles by tag/title/summary scoring | None |

The runtime guards `request_access` — even if the LLM tries to call it without the policy engine approving, the wrapper checks the decision first. The LLM can't bypass the gate.

---

## Repo layout

```
it-support-copilot/
├── copilot_agent/
│   ├── agent.py         # turn loop · LLM mode + offline mode
│   ├── policies.py      # deterministic access policy engine
│   ├── tools.py         # 4 tools + OpenAI tool schemas
│   ├── graph_client.py  # mock + live Microsoft Graph
│   └── server.py        # FastAPI + Bot Framework endpoint
├── fixtures/            # mock users, groups, KB
├── scripts/
│   └── demo_chat.py     # REPL + transcript replay
├── examples/conversations/   # 4 committed transcripts
├── teams-app/
│   ├── manifest.json    # Teams app manifest
│   └── README.md        # sideload guide
├── deploy/
│   ├── bicep/main.bicep # Azure resource sketch
│   └── README.md        # deployment guide
├── requirements.txt
└── README.md
```

---

## Honest limits

- **The offline router is intentionally narrow.** It matches a handful of canonical phrasings so the demo always works. In a real deployment the LLM picks up the long tail — this is exactly the production-vs-research trade-off pattern from other projects in the portfolio.
- **`request_access` is one-direction.** No `revoke_access` is shipped — destructive operations belong behind a separate workflow with an explicit human gate. Mirrors the pattern in the [AI Agent Governance Console](https://iambrucedavis.com/013-axe-provenance.html).
- **The Bot Framework integration assumes single-turn requests.** Multi-turn conversational state (e.g., "what about for that group I mentioned earlier?") would need a session store. Out of scope for this demo; trivially added with Cosmos DB or even FastAPI's session middleware.
- **No PII redaction layer on logs.** Application Insights captures tool arguments verbatim — fine for an internal tool, but a customer-facing copilot would need a PII filter in front of the logger.

---

## License

MIT. Use it, fork it, ship it.

Built by Bruce Davis — [iambrucedavis.com](https://iambrucedavis.com)
