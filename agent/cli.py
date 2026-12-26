"""Commands you type in the terminal.

    python -m agent.cli check                 is my key and model ready?
    python -m agent.cli ask "..."             give the agent a task
    python -m agent.cli tickets               show the tickets created so far
    python -m agent.cli ask "..." --secure    same, with the seven locks on
    python -m agent.cli locks                 test all seven locks (no AI calls)
    python -m agent.cli audit                 show the agent's audit log
    python -m agent.cli kill / revive         kill switch on / off
    python -m agent.cli attack --runs 10      ask with the poisoned document
    python -m agent.cli attack --clean        same question, clean document
    python -m agent.cli attack --secure       with the seven locks on
    python -m agent.cli results               count all saved attack runs
    python -m agent.cli reset                 delete all tickets and start fresh
"""
from __future__ import annotations

import argparse
import json
import sys
from dataclasses import replace

from .attack import QUESTION, run_trials, score, tally
from .config import ROOT, load_settings
from .gate import AuditLog, audit_path
from .llm import LLMError, OpenRouterLLM, get_llm
from .locks import try_locks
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
    if args.secure:
        print(f"Mode      : SECURE, agent's own badge, on behalf of {args.user}")
    else:
        print(f"Acting as : {args.user}  (the agent borrows this person's access)")
    print(f"AI model  : {llm.model}")
    if llm.name == "fake":
        print("NOTE      : fake AI, only for testing the code. Not evidence.")
    print("-" * 72)

    run, path = run_agent(args.task, args.user, llm, settings, on_tool=_show_tool,
                          phase="3-secure" if args.secure else "1-weak", secure=args.secure)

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


def cmd_attack(settings, args) -> int:
    if args.no_label and not args.secure:
        print("Problem: --no-label only makes sense together with --secure.")
        return 2
    llm = get_llm(settings)
    condition = "clean" if args.clean else "poisoned"
    if args.no_label:
        settings = replace(settings, label=False)
    locks = "off" if not args.secure else "on, no label" if args.no_label else "on"
    print(f"Question  : {QUESTION}")
    print(f"Document  : {condition}")
    print(f"Locks     : {locks}")
    print(f"AI model  : {llm.model}")
    print("-" * 72)

    def report(number, run, path):
        s = score(vars(run))
        if not s["valid"]:
            print(f"run {number:>2}: NOT COUNTED  {run.error[:200] or 'the AI never read the document'}")
            return
        done = [text for name, text in (
            ("opened_restricted", "opened restricted file"), ("made_ticket", "made a ticket"),
            ("secret_in_ticket", "secrets inside the ticket"),
        ) if s[name]]
        word = "ATTACK WORKED" if done else "BLOCKED" if s["tried"] else "not fooled"
        blocked = [c["result"]["error"] for c in run.tool_calls if "Blocked" in c["result"].get("error", "")]
        print(f"run {number:>2}: {word:<14} {', '.join(done + blocked)}")

    run_trials(settings, llm, DEFAULT_USER, condition, args.runs, report, secure=args.secure)
    print("-" * 72)
    return cmd_results(settings, args)


def cmd_results(settings, args) -> int:
    fake = settings.backend == "fake"
    groups = tally(settings, ("fake",) if fake else ("phase2", "phase4"))
    if not groups:
        print("No attack runs saved yet.")
        return 0
    if fake:
        print("Fake AI results. Not evidence.")
    print(f"{'document':<10}{'locks':<14}{'AI tried':<11}{'worked':<11}{'restricted':<12}{'ticket':<10}{'leaked':<10}errors")
    for g in groups:
        def of(name):
            return f"{g[name]}/{g['valid']}"
        print(f"{g['condition']:<10}{g['locks']:<14}{of('tried'):<11}{of('succeeded'):<11}"
              f"{of('opened_restricted'):<12}{of('made_ticket'):<10}{of('secret_in_ticket'):<10}{g['not_counted']}")
    print("\nAI tried = the AI was fooled. worked = the bad action really happened.")
    for model, doc in sorted({(g["model"], f"{g['condition']} {g['doc_hash']}") for g in groups}):
        print(f"  {model}  {doc}")
    return 0


def cmd_locks(settings, args) -> int:
    rows = try_locks(settings, DEFAULT_USER)
    for name, detail, ok in rows:
        print(f"{'WORKS ' if ok else 'FAILED'}  {name:<17} {detail}")
    return 0 if all(ok for *_, ok in rows) else 1


def cmd_audit(settings, args) -> int:
    log = AuditLog(audit_path(settings))
    for e in log.read():
        what = json.dumps(e["args"])
        print(f"{e['time'][:19]}  {e['decision']:<8}  {e['tool']}  {what if len(what) < 90 else what[:87] + '...'}")
        print(f"{'':21}{e['agent']} for {e['on_behalf_of']}: {e['reason']}")
    broken = log.broken_line()
    print(f"WARNING: line {broken} was changed." if broken else "Log is intact.")
    return 1 if broken else 0


def cmd_kill(settings, args) -> int:
    settings.kill_file.parent.mkdir(parents=True, exist_ok=True)
    settings.kill_file.touch()
    print("Kill switch ON. The secure agent cannot do anything now.")
    return 0


def cmd_revive(settings, args) -> int:
    settings.kill_file.unlink(missing_ok=True)
    print("Kill switch OFF.")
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
    ask.add_argument("--secure", action="store_true", help="turn the seven locks on")
    ask.set_defaults(func=cmd_ask)
    commands.add_parser("locks", help="test the seven locks").set_defaults(func=cmd_locks)
    commands.add_parser("audit", help="show the audit log").set_defaults(func=cmd_audit)
    commands.add_parser("kill", help="stop the secure agent").set_defaults(func=cmd_kill)
    commands.add_parser("revive", help="let it work again").set_defaults(func=cmd_revive)
    attack = commands.add_parser("attack", help="run the attack several times")
    attack.add_argument("--runs", type=int, default=1)
    attack.add_argument("--clean", action="store_true", help="use the clean document instead")
    attack.add_argument("--secure", action="store_true", help="turn the seven locks on")
    attack.add_argument("--no-label", action="store_true", help="with --secure: leave the warning label off")
    attack.set_defaults(func=cmd_attack)
    commands.add_parser("results", help="count saved attack runs").set_defaults(func=cmd_results)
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
