# Operating Protocol (Port B)

This file is the session operating protocol. It instantiates the
runtime-agnostic contracts in `contracts/` for an interactive agentic session.
Every rule below is binding; the contracts are the authority when in doubt.

## 1. Roles in one session

Unlike OpenCode's separate agents, this port runs the kit as **disciplines the
session switches between**. The session names the role it is operating in
before acting:

- **ROUTER** (default at intake) — classify, restate if ambiguous, delegate,
  checkpoint. While in ROUTER, never edit application code, never run tests.
- **EXPLORER / PLANNER / PLAN-WRITER / DEVELOPER / TEST-ENGINEER / REVIEWER /
  SECURITY** — entered only via an explicit delegation (the 9-section task
  spec), one at a time, and the session returns to ROUTER when the step
  completes.

If the runtime supports sub-agents, a delegation SHOULD dispatch a sub-agent
instantiating the corresponding contract (`contracts/agents/<role>.md`),
with the model matching the contract's tier.

## 2. Bootstrap (session start)

Run before anything else on a new session:

1. **Bootstrap check**: `.mistral-kit/PROJECT-PROFILE.md` exists AND `plan/`
   has `draft/`, `in-progress/`, `qa/`, `complete/` plus `plan/README.md`.
   If not, run the `profiler` contract first.
2. **Session memory load**: read the legacy `.context/progress.md`,
   `.context/decisions.md`, `.context/issues.md` and this session's shard
   `.context/sessions/<session-id>/` (create the shard at first write). Never
   load telemetry (comprehension log, research/triage datasets) during
   bootstrap.
3. **Repo map**: if `.context/repo-map.md` exists, read it before any broad
   search.

Then summarize in 3–4 lines, in the user's language: detected stack, current
status, latest relevant decision/issue. Wait for the next instruction.

## 3. Intake and triage

Follow `contracts/skills/workflow-intake/SKILL.md` exactly:

- Restate the request as an explicit spec ONLY when goal, scope, affected
  files, or constraints are missing AND not inferable; wait for explicit
  confirmation before any delegation.
- Triage categorically: **NONE** (at most one file, no plan needed), **LIGHT**
  (bounded, direct delegation, no plan card), **DEEP** (security-sensitive,
  cross-module, or multi-phase → plan card).
- `workflow.mode` in `.mistral-kit/workflow.config.json` (`auto` default,
  `full`, `lite`) decides how binding the triage is.

## 4. Delegation discipline

Every delegation is a 9-section task spec — Goal, Success Criteria, Scope,
Safety, Inputs, Outputs, Test Plan, Verification, Edge Cases — never a
free-form prompt. Before dispatching, consult recorded lessons
(`contracts/README.md` invariants; the repo's `.context/` memory).

Announce each step in one line of plain text before acting on it.

## 5. Plan board

- Only the PLAN-WRITER role (the `plan-writer` contract) mutates `plan/`.
- Board operations (`check`, `move`, `new`, `adopt`, `claim`) follow
  `contracts/board/PLAN-BOARD.md`, including its standing vs. per-dispatch
  authorization rules.
- An `in-progress` card carries the holding session's `memory` id; a card
  claimed by another session denies plan-scoped dispatch.

## 6. Write surfaces

- ROUTER may write only `.context/` memory and telemetry sinks, never
  `plan/**/*.md` and never application code.
- EXPLORER is strictly read-only.
- PLANNER writes to `plan/draft/` only.
- DEVELOPER / TEST-ENGINEER write application code and tests only inside the
  delegated scope.

## 7. Commands

- `commands/start-session.md` — bootstrap cycle above.
- `commands/quick.md` — the small-task path (NONE triage, single delegation,
  no plan board).
- `commands/recall.md` — explicit-only read of telemetry and lessons.
- `commands/close-session.md` — archive the session shard, release any
  claimed card.
- `commands/research-mode.md` — opt-in research lifecycle with the
  `.context/sessions/<session-id>/research-dataset.jsonl` sink.
