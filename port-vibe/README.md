# Port B — Vibe (interactive Mistral coding agent sessions)

This port runs the orchestrator kit inside an **interactive agentic session on
a repository** (e.g. a Mistral coding agent with filesystem, shell and git
access). It is the closest match to the original OpenCode experience: one
session, one orchestrator discipline, repository-resident state.

## Runtime mapping

| OpenCode concept | This port |
| --- | --- |
| `orchestrator` agent (primary mode) | The session's operating protocol in `PROTOCOL.md` — the session itself behaves as the router: it classifies, delegates and checkpoints, and never edits application code directly when a delegation applies. |
| `subagent` dispatch | Sub-agent invocations the runtime exposes (or, if none, sequential phases executed by the session under the same 9-section task spec discipline). |
| Skills (`SKILL.md`) | Runtime skills, loaded only when their trigger fires (see `skills/`). |
| Tier → model | The session's model, plus model selection for any sub-agents the runtime allows. Reference: `contracts/README.md#tier--model-mapping`. |
| Commands (`/start-session`, `/quick`, `/recall`, `/close-session`) | Session-opening prompts in `commands/`. |
| `plan_board` tool | The pure plan-board logic run as a shell script or tool; contract in `contracts/board/PLAN-BOARD.md`. |
| Config `.opencode/workflow.config.json` | `.mistral-kit/workflow.config.json` in the target repo (same schema: `workflow.mode: auto\|full\|lite`). |
| `OPENCODE_SESSION_ID` | The runtime's session id; memory shard at `.context/sessions/<session-id>/`. |

## How to use

1. Copy (or reference) `PROTOCOL.md` as the repository's `AGENTS.md` operating
   rules, and `skills/` into the runtime's skill location.
2. Open the session with the `start-session` prompt from `commands/`.
3. Bootstrap: if `.mistral-kit/PROJECT-PROFILE.md` is missing or `plan/` lacks
   its four columns, run the `profiler` contract first
   (`contracts/agents/profiler.md`).
4. Route every request through the intake triage
   (`contracts/skills/workflow-intake/SKILL.md`): NONE / LIGHT / DEEP.

## What this port adds over the contracts

- `PROTOCOL.md` — the session-level operating protocol (bootstrap cycle,
  routing, checkpointing, write-surface discipline) rewritten for an agentic
  session instead of the OpenCode tool set.
- `commands/` — the five command prompts, adapted from the original
  `command/*.md` with OpenCode-specific tool names replaced by this runtime's.
- `skills/` — thin pointers: each skill here says *when* to load the
  corresponding `contracts/skills/` file and which runtime tools the contract's
  host-specific names map to.

## Coverage vs. the original kit

| Feature | Status |
| --- | --- |
| Router-only orchestrator discipline | ✅ via `PROTOCOL.md` |
| 9-section task spec delegations | ✅ via `PROTOCOL.md` + contracts |
| Plan board | ✅ file-based; deterministic ops via shell |
| Session memory isolation (`.context/sessions/`) | ✅ unchanged (file-based) |
| Per-agent model tiers | ⚠️ limited by the runtime's model selection for sub-agents |
| Per-agent permission blocks | ⚠️ enforced by protocol + review, not by a runtime permission engine |
