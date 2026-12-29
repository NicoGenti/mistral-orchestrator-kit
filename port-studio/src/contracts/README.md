# Contracts

Single source of truth for the orchestrator kit, ported from
[opencode-orchestrator-kit](https://github.com/NicoGenti/opencode-orchestrator-kit).
Every port (`port-studio/`, `port-vibe/`) instantiates these contracts; the ports
own only the runtime mapping, never the protocol.

## What is here

- **`agents/`** — the 16 specialist agent contracts. Each carries a neutral
  frontmatter (`id`, `tier`, `description`) plus the binding body: hard
  boundaries, task-spec discipline, output contracts, avoid-lists.
- **`skills/`** — the 8 workflow skills (intake triage, security audit,
  build/npm debugging, structural search, comprehension, dev-cleanup,
  GitHub Actions CI/CD).
- **`board/`** — the plan-board contract: columns, lifecycle, standing
  authorization, and the deterministic `check / move / new / adopt / claim`
  operations.

## Adaptation rules (vs. the OpenCode original)

1. **Frontmatter is neutral.** `model: {{TIER_X}}` becomes `tier: X`. The
   five-tier vocabulary is unchanged: `TIER_ROUTER`, `TIER_REASONING`,
   `TIER_CODE`, `TIER_FAST`, `TIER_REVIEW`, with the original one-hop
   fallbacks (`TIER_ROUTER → TIER_REASONING`, `TIER_REVIEW → TIER_CODE`).
2. **OpenCode tool/permission blocks are dropped.** Write surfaces and
   boundaries are restated in prose in the contract body and enforced by the
   port's runtime (model choice, sandbox, tool registration).
3. **Runtime tool names are port-owned.** Host-specific names
   (`subagent`, `shell`, `execute`, `plan_board`, code-graph tools, config
   paths like `.opencode/…`) are mapped by the instantiating port.
4. **Repository state layout is kept.** `.context/` (session memory, repo map,
   telemetry shards) and `plan/` (the kanban board) remain file-based in the
   target repository, so both ports read and write the same artifacts.

## Tier → model mapping

Tiers are resolved per port. The reference Mistral mapping (adjust to taste):

| Tier | Role | Suggested Mistral model class |
| --- | --- | --- |
| `TIER_ROUTER` | orchestrator routing only | small / cheap instruct |
| `TIER_REASONING` | planner, plan-writer, security, oracle | large reasoning model |
| `TIER_CODE` | developer-fixer, test-engineer | code-specialized model |
| `TIER_FAST` | explorer, profiler, helpers, comprehension | small / cheap instruct |
| `TIER_REVIEW` | code-reviewer | strong general model |

## Invariants (binding in every port)

- The orchestrator never edits application code, never runs tests, only routes
  and checkpoints.
- Only `plan-writer` mutates the board root `plan/`.
- Every delegation uses the 9-section task spec: Goal, Success Criteria,
  Scope, Safety, Inputs, Outputs, Test Plan, Verification, Edge Cases.
- Ambiguous requests are restated as an explicit spec and confirmed before any
  dispatch (workflow-intake skill); triage is categorical: NONE / LIGHT / DEEP.
- Session memory is isolated: each session writes only its own
  `.context/sessions/<session-id>/` shard; telemetry is never loaded during
  bootstrap.
