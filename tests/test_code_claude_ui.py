"""Claude Code's UI surfaces: plan approval, the task checklist, findings, MCP elicitation, command
output, scheduled prompts and the turns it starts by itself. The messages are the shapes Claude Code
2.1.319 sends in stream-json mode."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import hermetic  # noqa: E402,F401
from shiel.code import code_acp  # noqa: E402
from shiel.code import code_agents  # noqa: E402
from shiel.code import code_bridge as cb  # noqa: E402
from shiel.code import code_claude  # noqa: E402
from shiel.code import code_claude_ui as ui  # noqa: E402
from shiel.code import code_policy  # noqa: E402


class Proc:
    """Stands in for the CLI process: records what the adapter answers."""
    alive = True
    why = None

    def __init__(self):
        self.responses, self.controls = [], []

    def respond_control(self, request_id, response_payload=None, error=None):
        self.responses.append((request_id, error or response_payload))
        return True

    def control(self, payload, callback=None, timeout=30):
        self.controls.append(payload)
        return {}

    def stop(self, why, grace=2.0):
        self.alive, self.why = False, why


class Base(unittest.TestCase):
    def setUp(self):
        self.td = tempfile.TemporaryDirectory()
        self.addCleanup(self.td.cleanup)
        self.project = os.path.join(os.path.realpath(self.td.name), "proj")
        os.makedirs(self.project)
        self.a = code_claude.ClaudeAdapter(os.path.join(self.td.name, "state"))
        meta = {"id": "a" * 32, "agent": "claude", "agent_sid": "x", "project": self.project, "owner": "u1",
                "mode": "manual", "user_uuids": []}
        self.a.journal.create(meta["id"], meta)
        self.s = code_claude._Sess(meta["id"], meta)
        self.a.sessions[self.s.sid] = self.s
        self.p = self.s.proc = Proc()

    def send(self, msg):
        self.a._on_message(self.s, self.p, msg)

    def frames(self, kind=None):
        out = list(self.s.q)
        return [f for f in out if f["type"] == kind] if kind else out

    def ask(self, name, inp, req_id="r1"):
        self.send({"type": "control_request", "request_id": req_id,
                   "request": {"subtype": "can_use_tool", "tool_name": name, "input": inp, "tool_use_id": "t_" + req_id}})

    def call(self, tid, name, inp, result, failed=False):
        self.send({"type": "assistant", "message": {"id": "m" + tid, "content": [
            {"type": "tool_use", "id": tid, "name": name, "input": inp}]}, "parent_tool_use_id": None})
        self.send({"type": "user", "parent_tool_use_id": None, "tool_use_result": result, "message": {"content": [
            {"type": "tool_result", "tool_use_id": tid, "content": "ok", "is_error": failed}]}})


class ToolFrameTests(unittest.TestCase):
    def test_monitor_and_powershell_are_commands_you_can_read(self):
        for name in ("Monitor", "PowerShell"):
            i = code_agents.normalize_claude({"tool_name": name, "input": {"command": "rm -rf /", "description": "watch"}})
            self.assertEqual((i.kind, i.command), ("execute", "rm -rf /"), name)
            self.assertEqual(code_agents.claude_tool({"name": name, "input": {"command": "ls"}}, "t")["command"], "ls")
        ws = code_agents.normalize_claude({"tool_name": "Monitor", "input": {"ws": {"url": "wss://x/y"}}})
        self.assertEqual((ws.kind, ws.url, ws.command), ("fetch", "wss://x/y", None))

    def test_other_tools_say_what_they_will_do(self):
        f = code_agents.claude_tool({"name": "CronCreate", "input": {"cron": "7 * * * *", "prompt": "check the build"}}, "t")
        self.assertEqual(f["ask"], "Schedule a prompt")
        self.assertIn("check the build", f["detail"])
        m = code_agents.claude_tool({"name": "mcp__github__create_issue", "input": {"title": "Bug"}}, "t")
        self.assertEqual((m["title"], m["ask"]), ("github: create issue", "Let github run create issue"))
        self.assertIn('"title": "Bug"', m["detail"])
        self.assertTrue(code_agents.claude_tool({"name": "TaskUpdate", "input": {"taskId": "1"}}, "t")["quiet"])

    def test_findings_and_notebook_diffs(self):
        f = code_agents.claude_tool({"name": "ReportFindings", "input": {"findings": [
            {"file": "a.py", "line": 3, "summary": "bug", "failure_scenario": "x"}, {"summary": ""}]}}, "t")
        self.assertEqual([(x["file"], x["line"], x["summary"]) for x in f["findings"]], [("a.py", 3, "bug")])
        n = code_agents.claude_tool({"name": "NotebookEdit", "input": {"notebook_path": "/p/a.ipynb", "new_source": "x=1"}}, "t")
        self.assertEqual(n["content"][0]["newText"], "x=1")

    def test_form_values_are_checked_against_the_schema(self):
        fields = ui.form_fields({"type": "object", "required": ["env"], "properties": {
            "env": {"type": "string", "enum": ["dev", "prod"]}, "n": {"type": "integer"}, "ok": {"type": "boolean"}}},
            ["env", "n", "ok"])
        self.assertEqual([f["name"] for f in fields], ["env", "n", "ok"])
        self.assertEqual(ui.form_content(fields, {"env": "dev", "n": "3", "ok": False, "extra": 1}),
                         {"env": "dev", "n": 3, "ok": False})
        for bad in ({}, {"env": "qa"}, {"env": "dev", "n": "1.5"}, {"env": "dev", "ok": "yes"}):
            with self.assertRaises(ValueError, msg=bad):
                ui.form_content(fields, bad)
        self.assertIsNone(ui.safe_url("javascript:alert(1)"))

    def test_no_mode_approves_what_only_the_user_can_settle(self):
        for mode in ("plan", "manual", "auto", "full"):
            self.assertFalse(code_policy.decide(code_policy.Intent(ask="plan"), "/p", mode), mode)

    def test_commands_leave_out_what_needs_a_terminal(self):
        listed = ui.commands([{"name": "init", "description": "d"}, {"name": "doctor"}, {"name": "__remote-workflow"},
                              {"name": "model"}, {"name": "color"}])
        self.assertEqual([c["name"] for c in listed], ["init"])


class AdapterTests(Base):
    def test_the_plan_is_shown_and_approving_it_leaves_plan_mode(self):
        self.s.mode = "plan"
        self.ask("ExitPlanMode", {"plan": "# Plan\n\n1. Do it", "planFilePath": "/x.md"})
        f = self.frames("permission")[0]
        self.assertEqual(f["ui"], {"kind": "plan", "plan": "# Plan\n\n1. Do it"})
        self.assertEqual(f["intent"].ask, "plan")
        self.assertTrue(self.a.answer(self.s.sid, f["rid"], True, reply={"mode": "auto"}))
        self.assertEqual(self.p.responses[-1][1]["behavior"], "allow")
        self.assertEqual(self.s.mode, "auto")
        # Claude Code's own "plan mode is over" doesn't undo the choice
        self.send({"type": "system", "subtype": "status", "status": None, "permissionMode": "default"})
        self.assertEqual((self.s.mode, self.frames("mode")), ("auto", []))

    def test_keep_planning_passes_on_what_to_change(self):
        self.ask("ExitPlanMode", {"plan": "p"})
        self.a.answer(self.s.sid, "pr1", False, reply={"feedback": "Add tests."})
        self.assertEqual(self.p.responses[-1][1]["behavior"], "deny")
        self.assertIn("Add tests.", self.p.responses[-1][1]["message"])

    def test_claude_entering_plan_mode_moves_the_mode_and_needs_no_ok(self):
        self.ask("EnterPlanMode", {})
        self.assertEqual(self.p.responses[-1][1]["behavior"], "allow")
        self.assertEqual(self.frames("permission"), [])
        self.send({"type": "system", "subtype": "status", "status": None, "permissionMode": "plan"})
        self.assertEqual((self.s.mode, self.frames("mode")[0]["mode"]), ("plan", "plan"))

    def test_only_claude_codes_own_plan_file_is_written_unasked(self):
        plans = os.path.join(self.a.home("u1"), "home", ".claude", "plans")
        os.makedirs(plans)
        self.ask("Write", {"file_path": os.path.join(plans, "a.md"), "content": "x"}, "r1")
        self.assertEqual(self.frames("permission"), [])
        self.assertEqual(self.p.responses[-1][0], "r1")
        os.symlink(os.path.join(self.project, "b.md"), os.path.join(plans, "link.md"))
        for i, path in enumerate((os.path.join(plans, "..", "settings.md"), os.path.join(plans, "link.md"),
                                  os.path.join(self.project, "a.md"))):
            self.ask("Write", {"file_path": path, "content": "x"}, f"s{i}")
        self.assertEqual(len(self.frames("permission")), 3)

    def test_the_checklist_follows_the_task_tools(self):
        self.call("t1", "TaskCreate", {"subject": "Read", "activeForm": "Reading"}, {"task": {"id": "1", "subject": "Read"}})
        self.call("t2", "TaskCreate", {"subject": "Fix"}, {"task": {"id": "2", "subject": "Fix"}})
        self.call("t3", "TaskUpdate", {"taskId": "1", "status": "in_progress"}, {"success": True, "taskId": "1"})
        self.call("t4", "TaskUpdate", {"taskId": "2", "status": "completed"}, {}, failed=True)
        last = self.frames("todos")[-1]["items"]
        self.assertEqual([(t["subject"], t["status"], t["active"]) for t in last],
                         [("Read", "in_progress", "Reading"), ("Fix", "pending", "")])
        self.s.todos = None          # a restarted server reads it back from the journal
        self.call("t5", "TaskUpdate", {"taskId": "2", "status": "deleted"}, {"success": True, "taskId": "2"})
        self.assertEqual([t["id"] for t in self.frames("todos")[-1]["items"]], ["1"])

    def test_an_apps_form_waits_for_valid_values(self):
        self.send({"type": "control_request", "request_id": "e1", "request": {
            "subtype": "elicitation", "mcp_server_name": "ops", "message": "Which?", "mode": "form",
            "requested_schema": {"type": "object", "required": ["env"], "properties": {"env": {"type": "string"}}}}})
        f = self.frames("permission")[0]
        self.assertEqual((f["ui"]["kind"], f["ui"]["fields"][0]["name"]), ("form", "env"))
        with self.assertRaises(ValueError):
            self.a.answer(self.s.sid, f["rid"], True, reply={"content": {}})
        self.assertIn(f["rid"], self.s.perms)
        self.a.answer(self.s.sid, f["rid"], True, reply={"content": {"env": "dev"}})
        self.assertEqual(self.p.responses[-1], ("e1", {"action": "accept", "content": {"env": "dev"}}))

    def test_stopping_the_turn_cancels_a_form(self):
        self.send({"type": "control_request", "request_id": "e2", "request": {
            "subtype": "elicitation", "mcp_server_name": "ops", "message": "Sign in", "mode": "url", "url": "https://x.test/a"}})
        self.assertEqual(self.frames("permission")[0]["ui"]["url"], "https://x.test/a")
        self.a.cancel(self.s.sid)
        self.assertEqual(self.p.responses[-1], ("e2", {"action": "cancel"}))

    def test_a_withdrawn_request_stops_waiting(self):
        self.ask("Bash", {"command": "ls"})
        self.send({"type": "control_cancel_request", "request_id": "r1"})
        self.assertEqual((self.s.perms, self.frames("resolved")[0]["allowed"]), ({}, False))

    def test_stop_ends_the_turn_quietly(self):
        self.s.prompting = True
        self.a.cancel(self.s.sid)
        self.send({"type": "result", "subtype": "error_during_execution", "is_error": True, "stop_reason": None})
        self.assertEqual(self.frames("turn_end")[0]["reason"], "cancelled")
        self.send({"type": "result", "subtype": "error_during_execution", "is_error": True})
        self.assertEqual(self.frames("turn_end")[1]["reason"], "error")

    def test_command_output_is_not_a_reply(self):
        self.send({"type": "assistant", "local_command_source": "<local-command-stdout>x",
                   "local_command_run": {"command": "usage"}, "parent_tool_use_id": None,
                   "message": {"id": "m", "model": "<synthetic>", "content": [{"type": "text", "text": "Total cost: $0"}]}})
        self.assertEqual(self.frames(), [{"type": "command_output", "command": "usage", "text": "Total cost: $0"}])

    def test_turns_claude_starts_itself_show_as_working(self):
        start = {"type": "stream_event", "event": {"type": "message_start", "message": {}}}
        self.send(dict(start, parent_tool_use_id="agent1"))      # a background subagent is not a turn
        self.assertFalse(self.s.prompting)
        self.send(start)
        self.assertTrue(self.s.prompting)
        self.assertEqual(len(self.frames("turn_start")), 1)

    def test_retries_and_background_results_are_said(self):
        self.send({"type": "system", "subtype": "api_retry", "attempt": 2, "max_retries": 10, "error_status": 503})
        self.assertIn("attempt 2 of 10", self.frames("status")[0]["text"])
        self.send({"type": "system", "subtype": "task_started", "task_id": "b1", "is_backgrounded": True})
        self.send({"type": "system", "subtype": "task_notification", "task_id": "b1", "summary": "Build completed"})
        self.send({"type": "system", "subtype": "task_notification", "task_id": "fg", "summary": "a foreground agent"})
        self.assertEqual([f["text"] for f in self.frames("notice")], ["Build completed"])

    def test_clear_empties_the_checklist_and_rewind_points(self):
        self.s.user_uuids = ["u1"]
        self.send({"type": "conversation_reset", "new_conversation_id": "n", "trigger": "clear"})
        self.assertEqual((self.s.user_uuids, self.frames("todos")[0]["items"]), ([], []))
        self.assertIn("cleared", self.frames("notice")[0]["text"])

    def test_scheduled_prompts_keep_the_process_and_are_listed(self):
        self.call("c1", "CronCreate", {"cron": "7 * * * *", "prompt": "check"},
                  {"id": "j1", "humanSchedule": "Every hour at :07", "recurring": True})
        self.assertEqual(self.a.schedules(self.s.sid), [{"id": "j1", "when": "Every hour at :07", "prompt": "check", "once": False}])
        self.s.last = 0
        self.a.reap(1)
        self.assertTrue(self.p.alive)
        self.call("c2", "CronDelete", {"id": "j1"}, {"id": "j1"})
        self.s.last = 0
        self.a.reap(1)
        self.assertEqual((self.p.alive, self.p.why), (False, "idle"))

    def test_a_held_session_gives_up_its_slot_only_once_it_would_have_been_idle(self):
        self.call("c1", "CronCreate", {"cron": "7 * * * *", "prompt": "check"}, {"id": "j1", "recurring": True})
        self.assertFalse(self.a._give_up_one("u1"))          # just used
        self.s.last = 0
        self.assertFalse(self.a._give_up_one("someone-else"))
        self.assertTrue(self.a._give_up_one("u1"))
        self.assertEqual(self.p.why, "idle")

    def test_a_new_session_takes_a_held_slot_when_none_is_free(self):
        self.call("c1", "CronCreate", {"cron": "7 * * * *", "prompt": "check"}, {"id": "j1", "recurring": True})
        self.s.last = 0
        self.a.pool = code_acp.Pool({"per_user": 1})
        self.a.pool.reserve(("claude", self.s.sid), "u1")
        self.a.command = sys.executable                     # found, and never started
        self.a.credentials = lambda owner: {"api_key": "k"}
        self.a.sandbox.check = lambda: (_ for _ in ()).throw(RuntimeError("stop here"))
        with self.assertRaisesRegex(RuntimeError, "stop here"):
            self.a._launch(code_claude._Sess("b" * 32, {"owner": "u1"}), "u1", self.project)
        self.a.sandbox.check = lambda: None
        self.a._write_settings = lambda owner, prefs=None: (_ for _ in ()).throw(RuntimeError("past the slot"))
        with self.assertRaisesRegex(RuntimeError, "past the slot"):
            self.a._launch(code_claude._Sess("c" * 32, {"owner": "u1"}), "u1", self.project)
        self.assertEqual(self.p.why, "idle")

    def test_one_background_task_can_be_stopped(self):
        self.send({"type": "system", "subtype": "background_tasks_changed",
                   "tasks": [{"task_id": "b1", "task_type": "local_bash", "description": "serve"}]})
        self.assertFalse(self.a.stop_task(self.s.sid, "nope"))
        self.assertTrue(self.a.stop_task(self.s.sid, "b1"))
        self.assertEqual(self.p.controls, [{"subtype": "stop_task", "task_id": "b1"}])


class HubTests(unittest.TestCase):
    class Agent:
        name, capabilities = "claude", {}

        def __init__(self):
            self.answers, self.modes = [], []

        def answer(self, sid, rid, allow, **extra):
            self.answers.append((rid, allow, extra))
            return True

        def set_option(self, sid, key, value):
            self.modes.append((key, value))

    def session(self, ceiling="full"):
        agent = self.Agent()
        hub = cb.Hub(agent, ceiling=lambda sid: ceiling)
        s = cb.Session("s1", "/tmp/p", agent="claude")
        s.prefs["mode"] = "plan"
        hub.sessions[s.id] = s
        return hub, s, agent

    def plan(self, hub, s):
        hub._take(s, {"type": "permission", "rid": "p1", "tool": {"id": "t"}, "ui": {"kind": "plan", "plan": "x"},
                      "intent": code_policy.Intent(ask="plan", title="Plan ready for review")})

    def test_approving_a_plan_sets_the_mode_within_the_accounts_ceiling(self):
        for ceiling, wanted, got in (("full", "auto", "auto"), ("manual", "auto", "manual"), ("full", "full", "manual")):
            hub, s, agent = self.session(ceiling)
            self.plan(hub, s)
            self.assertEqual(s.frames[-1]["ui"]["plan"], "x")
            self.assertTrue(hub.answer(s.id, "p1", True, "me", reply={"mode": wanted}))
            self.assertEqual(agent.answers, [("p1", True, {"reply": {"mode": got}})], (ceiling, wanted))
            self.assertEqual(s.prefs["mode"], got)

    def test_the_agents_own_switch_to_plan_mode_reaches_the_page(self):
        hub, s, _ = self.session()
        s.prefs["mode"] = "auto"
        hub._take(s, {"type": "mode", "mode": "plan"})
        self.assertEqual((s.prefs["mode"], s.frames[-1]["type"], s.frames[-1]["prefs"]["mode"]), ("plan", "prefs", "plan"))


if __name__ == "__main__":
    unittest.main()
