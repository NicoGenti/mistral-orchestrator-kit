# Port A — Mistral Studio

This port runs the orchestrator kit as a **Mistral Studio system**: a workflow
whose steps are the kit's specialist agents, each bound to the Mistral model
matching its tier, with the plan board and session memory kept in the
connected repository.

> **Build note**: Studio systems should be designed and agreed with the user
> before anything is created in Studio. The files in this directory are the
> *port specification* — the design artifacts from which the Studio system is
> provisioned (agents, workflow, tools, connectors). They are deliberately
> declarative so the system can be rebuilt from them at any time.

## Architecture

```
request -> intake: intent + ambiguity + triage (router, no writes)
   |
   ├── read_only or quick -> grounded explorer -> answer
   │                         no scaffold, memory, board or code writes
   |
   └── implementation or missing intent
           ├── reuse exact draft/in-progress card
           │     └── explicit confirmation + exact previous claim for transfer
           └── new card
                 └── grounded explorer -> grounded planner -> draft

reused/new in-progress card
   -> developer SEARCH/REPLACE on kit/<slug>
   -> test-engineer complete-file transport on kit/<slug>
   -> actual PR diff + security review + CI on the same head
   -> merge gates, otherwise full feedback to the next round
```

## Runtime mapping

| OpenCode concept | This port |
| --- | --- |
| Agents (`agents/*.md`) | One Studio agent per contract: system instructions = contract body, model = tier mapping below. `agents/MODEL-MAP.md` holds the binding table. |
| Orchestrator (`mode: primary`) | The workflow's intake step — classification + conditional routing. It has no file-write tools at all, which enforces the router invariant structurally. |
| `subagent` dispatch | A workflow step hand-off; every hand-off carries the 9-section task spec as the step's structured input (`agents/TASK-SPEC.md`). |
| Tier presets (`tiers.ts`) | Per-agent model selection in Studio. Fallbacks (`ROUTER→REASONING`, `REVIEW→CODE`) apply when a tier's model is unavailable. |
| `plan_board` tool | Custom tool wrapping the pure plan-board logic (`tools/`); exposed only to the `plan-writer` agent. |
| Commands | Studio triggers / entry prompts: `workflows/ENTRYPOINTS.md`. |
| Config (`.opencode/workflow.config.json`) | `workflow.mode` (`auto`\|`full`\|`lite`) as a workflow variable or Studio secret. |
| Session memory (`.context/`) | Files in the connected repository, via the repo connector. Each workflow execution writes its own `.context/sessions/<execution-id>/` shard. |
| Telemetry sinks | Append-only writes in the same shards; never read during bootstrap steps. |

## Directory contents

- `agents/MODEL-MAP.md` — contract → Studio agent → Mistral model binding.
- `agents/TASK-SPEC.md` — the 9-section task spec as the standard inter-step
  payload schema.
- `workflows/WORKFLOW.md` — the workflow specification: steps, conditions,
  hand-offs, error paths.
- `workflows/ENTRYPOINTS.md` — the five command equivalents.
- `tools/PLAN-BOARD-TOOL.md` — the plan-board custom-tool spec.

## Coverage vs. the original kit

| Feature | Status |
| --- | --- |
| Router-only orchestrator | ✅ structural (intake step has no write tools) |
| Per-agent model tiers | ✅ native in Studio (model per agent/step) |
| Plan board | ✅ custom tool, deterministic logic reused |
| 9-section task specs | ✅ as structured step inputs |
| Session memory isolation | ✅ per-execution shards in the repo |
| Read-only intent | ✅ explorer-only path with no writes |
| Grounded explorer/planner | ✅ deterministic tree, evidence, file and line validation |
| Card reuse and claim transfer | ✅ exact slug, explicit confirmation, expected previous claim |
| Targeted developer edits | ✅ deterministic SEARCH/REPLACE with atomic validation |
| Parallel delegations | ✅ native workflow fan-out |
| Interactive user confirmation (ambiguous requests) | ⚠️ requires a Studio app front-end or a conversation step; in API-triggered runs, ambiguous requests are rejected with a restatement request instead |
