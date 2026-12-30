# Workflow Specification (Port A)

Declarative spec for the Studio workflow `mistral-orchestrator`. Steps map
1:1 to the Studio agents in `agents/MODEL-MAP.md`; hand-offs use the
`agents/TASK-SPEC.md` payload.

## Variables

- `workflow.mode` — `auto` (default) | `full` | `lite` (see
  `contracts/skills/workflow-intake/SKILL.md`).
- `session.id` — the execution id; memory shard
  `.context/sessions/<session.id>/`.
- `request.text` — optional `KitInput.request`; when absent, the workflow waits
  for the conversational request. Ambiguity confirmation remains interactive.
- `target.repo` — optional `KitInput.target_repo`, validated before bootstrap
  against `KIT_ALLOWED_REPOS`; precedence is input, `KIT_TARGET_REPO`, default.

## Steps

1. **intake** (`kit-intake`, TIER_ROUTER)
   - Loads session memory shard + `.context/repo-map.md` + project profile
     (bootstrap step runs `kit-profiler` first if they are missing).
   - Restates the request iff goal / scope / affected files / constraints are
     missing and not inferable → **confirm** step (interactive app) or fail
     with the restatement (API run).
   - Triages NONE / LIGHT / DEEP; consults recorded lessons before any plan
     card is created.
2. **profiler** (`kit-profiler`) — conditional, bootstrap only.
3. **explore** (`kit-explorer`) — read-only, search-ladder contract.
4. **plan** (`kit-planner`) — writes `plan/draft/<slug>.md` (nine sections).
5. **board-new** (`plan_board` tool via `kit-plan-writer`) — `new` + `claim`
   (sets `memory: <session.id>`).
6. **implement** (`kit-developer`) — one phase at a time, loop per phase,
   fresh context each iteration (the phase spec is the only carried context).
7. **test** (`kit-test-engineer`) — test plan from the spec, run + raw output
   into `verification`.
8. **review** (`kit-reviewer`) and, when the change touches auth/crypto/input
   handling/secrets, **security-review** (`kit-security`) — parallel fan-out.
9. **board-move** (`plan_board` via `kit-plan-writer`) — `qa` → `complete`.
10. **coach** (`kit-coach`, optional trigger) — comprehension check
    NONE/LIGHT/DEEP, telemetry append-only.
11. **close** — archive the shard, `claim --release`, summary to the user.

## Conditions

- `triage == NONE` → skip 3–5, single direct specialist step, no plan card.
- `triage == LIGHT` → direct delegations, no plan card.
- `triage == DEEP` → full path above.
- `workflow.mode == full` → always full path; `lite` → permits the quick path
  by explicit decision.

## Error paths

- Any step failure → the card stays in its column; the failure is appended to
  the shard `issues.md`; the workflow exits with the failing step's spec.
- Review rejection → back to `implement` with the reviewer's findings as the
  new spec inputs (never a free-form prompt).
