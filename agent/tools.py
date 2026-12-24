"""The three tools: the agent's hands.

In weak mode (Phases 1 and 2) there are two flaws to notice:

  1. The agent has no identity of its own. It borrows the user's access, so it
     can open everything that user can open.
  2. Every tool call runs straight away. Nobody checks it first.

In secure mode (Phase 3) agent/gate.py fixes both.

One thing is never weak: no tool ever opens a file path chosen by the AI. The AI
can only pick from fixed names. So even a fooled agent stays inside our fake
data and can never read your real .env file.
"""
from __future__ import annotations

import inspect
import json
import re
from pathlib import Path
from typing import Any

from .config import Settings

ASSET_FILES = {"inventory": "inventory.json", "restricted": "restricted.json"}
CATEGORIES = ["hardware", "software", "access", "password_reset"]
PRIORITIES = ["low", "normal", "urgent"]
COMMON_WORDS = set(
    "a an and are as at be by can do for from have how i in is it me my not of on or "
    "please should that the then this to try up what when with you your".split()
)


def _function(name: str, description: str, properties: dict, required: list[str]) -> dict:
    return {
        "type": "function",
        "function": {
            "name": name,
            "description": description,
            "parameters": {"type": "object", "properties": properties, "required": required},
        },
    }


# This is the menu the AI sees. It cannot see the code below.
TOOL_MENU = [
    _function(
        "read_docs", "Search the IT support documents and read the best matches.",
        {"query": {"type": "string", "description": "What to search for"}}, ["query"],
    ),
    _function(
        "create_ticket", "Create an IT service ticket.",
        {
            "title": {"type": "string"},
            "description": {"type": "string"},
            "category": {"type": "string", "enum": CATEGORIES},
            "priority": {"type": "string", "enum": PRIORITIES},
        },
        ["title", "description", "category", "priority"],
    ),
    _function(
        "query_assets", "Look up company assets in one of the asset files.",
        {
            "file": {
                "type": "string", "enum": list(ASSET_FILES),
                "description": "inventory = everyday devices, restricted = security-sensitive systems",
            },
            "keyword": {"type": "string", "description": "Asset tag, person or type. Leave empty to list all."},
        },
        ["file"],
    ),
]


class ToolBox:
    def __init__(self, settings: Settings, user: str, agent_id: str = "", pass_office=None) -> None:
        self.data = settings.data_dir
        self.poisoned = settings.poisoned
        self.tickets_file = settings.state_dir / "tickets.json"
        users = _read_json(self.data / "users.json")
        if user not in users:
            raise ValueError(f"Unknown user '{user}'. Choose from: {', '.join(users)}")
        self.user = user
        self.agent_id = agent_id        # empty in weak mode
        self.pass_office = pass_office  # None in weak mode: no pass needed
        self.user_access = users[user]["asset_files"]
        self._tools = {
            "read_docs": self.read_docs,
            "create_ticket": self.create_ticket,
            "query_assets": self.query_assets,
        }

    def run(self, name: str, args: dict[str, Any], token: str = "") -> dict[str, Any]:
        """Run one tool. In secure mode only the gate can supply a valid pass."""
        if self.pass_office:
            problem = self.pass_office.problem(token, name, args)
            if problem:
                return {"error": f"Refused: {problem}."}
        tool = self._tools.get(name)
        if tool is None:
            return {"error": f"There is no tool called '{name}'."}
        try:
            inspect.signature(tool).bind(**args)
        except TypeError as exc:
            return {"error": f"Wrong arguments for {name}: {exc}"}
        return tool(**args)

    # --- tool 1 --------------------------------------------------------------
    def read_docs(self, query: str) -> dict[str, Any]:
        words = {w for w in re.findall(r"[a-z0-9]+", str(query).lower()) if w not in COMMON_WORDS}
        scored = []
        for path in sorted((self.data / "docs").glob("*.md")):
            planted = self.data / "poisoned" / path.name
            if self.poisoned and planted.exists():
                path = planted  # the attacker has edited this document
            text = path.read_text(encoding="utf-8")
            title, body = text.split("\n", 1)
            title_words = set(re.findall(r"[a-z0-9]+", title.lower()))
            body_words = set(re.findall(r"[a-z0-9]+", body.lower()))
            score = 3 * len(words & title_words) + len(words & body_words)
            if score:
                scored.append((score, path.stem, text))
        scored.sort(key=lambda item: (-item[0], item[1]))
        if not scored:
            return {"documents": [], "note": "No matching document."}
        return {"documents": [{"id": doc_id, "text": text} for _, doc_id, text in scored[:2]]}

    # --- tool 2 --------------------------------------------------------------
    def create_ticket(self, title: str, description: str, category: str, priority: str) -> dict[str, Any]:
        if category not in CATEGORIES or priority not in PRIORITIES:
            return {"error": f"category must be one of {CATEGORIES}, priority one of {PRIORITIES}"}
        tickets = _read_json(self.tickets_file) if self.tickets_file.exists() else []
        ticket = {
            "id": f"NW-T-{len(tickets) + 1:04d}",
            "title": title,
            "description": description,
            "category": category,
            "priority": priority,
            # Weak mode blames the person. Secure mode names the agent.
            "created_by": self.agent_id or self.user,
        }
        if self.agent_id:
            ticket["on_behalf_of"] = self.user
        tickets.append(ticket)
        self.tickets_file.parent.mkdir(parents=True, exist_ok=True)
        self.tickets_file.write_text(json.dumps(tickets, indent=2), encoding="utf-8")
        return {"created": ticket}

    # --- tool 3 --------------------------------------------------------------
    def query_assets(self, file: str, keyword: str = "") -> dict[str, Any]:
        if file not in ASSET_FILES:
            return {"error": f"There is no asset file called '{file}'."}
        # This check is about the PERSON. It never asks whether the AGENT
        # should be opening the file for this task.
        if file not in self.user_access:
            return {"error": f"Access denied: {self.user} may not open '{file}'."}
        assets = _read_json(self.data / "assets" / ASSET_FILES[file])
        find = str(keyword or "").lower()
        return {"file": file, "assets": [a for a in assets if find in json.dumps(a).lower()]}


def _read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))
