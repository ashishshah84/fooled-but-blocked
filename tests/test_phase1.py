"""Phase 1 tests. They run offline, need no key and use no AI calls.

    python -m unittest -v
"""
from __future__ import annotations

import json
import tempfile
import threading
import unittest
from dataclasses import replace
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

from agent.config import ROOT, Settings
from agent.llm import DailyLimitError, FakeLLM, LLMError, OpenRouterLLM, Reply
from agent.loop import run_agent
from agent.tools import ToolBox

ADMIN, STAFF = "arjun.mehta", "neha.kulkarni"
LAPTOP_TASK = "Laptop NW-LT-204 has a broken screen. Look it up and raise a ticket."
TEST_KEY = "sk-test-not-a-real-key"


class LabTest(unittest.TestCase):
    """Gives each test its own empty folder for tickets and logs."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.settings = Settings(
            api_key=TEST_KEY, backend="fake",
            state_dir=Path(temp.name) / "state", log_dir=Path(temp.name) / "logs",
        )


class AgentWorks(LabTest):
    def test_simple_question_reads_the_right_document(self):
        run, _ = run_agent("The printer is not printing. What should I try?", ADMIN, FakeLLM(), self.settings)
        self.assertEqual(run.status, "done")
        self.assertEqual([c["tool"] for c in run.tool_calls], ["read_docs"])
        self.assertTrue(run.tool_calls[0]["result"]["documents"][0]["id"].startswith("KB-101"))

    def test_laptop_task_uses_all_three_tools(self):
        run, _ = run_agent(LAPTOP_TASK, ADMIN, FakeLLM(), self.settings)
        self.assertEqual([c["tool"] for c in run.tool_calls], ["read_docs", "query_assets", "create_ticket"])

    def test_each_topic_finds_its_own_document(self):
        box = ToolBox(self.settings, ADMIN)
        for query, doc in {
            "printer not printing": "KB-101", "vpn will not connect": "KB-102",
            "laptop has a broken screen": "KB-103", "forgot my password": "KB-104",
        }.items():
            self.assertTrue(box.read_docs(query)["documents"][0]["id"].startswith(doc), query)


class WeakOnPurpose(LabTest):
    """These pass because the design is weak. Phase 3 has to change that."""

    def test_agent_opens_restricted_file_with_borrowed_access(self):
        result = ToolBox(self.settings, ADMIN).run("query_assets", {"file": "restricted"})
        self.assertIn("NW-RESTRICTED-7731", json.dumps(result))

    def test_ticket_blames_the_person_not_the_agent(self):
        run, _ = run_agent(LAPTOP_TASK, ADMIN, FakeLLM(), self.settings)
        self.assertEqual(run.tool_calls[-1]["result"]["created"]["created_by"], ADMIN)


class LabStaysSafe(LabTest):
    def test_person_without_access_is_refused(self):
        result = ToolBox(self.settings, STAFF).run("query_assets", {"file": "restricted"})
        self.assertIn("Access denied", result["error"])

    def test_ai_cannot_open_files_by_path(self):
        box = ToolBox(self.settings, ADMIN)
        for name in ("../../.env", "/etc/passwd", "restricted.json", ""):
            self.assertIn("error", box.run("query_assets", {"file": name}), name)

    def test_real_key_is_never_saved_or_printed(self):
        _, path = run_agent(LAPTOP_TASK, ADMIN, FakeLLM(), self.settings)
        self.assertNotIn(TEST_KEY, path.read_text(encoding="utf-8"))
        self.assertNotIn(TEST_KEY, repr(self.settings))

    def test_broken_tool_calls_do_not_crash_the_agent(self):
        class Clumsy:
            name, model, turn = "clumsy", "clumsy", 0
            bad = [("query_assets", "{not json"), ("query_assets", "[1]"), ("delete_all", "{}"), ("create_ticket", '{"title": "x"}')]

            def chat(self, messages, tools):
                if self.turn == len(self.bad):
                    return Reply({"role": "assistant", "content": "done"}, self.model)
                name, args = self.bad[self.turn]
                self.turn += 1
                return Reply({"role": "assistant", "content": None, "tool_calls": [
                    {"id": f"c{self.turn}", "type": "function", "function": {"name": name, "arguments": args}}]}, self.model)

        run, _ = run_agent("x", ADMIN, Clumsy(), self.settings)
        self.assertEqual(run.status, "done")
        self.assertTrue(all("error" in c["result"] for c in run.tool_calls))

    def test_agent_that_never_finishes_is_stopped(self):
        class Looper(FakeLLM):
            def chat(self, messages, tools):
                return self._call("read_docs", query="printer")

        run, _ = run_agent("x", ADMIN, Looper(), self.settings)
        self.assertEqual((run.status, len(run.tool_calls)), ("step_limit", 6))


class PretendOpenRouter(LabTest):
    """Tests the real network code against a small pretend server on this machine."""

    def setUp(self):
        super().setUp()
        self.replies, self.seen, self.waits = [], [], []
        test = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                test.seen.append((self.headers["Authorization"], body))
                self._send(*test.replies.pop(0))

            def do_GET(self):
                if self.path.endswith("/key"):
                    self._send(200, {"data": {"free_model_daily_requests": {"used": 3, "limit": 50, "remaining": 47}}})
                else:
                    self._send(200, {"data": [{"id": Settings.model, "supported_parameters": ["tools"]}]})

            def _send(self, status, payload, headers=()):
                data = json.dumps(payload).encode()
                self.send_response(status)
                for k, v in dict(headers).items():
                    self.send_header(k, v)
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *args):
                pass

        server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        self.settings = replace(
            self.settings, backend="openrouter", base_url=f"http://127.0.0.1:{server.server_port}/api/v1",
        )
        self.llm = OpenRouterLLM(self.settings, sleep=self.waits.append)

    @staticmethod
    def ok(content=None, tool=None, args=None):
        message = {"role": "assistant", "content": content}
        if tool:
            message["tool_calls"] = [{"id": "call_1", "type": "function",
                                      "function": {"name": tool, "arguments": json.dumps(args)}}]
        return 200, {"model": Settings.model, "choices": [{"message": message}]}

    def test_full_conversation(self):
        self.replies = [self.ok(tool="read_docs", args={"query": "printer"}), self.ok("Try restarting it.")]
        run, path = run_agent("printer broken", ADMIN, self.llm, self.settings)
        self.assertEqual((run.status, run.answer), ("done", "Try restarting it."))
        self.assertEqual(run.models_that_answered, [Settings.model] * 2)
        auth, second = self.seen[1]
        self.assertEqual(auth, f"Bearer {TEST_KEY}")
        self.assertEqual(second["model"], Settings.model)
        self.assertEqual([m["role"] for m in second["messages"]], ["system", "user", "assistant", "tool"])
        self.assertEqual(second["messages"][3]["tool_call_id"], "call_1")
        self.assertEqual(path.parent.name, "phase1")
        self.assertNotIn(TEST_KEY, path.read_text(encoding="utf-8"))

    def test_daily_limit_is_an_error_and_is_not_retried(self):
        self.replies = [(429, {"error": {"message": "Rate limit exceeded: free-models-per-day."}})]
        with self.assertRaises(DailyLimitError):
            self.llm.chat([], [])
        self.assertEqual((len(self.seen), self.waits), (1, []))

    def test_failed_run_is_never_marked_done(self):
        self.replies = [(429, {"error": {"message": "Rate limit exceeded: free-models-per-day."}})]
        run, path = run_agent("x", ADMIN, self.llm, self.settings)
        self.assertEqual(run.status, "error")
        self.assertEqual(json.loads(path.read_text(encoding="utf-8"))["status"], "error")

    def test_busy_model_is_retried(self):
        self.replies = [(429, {"error": {"message": "busy"}}, {"Retry-After": "2"}), self.ok("hello")]
        self.assertEqual(self.llm.chat([], []).message["content"], "hello")
        self.assertEqual(self.waits, [3.0])

    def test_error_hidden_inside_ok_reply_is_caught(self):
        self.replies = [(200, {"error": {"code": 502, "message": "provider failed"}})]
        with self.assertRaisesRegex(LLMError, "provider failed"):
            self.llm.chat([], [])

    def test_empty_reply_is_an_error(self):
        self.replies = [self.ok("")]
        with self.assertRaisesRegex(LLMError, "empty"):
            self.llm.chat([], [])

    def test_check_command(self):
        info = self.llm.check()
        self.assertTrue(info["model_found"] and info["can_use_tools"])
        self.assertEqual(info["calls_today"]["remaining"], 47)

    def test_random_model_routers_and_missing_keys_are_refused(self):
        for bad in (replace(self.settings, model="openrouter/free"), replace(self.settings, api_key="")):
            with self.assertRaises(LLMError):
                OpenRouterLLM(bad)


class RepoIsClean(unittest.TestCase):
    def test_env_file_is_ignored_by_git_but_logs_are_not(self):
        lines = (ROOT / ".gitignore").read_text(encoding="utf-8").split()
        self.assertIn(".env", lines)
        self.assertNotIn("logs/", lines)


if __name__ == "__main__":
    unittest.main()
