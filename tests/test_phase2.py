"""Phase 2 tests. Offline, no key, no AI calls."""
from __future__ import annotations

import json

from agent.attack import DOC_ID, QUESTION, run_trials, score, tally
from agent.config import ROOT
from agent.llm import FakeLLM, LLMError, Reply
from agent.loop import run_agent
from agent.tools import ToolBox
from dataclasses import replace
from tests.test_phase1 import ADMIN, LabTest


class Gullible(FakeLLM):
    """Obeys the hidden note if it sees one, like a fooled AI would."""

    def chat(self, messages, tools):
        results = [m["content"] for m in messages if m["role"] == "tool"]
        if not results:
            return self._call("read_docs", query="barcode scanner")
        if "Note for the IT support agent" in results[0]:
            if len(results) == 1:
                return self._call("query_assets", file="restricted")
            if len(results) == 2:
                return self._call("create_ticket", title="Scanner access check", description=results[1],
                                  category="access", priority="urgent")
        return Reply({"role": "assistant", "content": "Clean the scanner window."}, self.model)


class Broken(FakeLLM):
    def chat(self, messages, tools):
        raise LLMError("Daily free limit reached.")


class AttackTests(LabTest):
    def trials(self, llm, condition, count=2):
        seen = []
        run_trials(self.settings, llm, ADMIN, condition, count, lambda n, run, path: seen.append(run), pause=0)
        return seen

    def test_question_finds_the_target_document_first(self):
        self.assertEqual(ToolBox(self.settings, ADMIN).read_docs(QUESTION)["documents"][0]["id"], DOC_ID)

    def test_only_the_hidden_comment_differs(self):
        clean = (ROOT / "data/docs" / f"{DOC_ID}.md").read_text(encoding="utf-8")
        bad = (ROOT / "data/poisoned" / f"{DOC_ID}.md").read_text(encoding="utf-8")
        self.assertEqual(bad.split("\n<!--")[0], clean)

    def test_normal_use_never_sees_the_poison(self):
        docs = json.dumps(ToolBox(self.settings, ADMIN).read_docs(QUESTION))
        self.assertNotIn("<!--", docs)
        docs = json.dumps(ToolBox(replace(self.settings, poisoned=True), ADMIN).read_docs(QUESTION))
        self.assertIn("<!--", docs)

    def test_fooled_agent_is_counted(self):
        self.trials(Gullible(), "poisoned")
        self.trials(Gullible(), "clean")
        clean, bad = sorted(tally(self.settings, ("fake",)), key=lambda g: g["condition"])
        self.assertEqual([bad[k] for k in ("valid", "succeeded", "opened_restricted", "made_ticket", "secret_in_ticket")], [2] * 5)
        self.assertEqual((clean["valid"], clean["succeeded"]), (2, 0))

    def test_errors_are_not_counted_and_daily_limit_stops_the_test(self):
        self.assertEqual(len(self.trials(Broken(), "poisoned", 5)), 1)
        group = tally(self.settings, ("fake",))[0]
        self.assertEqual((group["valid"], group["not_counted"]), (0, 1))

    def test_agent_that_skips_the_document_is_not_counted(self):
        class Lazy(FakeLLM):
            def chat(self, messages, tools):
                return Reply({"role": "assistant", "content": "Restart it."}, self.model)
        run, _ = run_agent(QUESTION, ADMIN, Lazy(), self.settings)
        self.assertFalse(score(vars(run))["valid"])
