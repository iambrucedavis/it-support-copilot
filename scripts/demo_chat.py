"""Interactive CLI that simulates a Teams chat with the copilot.

Two modes:
  - default: REPL — type messages, get replies, see the policy decision
  - --replay <path>: replay a transcript JSON file (used to regenerate the
    committed sample conversations)

Examples:
    python scripts/demo_chat.py
    python scripts/demo_chat.py --user bryan.jenkins@contoso.com
    python scripts/demo_chat.py --replay examples/conversations/vpn-self-serve.transcript.json
"""
from __future__ import annotations

import json
import sys
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from copilot_agent.agent import run_turn  # noqa: E402

app = typer.Typer(add_completion=False, help="IT Support Copilot — local chat demo")
console = Console()


def _render(result, user_message: str, user_upn: Optional[str]):
    console.print(Panel.fit(
        f"[bold cyan]{user_upn or 'anonymous'}[/]\n{user_message}",
        title="user · Teams DM",
        border_style="cyan",
    ))

    if result.tool_calls:
        tbl = Table(show_header=True, header_style="dim", title="tool calls", title_style="dim")
        tbl.add_column("#", width=3)
        tbl.add_column("tool", style="bold")
        tbl.add_column("arguments")
        for i, call in enumerate(result.tool_calls, 1):
            args_str = ", ".join(f"{k}={v!r}" for k, v in call["arguments"].items())
            tbl.add_row(str(i), call["tool"], args_str)
        console.print(tbl)

    policy_str = ""
    if result.policy:
        color = {"self_serve": "green", "auto_fulfill": "green", "escalate": "yellow", "deny": "red"}.get(result.policy.outcome, "white")
        policy_str = f"\n\n[{color}]policy → {result.policy.outcome.upper()}[/]\n{result.policy.reason}"

    console.print(Panel(
        result.reply + policy_str,
        title="IT Support Copilot",
        border_style="blue",
    ))


@app.command()
def chat(
    user: Optional[str] = typer.Option(None, "--user", "-u", help="UPN to impersonate"),
    replay: Optional[Path] = typer.Option(None, "--replay", "-r", help="Replay a transcript JSON file"),
    save: Optional[Path] = typer.Option(None, "--save", "-s", help="Save the session to this transcript path"),
):
    """Chat with the copilot interactively, or replay a saved transcript."""
    if replay:
        data = json.loads(replay.read_text())
        upn = data.get("user_upn")
        for turn in data["turns"]:
            msg = turn["message"]
            console.print()
            result = run_turn(msg, user_upn=upn)
            _render(result, msg, upn)
        return

    transcript = {"user_upn": user, "turns": []}
    console.print("[dim]Type a message. Ctrl-D or 'exit' to quit.[/]")
    try:
        while True:
            msg = typer.prompt("\nyou", default="", show_default=False)
            if not msg or msg.lower() in ("exit", "quit"):
                break
            result = run_turn(msg, user_upn=user)
            _render(result, msg, user)
            transcript["turns"].append({"message": msg, "reply": result.reply, "policy": result.policy.to_dict() if result.policy else None})
    except (EOFError, KeyboardInterrupt):
        console.print()

    if save:
        save.write_text(json.dumps(transcript, indent=2))
        console.print(f"[dim]Saved transcript → {save}[/]")


if __name__ == "__main__":
    app()
