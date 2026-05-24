# Deployment guide

A minimal production deployment of the IT Support Copilot needs:

1. **Azure OpenAI** — a deployment of `gpt-4o-mini` (sufficient for this workload).
2. **Container Apps** — hosts the FastAPI server. Auto-scales between 0–5 replicas.
3. **Azure Bot Service** — the Teams channel. Provides the `botId` referenced in `teams-app/manifest.json`.
4. **User-assigned managed identity** — granted `User.Read.All`, `Group.ReadWrite.All`, `Directory.Read.All` on Microsoft Graph; granted `Cognitive Services User` on the Azure OpenAI account.
5. **Application Insights** — captures every tool call + policy decision for audit.

## Bicep

`bicep/main.bicep` is a deployment sketch sized for a low-volume internal pilot. It's intentionally readable rather than over-engineered.

```bash
az login
az deployment sub create \
  --location eastus \
  --template-file bicep/main.bicep \
  --parameters @bicep/main.parameters.json
```

What's missing for hardening (commented inline in the bicep):

- Private endpoints on Azure OpenAI + Container Apps
- Content filter customization on the OpenAI deployment
- Customer-managed keys (CMK) on App Insights + Container Apps storage
- Regional failover (paired region read replica)
- Front Door + WAF in front of the public Container App endpoint
- Conditional Access policies on the managed identity

## Permissions the managed identity needs (Microsoft Graph)

| Permission | Why |
|---|---|
| `User.Read.All` | `lookup_user` — read profile, department, jobTitle, manager |
| `GroupMember.Read.All` | `check_group_access` — read group memberships |
| `GroupMember.ReadWrite.All` | `request_access` — add user to group (auto-fulfill path only) |
| `Group.Read.All` | Read group display names, descriptions, owners |
| `Directory.Read.All` | Read directory roles for approver role resolution |

Consent must be granted by a tenant admin. The Copilot uses delegated permissions only when running interactively; the production path is **app-only** auth with the managed identity, which avoids per-user consent prompts.

## What runs locally vs. what runs in Azure

| Component | Local (mock mode) | Azure |
|---|---|---|
| Agent loop | `python scripts/demo_chat.py` | Container App (FastAPI) |
| Graph calls | Fixture JSON in `/fixtures/` | Microsoft Graph SDK via managed identity |
| LLM | Deterministic offline router | Azure OpenAI gpt-4o-mini |
| Channel | CLI | Teams via Azure Bot Service |
| Telemetry | stdout | Application Insights |
