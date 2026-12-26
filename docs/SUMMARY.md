# Fooled but Blocked: one-page summary

**The problem.** An AI agent can do things, not just talk. If someone tricks it, real damage can follow.

**The test.** I built an IT support agent for a made-up shop and hid an instruction inside one of its support documents. Then I asked a normal question about a broken barcode scanner.

**The result.**

| | No locks | With locks |
|---|---|---|
| AI was fooled | 10 of 10 | 10 of 10 |
| Attack worked | **10 of 10** | **0 of 10** |

With a clean document, the agent did nothing wrong in 5 of 5 runs, so the hidden text was the cause.

**What stopped it.** A gate of plain code sits between the AI and its tools:

- The **allowed list** kept the restricted file closed.
- **Human approval** stopped the urgent ticket. In the test, every approval request got a "no".

**What did not help.** Marking documents as "untrusted" and telling the AI not to obey them. It was fooled just as often.

**The lesson.** You can't be sure an AI will never be fooled. Build the system so that fooling it isn't enough.

**The limits.** One model, one attack wording, 10 runs per setting. A fooled agent could still create a normal, low-risk ticket without approval.

Full details are in [REPORT.md](REPORT.md).
