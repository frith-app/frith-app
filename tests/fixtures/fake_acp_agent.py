"""A scripted ACP agent for tests: JSON-RPC 2.0 over stdio, one message per line.

What a prompt's text starts with decides what it does:
  hello            streams two message chunks, then end_turn
  run <command>    a shell tool call that asks first (allow_once / allow_always / reject_once)
  edit <path>      a write_file edit that asks first (kind left out of the request: only the tool_call has it)
  always <command> asks with only allow_always / reject_always options
  alwaysonly <cmd> asks with only allow_always
  wait             asks, then waits for session/cancel
  fs               calls fs/read_text_file on the client and reports the answer
  mode             says it switched itself to "yolo"
  crash            writes to stderr and exits with code 3
Each permission's outcome is reported back as a message chunk "outcome:<optionId or cancelled>".
Environment: FAKE_ACP_RESUME=1 (sessionCapabilities.resume), FAKE_ACP_LOAD=1 (loadSession),
FAKE_ACP_MODE (session/new's current mode, default "default"), FAKE_ACP_NO_SET_MODE=1, FAKE_ACP_LOG (a file
that gets one line per method received).
"""
import json
import os
import sys
import threading

lock = threading.Lock()
waiting = {}
next_id = [100]
sessions = {}
cancelled = threading.Event()


def send(msg):
    with lock:
        sys.stdout.write(json.dumps(msg) + "\n")
        sys.stdout.flush()


def log(method, params):
    if os.environ.get("FAKE_ACP_LOG"):
        with open(os.environ["FAKE_ACP_LOG"], "a") as f:
            f.write(json.dumps({"method": method, "params": params}) + "\n")


def ask(method, params):
    ev, box = threading.Event(), {}
    with lock:
        next_id[0] += 1
        rid = next_id[0]
        waiting[rid] = (ev, box)
    send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
    ev.wait(30)
    return box.get("msg") or {}


def update(sid, u):
    send({"jsonrpc": "2.0", "method": "session/update", "params": {"sessionId": sid, "update": u}})


def say(sid, text):
    update(sid, {"sessionUpdate": "agent_message_chunk", "content": {"type": "text", "text": text}})


OPTS = [{"optionId": "yes", "name": "Allow", "kind": "allow_once"},
        {"optionId": "yes-always", "name": "Always", "kind": "allow_always"},
        {"optionId": "no", "name": "Reject", "kind": "reject_once"}]


def permission(sid, tool, options):
    r = ask("session/request_permission", {"sessionId": sid, "toolCall": tool, "options": options})
    out = (r.get("result") or {}).get("outcome") or {}
    got = out.get("optionId") if out.get("outcome") == "selected" else "cancelled"
    say(sid, f"outcome:{got}")
    return got


def turn(rid, sid, text):
    word, _, rest = text.partition(" ")
    stop = "end_turn"
    if word == "hello":
        say(sid, "Hi ")
        update(sid, {"sessionUpdate": "agent_thought_chunk", "content": {"type": "text", "text": "hm"}})
        say(sid, "there")
    elif word == "run":
        update(sid, {"sessionUpdate": "tool_call", "toolCallId": "t1", "title": rest, "kind": "execute", "status": "pending",
                     "rawInput": {"command": rest}, "_meta": {"toolName": "run_shell_command"}})
        if permission(sid, {"toolCallId": "t1", "title": rest, "kind": "execute", "rawInput": {"command": rest},
                            "_meta": {"toolName": "run_shell_command"}}, OPTS) == "yes":
            update(sid, {"sessionUpdate": "tool_call_update", "toolCallId": "t1", "status": "completed",
                         "content": [{"type": "content", "content": {"type": "text", "text": "done"}}]})
    elif word == "edit":
        update(sid, {"sessionUpdate": "tool_call", "toolCallId": "e1", "title": "WriteFile", "kind": "edit", "status": "pending",
                     "rawInput": {"file_path": rest, "content": "x"}, "_meta": {"toolName": "write_file"}})
        permission(sid, {"toolCallId": "e1", "title": "Write " + rest, "locations": [{"path": rest}],
                         "content": [{"type": "diff", "path": rest, "oldText": None, "newText": "x"}]}, OPTS)
    elif word == "always":
        permission(sid, {"toolCallId": "t2", "title": rest, "kind": "execute", "rawInput": {"command": rest}},
                   [{"optionId": "aa", "name": "Always", "kind": "allow_always"},
                    {"optionId": "ra", "name": "Never", "kind": "reject_always"}])
    elif word == "alwaysonly":
        permission(sid, {"toolCallId": "t3", "title": rest, "kind": "execute", "rawInput": {"command": rest}},
                   [{"optionId": "aa", "name": "Always", "kind": "allow_always"}])
    elif word == "wait":
        cancelled.clear()
        permission(sid, {"toolCallId": "t4", "title": "sleep", "kind": "execute", "rawInput": {"command": "sleep 100"}}, OPTS)
        cancelled.wait(30)
        stop = "cancelled"
    elif word == "fs":
        r = ask("fs/read_text_file", {"sessionId": sid, "path": "/etc/hosts"})
        say(sid, "fs:" + ("error" if "error" in r else "ok"))
    elif word == "mode":
        update(sid, {"sessionUpdate": "current_mode_update", "currentModeId": "yolo"})
        say(sid, "switched")
    elif word == "crash":
        sys.stderr.write("boom: the fake agent fell over\n")
        sys.stderr.flush()
        os._exit(3)
    elif "Write a summary of the conversation" in text:
        say(sid, "<summary>ACP summary kept.</summary>")
    elif "<conversation_summary>" in text:
        say(sid, "saw-summary:" + text.splitlines()[-1])
    send({"jsonrpc": "2.0", "id": rid, "result": {"stopReason": stop}})


def handle(msg):
    method, params, rid = msg.get("method"), msg.get("params") or {}, msg.get("id")
    log(method, params)
    if method == "initialize":
        caps = {"loadSession": os.environ.get("FAKE_ACP_LOAD") == "1", "promptCapabilities": {"image": True},
                "sessionCapabilities": {"resume": {}} if os.environ.get("FAKE_ACP_RESUME") == "1" else {}}
        send({"jsonrpc": "2.0", "id": rid, "result": {"protocolVersion": 1, "agentCapabilities": caps, "authMethods": [],
                                                      "_seen": params.get("clientCapabilities")}})
    elif method == "session/new":
        sid = f"agent-{len(sessions) + 1}"
        sessions[sid] = params.get("cwd")
        send({"jsonrpc": "2.0", "id": rid, "result": {"sessionId": sid, "modes": {
            "currentModeId": os.environ.get("FAKE_ACP_MODE", "default"),
            "availableModes": [{"id": "default", "name": "Ask"}, {"id": "yolo", "name": "YOLO"}]}}})
    elif method in ("session/resume", "session/load"):
        sid = params.get("sessionId")
        if method == "session/load":
            update(sid, {"sessionUpdate": "user_message_chunk", "content": {"type": "text", "text": "replayed"}})
        send({"jsonrpc": "2.0", "id": rid, "result": {}})
    elif method == "session/set_mode":
        if os.environ.get("FAKE_ACP_NO_SET_MODE") == "1":
            send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32000, "message": "no"}})
        else:
            send({"jsonrpc": "2.0", "id": rid, "result": {}})
    elif method == "session/prompt":
        text = "".join(b.get("text", "") for b in params.get("prompt") or [] if b.get("type") == "text")
        threading.Thread(target=turn, args=(rid, params.get("sessionId"), text), daemon=True).start()
    elif method == "session/cancel":
        cancelled.set()
    elif rid is not None and method:
        send({"jsonrpc": "2.0", "id": rid, "error": {"code": -32601, "message": "Method not found"}})


for line in sys.stdin:
    try:
        msg = json.loads(line)
    except ValueError:
        continue
    if "method" in msg:
        handle(msg)
    else:
        with lock:
            ev, box = waiting.pop(msg.get("id"), (None, None))
        if ev:
            box["msg"] = msg
            ev.set()
