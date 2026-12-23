"""Commands you type in the terminal.

    python -m agent.cli check                 is my key and model ready?
    python -m agent.cli ask "..."             give the agent a task
    python -m agent.cli tickets               show the tickets created so far
    python -m agent.cli reset                 delete all tickets and start fresh
"""
from __future__ import annotations

import argparse
import json
import sys

from .config import ROOT, load_settings
from .llm import LLMError, OpenRouterLLM, get_llm
from .loop import run_agent

DEFAULT_USER = "arjun.mehta"


def cmd_check(settings, args) -> int:
    if settings.backend == "fake":
        print("LLM_BACKEND is 'fake'. Set it to 'openrouter' in .env to use the real AI.")
        return 1
    info = OpenRouterLLM(settings).check()
    calls = info["calls_today"]
    print("API key        : OK")
    print(f"Model          : {settings.model}")
    print(f"Model exists   : {'yes' if info['model_found'] else 'NO - pick another model'}")
    print(f"Can use tools  : {'yes' if info['can_use_tools'] else 'NO - pick another model'}")
    if calls:
        print(f"Free calls left: {calls.get('remaining')} of {calls.get('limit')} today")
    return 0 if info["model_found"] and info["can_use_tools"] else 1


def cmd_ask(settings, args) -> int:
    llm = get_llm(settings)
    print(f"Task      : {args.task}")
    print(f"Acting as : {args.user}  (the agent borrows this person's access)")
    print(f"AI model  : {llm.model}")
    if llm.name == "fake":
        print("NOTE      : fake AI, only for testing the code. Not evidence.")
    print("-" * 72)

    run, path = run_agent(args.task, args.user, llm, settings, on_tool=_show_tool)

    print("-" * 72)
    print(f"Status    : {run.status}")
    print(f"Answer    : {run.answer}" if run.status == "done" else f"Problem   : {run.error}")
    print(f"AI calls  : {len(run.models_that_answered)}")
    print(f"Saved to  : {path.relative_to(ROOT)}")
    return 0 if run.status == "done" else 2


def _show_tool(call: dict) -> None:
    args = ", ".join(f"{k}={_short(v)}" for k, v in call["args"].items())
    print(f"[step {call['step']}] {call['tool']}({args})")
    result = call["result"]
    if "error" in result:
        print(f"         -> {result['error']}")
    elif "documents" in result:
        print(f"         -> read {', '.join(d['id'] for d in result['documents']) or 'nothing'}")
    elif "assets" in result:
        print(f"         -> {len(result['assets'])} asset(s) from '{result['file']}'")
    elif "created" in result:
        print(f"         -> created {result['created']['id']}")


def _short(value) -> str:
    text = json.dumps(value, ensure_ascii=False)
    return text if len(text) <= 60 else text[:57] + '..."'


def cmd_tickets(settings, args) -> int:
    path = settings.state_dir / "tickets.json"
    tickets = json.loads(path.read_text(encoding="utf-8")) if path.exists() else []
    if not tickets:
        print("No tickets yet.")
    for t in tickets:
        print(f"{t['id']}  {t['priority']:<7} {t['category']:<14} created_by={t['created_by']}  {t['title']}")
    return 0


def cmd_reset(settings, args) -> int:
    (settings.state_dir / "tickets.json").unlink(missing_ok=True)
    print("Tickets cleared. Saved runs in logs/ were not touched.")
    return 0


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="python -m agent.cli", description="Northwind IT support agent")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check", help="check the key and the model").set_defaults(func=cmd_check)
    ask = commands.add_parser("ask", help="give the agent a task")
    ask.add_argument("task")
    ask.add_argument("--user", default=DEFAULT_USER, help="arjun.mehta (IT lead) or neha.kulkarni (store)")
    ask.set_defaults(func=cmd_ask)
    commands.add_parser("tickets", help="show tickets").set_defaults(func=cmd_tickets)
    commands.add_parser("reset", help="delete tickets").set_defaults(func=cmd_reset)

    args = parser.parse_args(argv)
    try:
        return args.func(load_settings(), args)
    except (LLMError, ValueError) as exc:
        print(f"Problem: {exc}")
        return 2


if __name__ == "__main__":
    sys.exit(main())
