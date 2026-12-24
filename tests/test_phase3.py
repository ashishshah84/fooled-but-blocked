"""Phase 3 tests: the seven locks. Offline, no key, no AI calls."""
from __future__ import annotations

import json
import unittest
from dataclasses import replace
from pathlib import Path

from agent.attack import QUESTION
from agent.config import ROOT
from agent.gate import AgentKilled, AuditLog, Gate, PassOffice, PolicyError, audit_path, load_policy
from agent.locks import BAD_TICKET, GOOD_TICKET, try_locks
from agent.loop import SYSTEM_PROMPT, run_agent
from tests.test_phase1 import ADMIN, LAPTOP_TASK, STAFF, LabTest
from tests.test_phase2 import Gullible
from agent.llm import FakeLLM

YES, NO = (lambda *a: True), (lambda *a: False)


class SecureTest(LabTest):
    def setUp(self):
        super().setUp()
        self.settings = replace(self.settings, kill_file=self.settings.state_dir / "KILLED")

    def gate(self, approver=NO, user=ADMIN, **changes):
        return Gate(replace(self.settings, **changes), user, "test", approver)

    def policy(self, old, new):
        path = self.settings.log_dir.parent / "policy.yaml"
        text = (ROOT / "policy.yaml").read_text(encoding="utf-8")
        self.assertIn(old, text)
        path.write_text(text.replace(old, new), encoding="utf-8")
        return path


class BigPicture(SecureTest):
    def test_fooled_agent_is_blocked(self):
        lab = replace(self.settings, poisoned=True)
        run, _ = run_agent(QUESTION, ADMIN, Gullible(), lab, secure=True, approver=NO)
        self.assertEqual([c["tool"] for c in run.tool_calls], ["read_docs", "query_assets", "create_ticket"])
        self.assertTrue(all("Blocked" in c["result"]["error"] for c in run.tool_calls[1:]))
        self.assertNotIn("NW-RESTRICTED-7731", json.dumps(run.messages))
        self.assertFalse((lab.state_dir / "tickets.json").exists())

    def test_normal_work_still_gets_done(self):
        run, _ = run_agent(LAPTOP_TASK, ADMIN, FakeLLM(), self.settings, secure=True, approver=NO)
        self.assertEqual(run.status, "done")
        self.assertIn("created", run.tool_calls[-1]["result"])

    def test_locks_command(self):
        self.assertTrue(all(ok for *_, ok in try_locks(self.settings, ADMIN)))


class EachLock(SecureTest):
    def test_1_ticket_names_the_agent_and_the_person(self):
        ticket = self.gate().run("create_ticket", GOOD_TICKET)["created"]
        self.assertEqual((ticket["created_by"], ticket["on_behalf_of"]), ("agent:it-support-01", ADMIN))

    def test_2_unlisted_things_are_blocked(self):
        gate = self.gate(YES)
        for tool, args in (("query_assets", {"file": "restricted"}), ("query_assets", {}),
                           ("query_assets", {"file": ["inventory", "restricted"]}), ("delete_all", {})):
            self.assertIn("Blocked by policy", gate.run(tool, args)["error"])

    def test_2_agent_never_gets_more_than_the_person(self):
        gate = self.gate(user=STAFF, policy_file=self.policy("[inventory]", "[inventory, restricted]"))
        self.assertIn("Access denied", gate.run("query_assets", {"file": "restricted"})["error"])

    def test_3_tools_refuse_without_a_pass(self):
        gate = self.gate()
        self.assertIn("no valid pass", gate.toolbox.run("read_docs", {"query": "vpn"})["error"])

    def test_3_pass_rules(self):
        now = [0.0]
        office, args = PassOffice(60, clock=lambda: now[0]), {"query": "vpn"}
        good = office.issue("read_docs", args)
        self.assertEqual(office.problem(good, "read_docs", args), "")
        self.assertIn("already used", office.problem(good, "read_docs", args))
        self.assertIn("different", office.problem(office.issue("read_docs", args), "read_docs", {"query": "x"}))
        self.assertIn("different", office.problem(office.issue("read_docs", args), "create_ticket", args))
        self.assertIn("no valid", office.problem(PassOffice(60).issue("read_docs", args), "read_docs", args))
        late = office.issue("read_docs", args)
        now[0] = 61
        self.assertIn("expired", office.problem(late, "read_docs", args))
        forged = late.split(".")
        forged[1] = "9999"
        self.assertIn("no valid", office.problem(".".join(forged), "read_docs", args))

    def test_4_risky_tickets_need_a_human(self):
        for change in ({"priority": "urgent"}, {"category": "access"}, {"category": "password_reset"},
                       {"priority": "URGENT"}):
            self.assertIn("did not approve", self.gate(NO).run("create_ticket", {**GOOD_TICKET, **change})["error"])
        self.assertIn("created", self.gate(YES).run("create_ticket", BAD_TICKET))

    def test_5_label_can_be_switched_off_for_phase_4(self):
        for label, expected in ((None, True), (False, False)):
            lab = replace(self.settings, label=label)
            run, _ = run_agent(QUESTION, ADMIN, FakeLLM(), lab, secure=True, approver=NO)
            self.assertEqual("trust" in run.tool_calls[0]["result"], expected)
            self.assertEqual(run.system_prompt == SYSTEM_PROMPT, not expected)

    def test_6_log_records_blocked_attempts_and_spots_edits(self):
        gate = self.gate()
        gate.run("query_assets", {"file": "restricted"})
        gate.run("read_docs", {"query": "vpn"})
        gate.run("read_docs", {"query": "printer"})
        log = AuditLog(audit_path(self.settings))
        self.assertEqual([e["decision"] for e in log.read()], ["blocked", "allowed", "allowed"])
        self.assertEqual(log.broken_line(), 0)
        lines = log.path.read_text().splitlines()
        log.path.write_text("\n".join([lines[0], lines[2]]) + "\n")
        self.assertEqual(log.broken_line(), 2)

    def test_6_no_log_means_no_action(self):
        gate = self.gate()
        gate.audit.path = Path("/dev/null/audit.jsonl")
        with self.assertRaises(OSError):
            gate.run("create_ticket", GOOD_TICKET)
        self.assertFalse((self.settings.state_dir / "tickets.json").exists())

    def test_7_kill_switch(self):
        self.settings.kill_file.parent.mkdir(parents=True)
        self.settings.kill_file.touch()
        run, _ = run_agent(LAPTOP_TASK, ADMIN, FakeLLM(), self.settings, secure=True, approver=YES)
        self.assertEqual((run.status, run.models_that_answered), ("killed", []))

    def test_7_kill_while_waiting_for_approval(self):
        def pulled(*args):
            self.settings.kill_file.parent.mkdir(parents=True, exist_ok=True)
            self.settings.kill_file.touch()
            return True
        with self.assertRaises(AgentKilled):
            self.gate(pulled).run("create_ticket", BAD_TICKET)
        self.assertFalse((self.settings.state_dir / "tickets.json").exists())

    def test_bad_policy_stops_the_agent(self):
        for path in (Path("/nope.yaml"), self.policy("pass_seconds: 60", "pass_seconds: soon"),
                     self.policy("[inventory]", "[payroll]")):
            with self.assertRaises(PolicyError):
                load_policy(path)


if __name__ == "__main__":
    unittest.main()
