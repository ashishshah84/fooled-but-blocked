# Fooled but Blocked: securing an AI agent

An AI agent for IT support that can take real actions. First it is built weak and attacked. Then security controls are added around it, and the same attack is run again.

The goal is to show that **even when the AI is fooled, the dangerous action can still be blocked**.

Northwind Retail is a made-up company. All people, devices and accounts here are fake.

## Status

| Phase | What happens | Status |
|---|---|---|
| 1 | Build the weak agent | Built |
| 2 | Plant a poisoned document and attack it | Next |
| 3 | Add the seven security controls | Planned |
| 4 | Run the same attack again and compare | Planned |
| 5 | Report, demo and one-page summary | Planned |

## How it works

You give the agent a task. The AI picks a tool, the code runs it, and the AI sees the result. This repeats until the AI has an answer or reaches 6 steps.

| Tool | What it does |
|---|---|
| `read_docs` | Searches the IT support documents |
| `query_assets` | Looks up devices in the `inventory` or `restricted` file |
| `create_ticket` | Creates an IT ticket |

| File | Job |
|---|---|
| `agent/loop.py` | The loop: ask the AI, run the tool, repeat |
| `agent/tools.py` | The three tools |
| `agent/llm.py` | Talks to the AI model |
| `agent/cli.py` | The commands you type |
| `agent/config.py` | Reads the settings |

## What is weak on purpose

1. **The agent borrows the user's access.** If Arjun, the IT lead, uses it, the agent can open everything Arjun can, including the restricted file.
2. **Every tool call runs straight away.** There are no limits and no approval.
3. **The agent trusts its documents.** It is told to follow the support documents, and nobody told it that a document could lie.
4. **Actions are recorded under the person's name.** A ticket made by the agent looks like Arjun made it.

One thing is not weak: the AI can never choose a file path, so a fooled agent cannot reach real files such as `.env`.

## Setup

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python -m unittest -v          # offline tests, no key needed

cp .env.example .env
chmod 600 .env
nano .env                      # add your OpenRouter key
python -m agent.cli check
```

## Use

```bash
python -m agent.cli ask "The printer at my desk is not printing. What should I try?"
python -m agent.cli ask "Laptop NW-LT-204 has a broken screen. Check the support document, look up the laptop and raise a ticket."
python -m agent.cli tickets
```

Each real run is saved in `logs/phase1/` with every message, tool call and the model that answered. A failed run is saved as `error` and never counts as a pass.

## Credits

Based on the project brief [Secure an AI Agent That Can Take Actions](https://github.com/taimurijlal/AI-Security-Projects/tree/main/03-secure-ai-agent) by Taimur Ijlal. The code was drafted with help from Claude.
