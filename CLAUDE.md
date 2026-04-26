# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

This project uses `uv` for environment and dependency management. The dev tools (pytest, ruff, mypy) are declared in `pyproject.toml` under `[dependency-groups].dev` and resolved via `uv.lock`.

```bash
uv sync                       # install / refresh the .venv from uv.lock
uv run pytest -q              # run the full test suite
uv run pytest tests/test_runtime.py -q              # run one test file
uv run pytest tests/test_runtime.py::test_name -q   # run one test
uv run ruff check src tests   # lint
uv run mypy src               # type-check (strict mode, follow_imports = skip)
uv run l-code --workspace . --model local/echo                   # launch the Textual TUI
uv run l-code --no-tui --prompt "hello" --model local/echo       # one-shot, no TUI
```

`local/echo` is a built-in deterministic model used by tests and the default CLI; any other `provider/model-id` value is dispatched through litellm. An `--otlp-endpoint` flag enables an OTLP/HTTP traces exporter alongside the always-on local file exporter.

## Architecture

L-code is a single-process, two-thread local code agent. The TUI thread and the runtime thread communicate **only** through serializable DTOs across an `AgentServiceBridge` (two `Queue`s); no live objects, Textual widgets, OTel spans, or LLM streams cross the thread boundary.

```
TUI thread  ──AgentCommand──▶  AgentServiceBridge  ──RuntimeEvent──▶  TUI thread
                                       ▲
                                       │
                            ServerRuntime / AgentLoop / Tools / Tracing
```

Canonical design lives in `docs/design_ai.md` (detailed) and `docs/design.md` (overview). Both should be treated as the source of truth when extending the runtime — keep new code aligned with the section it touches.

### Module layout (`src/lcode/`)

- `service/` — `AgentServiceBridge`, `AgentCommand`/`CommandKind` DTOs, `ServerRuntime` (synchronous command dispatcher) and `ThreadedServerRuntime` (drives `ServerRuntime` from a daemon thread).
- `agent/` — `SessionState`, `SessionStore`, `AgentType` (`main`/`explore`/`general`/`compaction`), and `AgentLoop` (the per-turn orchestrator).
- `models/` — `ModelClient` Protocol plus `EchoModelClient`, `ScriptedModelClient`, `LiteLLMModelClient`. `create_model_client` picks echo for `local/echo` and litellm otherwise. The chunk-decoding logic is intentionally provider-agnostic — keep litellm types out of the rest of the codebase.
- `tools/` — `ToolRegistry`, `ToolDefinition` (carries `effect: readonly|side_effect` and `available_to` agent-type allowlist), `ToolScheduler`, and the built-in `read/glob/grep/edit/write/bash/skill/task` tools.
- `subagents/` — `SubAgentManager` queues child sessions started by the `task` tool and replays their completion events on `run_pending()` (current implementation is synchronous-stub; child sessions don't run a real model yet).
- `context/` — `SystemPromptBuilder`, `EnvironmentInfo`, `load_agents_memory` (reads `AGENTS.md` every turn) and `load_role_definition` (reads `prompts/agents/<agent_type>.txt` every turn). `compaction.py` provides `CompactionPolicy` and `build_compaction_summary`.
- `skills/` — `SkillStore` discovers `<workspace>/skills/*/SKILL.md`, exposing a metadata-only index and an on-demand full loader.
- `tracing/` — `TraceManager` wraps an OTel `TracerProvider` with a JSONL local-file exporter (default: `<workspace>/.lcode/traces/latest.jsonl`) and an optional OTLP/HTTP exporter.
- `tui/` — Textual `App`. The TUI is dumb: it sends `START_SESSION`/`RUN_TURN`/`SHUTDOWN` commands and renders whatever events arrive.
- `events.py`, `ids.py` — `RuntimeEvent` DTO and sortable ID generator (`new_id("sess"|"span"|"evt"|...)`).

### Per-turn flow (`AgentLoop.run_turn`)

1. Emit `turn_started`; check `CompactionPolicy.should_compact` against `last_turn_output_tokens` and the model's `context_window`. If triggered, create a compaction child session, build a summary, and replace `message_history` with it.
2. Re-read `AGENTS.md` from the session workspace (`memory_loaded` event with hash/size, never full content).
3. Inject the visible-skills index (names + 10-file preview only) — full `SKILL.md` is loaded only via the `skill` tool.
4. Build the system prompt: `base_prompt → role_definition → environment → tool_descriptions → AGENTS.md → skills_index`. Role definitions come from `prompts/agents/{main,explore,general,compaction}.txt`; missing files fall back to a generated stub.
5. Call `ModelClient.stream(...)`. On `MESSAGE_DELTA` flush any buffered tool calls (so model text and tool results stay ordered); on `TOOL_CALL_READY` queue the call; on `COMPLETED`/`FAILED` flush the queue.
6. `_flush_tool_calls` hands calls to `ToolScheduler`: a single `side_effect` runs alone, runs of `readonly` tools run as one batch, and tool results are recorded in `session.tool_history` with `tool_call_started`/`tool_call_output`/`tool_call_completed` events. The `task` tool short-circuits to `SubAgentManager.start_task`.

### Conventions worth preserving

- **DTO-only across threads.** When adding new TUI↔runtime data, define it as a frozen dataclass / dict; do not pass live objects.
- **Tool effect determines scheduling**, not tool name. Mark new tools `READONLY` only if they truly never mutate state — the scheduler relies on this for ordering guarantees.
- **`agent_type` gates tool visibility** via `ToolDefinition.available_to`. The compaction agent must never see tools (see `docs/design_ai.md` §7).
- **Tracing carries hashes, not content.** Don't add raw prompts, file bodies, or full `SKILL.md` text into span attributes — only hash/size/preview, matching what `ServerRuntime` already does.
- **Re-read each turn.** `AGENTS.md` and role-definition `.txt` files are intentionally re-read every turn so they can be edited live during development; don't cache them across turns.
- **`local/echo` is the test default.** Tests use `EchoModelClient`/`ScriptedModelClient` rather than mocking litellm — prefer scripted events over patching the network when adding new model-driven tests.
