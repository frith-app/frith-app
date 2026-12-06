# Code mode: subagent orchestration

Status: built 2026-12-06. Decisions were made without a design Q&A, as the project's working rule asks.

## Goal

Let the main Code-mode agent hand isolated pieces of work to subagents that run in parallel and report
back, without wasting this Mac's GPU, RAM or the user's attention, and without lowering the quality of
the work or the safety of the approval gate.

## What the research says

- Anthropic's multi-agent research system (lead agent plus parallel subagents) beat a single agent by
  90% on its research eval, but used about 15x the tokens of a chat (4x for a single agent); token use
  explained 80% of the variance. It pays off for breadth-first, parallelisable work, not for everything.
  Each subagent needs an objective, an output format, tool guidance and clear boundaries, and agents
  are bad at judging effort, so scaling rules belong in the prompts.
  <https://www.anthropic.com/engineering/multi-agent-research-system>
- For code, the risk is parallel writers: conflicting implicit decisions and file collisions. The usual
  answers are disjoint write scopes and one git worktree per writer. Context isolation is the real
  benefit: noisy intermediate work stays out of the lead's context and only the report returns.
  <https://martinfowler.com/articles/orchestrator-tax.html>,
  <https://addyosmani.com/blog/code-agent-orchestra/>
- Subagents should not spawn subagents (unbounded nesting and cost).
- llama.cpp serves `-np` slots from one set of weights; with `--kv-unified` they share the context pool,
  each slot keeps its own prompt/KV state, and requests past the slot count simply queue.
  <https://github.com/ggml-org/llama.cpp/pull/16736>

## What this machine gives us (measured)

- llama-server runs `-np 2` on a hybrid MoE model, so two requests decode at once and a third waits. More
  than 2 concurrent subagents buy no speed; they only multiply queueing and KV pressure.
- Qwen Code 0.29.4 already has a subagent engine in the daemon process: the `agent` tool, parallel
  foreground launches, `isolation: "worktree"`, concurrency limits (`agents.maxParallelAgents`,
  `agents.maxParallelAgentsByModel`) and role files in `<QWEN_HOME>/agents/*.md`. Running them in the
  one daemon process costs no extra process, session or model copy. A second orchestrator would only
  duplicate it, so Frith builds on it.
- Verified against a real `qwen serve` driven by a scripted fake model (no GPU):
  - two foreground `agent` calls in one message run concurrently (9.4 s for two 9 s tasks);
  - the children's tool calls and messages stream with `_meta.parentToolCallId` and
    `_meta.agent {agentName, depth, kind}`;
  - **gap:** with the parent in "default" mode inside a trusted folder, a built-in subagent runs as
    `auto_edit` and **edits without asking**, and background agents never ask; so Frith's gate would be
    bypassed. A role file with `approvalMode: bubble` makes the child's requests reach the parent session
    as ordinary `permission_request` events, where Frith's policy decides;
  - default launches are background (results arrive later as notification turns); foreground launches
    return the report inline and stream live.

## Decisions

1. **Engine: Qwen Code's own subagents.** One model server, one daemon, shared weights and prompt
   cache. No extra sessions per subagent.
2. **Three Frith roles** (`code_subagents.py`, installed into `<QWEN_HOME>/agents/`):
   `scout` (read-only research, breadth-first), `builder` (a scoped change, in its own worktree when it
   runs beside other writers) and `checker` (runs tests, reviews, never edits). All are foreground,
   `approvalMode: bubble`, cannot launch agents, have a turn cap and a report contract (short, with
   `path:line` evidence). The descriptions in the Agent tool's menu carry the "when to delegate" rules, so
   the playbook costs no extra context.
3. **Budget.** Parallelism defaults to the model server's slot count (probed from `/props`, else 2, never
   above 3) and is written to the daemon's settings (`agents.maxParallelAgents` and per model); web UI
   config `code_subagents.max_parallel` overrides it. `agents.defaultBackground` is set to false so a
   delegation returns its report in the same turn.
4. **Frith's gate stays the only gate.** Launching a Frith role is auto-approved (it only starts a
   restricted child whose own requests bubble up), unless a project file shadows the role name
   (`.qwen/agents/<role>.md` in the project could declare any approval mode). Launching any other
   subagent type asks, with a title that says it skips per-edit approval. Writes inside a subagent's
   worktree (`.qwen/worktrees/<name>/`, only when it holds a real `.git` file) are judged against that
   worktree instead of falling under the guarded `.qwen` folder.
5. **Frames.** Child tool calls carry `parent` and `agent`; child messages become `sub_chunk` frames so they
   never mix into the lead's reply; a background-task completion line becomes a notice.
6. **UI.** A subagent is one card (role, task, state, elapsed, tool count, Stop) with its steps and its
   report folded inside. Approvals from a child say which subagent asked. Stop on a card cancels only that
   subagent (`POST /api/code/sessions/<id>/agents/<tool id>/cancel`).

## Not done

- Per-session off switch (set `code_subagents.enabled: false` to remove the roles and the budget).
- Background agents' own progress (they never stream; the card shows launched/completed).
- ACP agents (`qwen-acp` included) don't get the roles or budget yet: only the shared daemon does.
- Tool-call ids are used as given; two subagents whose model reuses an id (`call_0`) would share a step.
  llama-server makes unique ids, so this is only a risk with other model servers.

## Rolling it out

The web UI writes the roles and budget when it starts (`codemode.configure`), and the daemon reads them when
it starts, so restart `local.qwen4.webui` and then `local.qwen4.code`. Nothing was restarted in this change.

## Verified

- 26 new unit tests (`tests/test_code_subagents.py`); the other 258 code-mode tests still pass.
- End to end against a real `qwen serve` 0.29.4 with a scripted fake model: scouts run in parallel and are
  approved automatically; a builder's write inside its own worktree is approved in Manual mode; a
  general-purpose launch waits for the user; Stop ends one subagent and leaves the other; the page shows the
  cards, steps, report, timer, approval card and the warning (browser pane).
- Not run with the real model: a live Qwen run (the model server was off, and benchmarking beside other
  sessions skews timings), so how well Qwen follows the role descriptions is untested.
