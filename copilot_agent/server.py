"""FastAPI server — Bot Framework webhook entry point for Teams.

Production flow:
  Teams  →  Azure Bot Service  →  POST /api/messages  →  this handler  →  agent.run_turn

For local dev without Teams, use the /demo endpoint or scripts/demo_chat.py.

The Bot Framework adapter handles auth (JWT from Bot Service) and adapts the
incoming Activity into the agent's plain-text input. The agent's reply
becomes the outgoing Activity.
"""
from __future__ import annotations

import os
from typing import Optional

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from .agent import run_turn

app = FastAPI(
    title="IT Support Copilot — Bot Framework webhook",
    version="0.1.0",
)


# ─────────────────────────────────────────────────────────
# Health + introspection
# ─────────────────────────────────────────────────────────
@app.get("/")
def root():
    return {
        "service": "it-support-copilot",
        "mode": os.getenv("COPILOT_MODE", "offline"),
        "graph_mode": os.getenv("GRAPH_MODE", "mock"),
    }


@app.get("/health")
def health():
    return {"ok": True}


# ─────────────────────────────────────────────────────────
# Plain demo endpoint — no Bot Framework, used by scripts/demo_chat.py
# ─────────────────────────────────────────────────────────
class DemoTurn(BaseModel):
    message: str
    user_upn: Optional[str] = None


@app.post("/demo")
def demo(turn: DemoTurn):
    result = run_turn(turn.message, user_upn=turn.user_upn)
    return result.to_dict()


# ─────────────────────────────────────────────────────────
# Bot Framework endpoint — what Azure Bot Service POSTs to
# ─────────────────────────────────────────────────────────
@app.post("/api/messages")
async def messages(request: Request):
    """Bot Framework v4 Activity handler.

    Lazy-imports the Bot Framework SDK so the demo path doesn't pay for it.
    """
    try:
        from botbuilder.core import BotFrameworkAdapter, BotFrameworkAdapterSettings, TurnContext
        from botbuilder.schema import Activity
    except ImportError:
        raise HTTPException(
            status_code=501,
            detail="botbuilder-core not installed. Install with: pip install botbuilder-core",
        )

    app_id = os.getenv("MICROSOFT_APP_ID", "")
    app_password = os.getenv("MICROSOFT_APP_PASSWORD", "")
    adapter = BotFrameworkAdapter(BotFrameworkAdapterSettings(app_id, app_password))

    body = await request.json()
    auth_header = request.headers.get("Authorization", "")
    activity = Activity().deserialize(body)

    async def turn_logic(turn_context: TurnContext):
        if activity.type != "message":
            return
        # Extract user UPN from Teams context if present
        upn = None
        if activity.from_property and activity.from_property.aad_object_id:
            # In a real deployment, resolve aad_object_id → UPN via Graph
            upn = None
        result = run_turn(activity.text or "", user_upn=upn)

        reply_text = result.reply
        if result.policy:
            reply_text += f"\n\n_(policy: {result.policy.outcome})_"
        await turn_context.send_activity(reply_text)

    await adapter.process_activity(activity, auth_header, turn_logic)
    return JSONResponse({"ok": True})
