# TUI Runtime Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Make L-code startable with `uv run l-code`, with a Textual TUI connected to a background server thread and a minimal session-based AgentLoop.

**Architecture:** Add a server runtime that consumes `AgentCommand` DTOs and emits `RuntimeEvent` DTOs through `AgentServiceBridge`. Add a deterministic local `EchoModelClient` and simple AgentLoop so the TUI can start sessions and run turns before provider integration.

**Tech Stack:** Python 3.11+, pytest, Textual, standard-library threading/queue.

---

## Tasks

- [ ] Add `ServerRuntime` tests and implementation for `start_session`, `run_turn`, `shutdown`.
- [ ] Add deterministic `EchoModelClient` and minimal `AgentLoop`.
- [ ] Add CLI entrypoint and console script.
- [ ] Add Textual TUI app that starts server thread and sends user input.
- [ ] Verify with pytest, ruff, mypy, compileall, and CLI help smoke test.
