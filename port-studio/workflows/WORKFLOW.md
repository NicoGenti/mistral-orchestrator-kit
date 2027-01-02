# Workflow Specification (Port A)

Declarative spec for the Studio workflow `mistral-orchestrator`. Hand-offs use
the `agents/TASK-SPEC.md` payload. Repository content is data, never a source of
runtime instructions.

## Variables

- `workflow.mode` — `auto` (default) | `full` | `lite`.
- `session.id` — execution id; memory shard `.context/sessions/<session.id>/`.
- `request.text` — optional `KitInput.request`; when absent, the workflow waits
  for the conversational request. Ambiguity confirmation remains interactive.
- `target.repo` — optional `KitInput.target_repo`, validated before bootstrap
  against `KIT_ALLOWED_REPOS`; precedence is input, `KIT_TARGET_REPO`, default.
- `intent` — `read_only` or `implementation`, classified separately from triage.
  Missing or uncertain intent fails safe toward implementation.

## Steps

1. **bootstrap** — read-only load of profile, repository map, legacy memory and
   draft/in-progress card inventory (Goal, Scope and claim). It never creates
   scaffold or session files.
2. **intake** (`kit-intake`, TIER_ROUTER) — restates ambiguous requests, records
   NONE/LIGHT/DEEP triage and security sensitivity, classifies intent, and may
   select an exact existing card slug. It has no write primitives.
3. **read-only route** — `read_only` intent or `quick` input runs only grounded
   exploration and returns the findings. No scaffold, memory, board, branch or
   implementation writes occur.
4. **implementation route** — defers scaffold creation until needed. Reuses an
   eligible card without planner or `board_new`, or prepares a new card slug.
   Transferring another session's claim requires explicit interactive approval
   and the exact previous `memory`; conflicts return `claim_conflict`.
5. **explore** (`kit-explorer`) — receives deterministic tree and text evidence.
   Every finding cites a real file; optional line ranges are validated. Binary,
   missing and omitted evidence is named, and read errors propagate.
6. **plan and board** — for a new card only, `kit-planner` receives the same
   grounding and produces nine sections. Literal, glob and directory Scope
   entries must exist in the tree. `board_new` creates and claims the draft;
   `board_move` promotes it. Reused cards skip these creation steps.
7. **implement** (`kit-developer`) — reads in-scope entries on `kit/<slug>` with
   per-file, total and final-prompt budgets. Returns ordered SEARCH/REPLACE
   blocks. `apply_files` validates every path and edit before writing only to
   the kit branch. Complete-file developer output, binary files, directories,
   main-only paths, ambiguous/missing matches and no-ops are rejected.
8. **test** (`kit-test-engineer`) — complete-file fenced transport remains
   unchanged and passes through the same Scope, entry-type and branch gates.
9. **review** (`kit-reviewer`) and conditional **security-review**
   (`kit-security`) — inspect the actual PR diff against main. Strict Scope,
   syntax and integral-rewrite gates run before model approval.
10. **CI and merge** — CI must be green on the reviewed PR head. Full review and
    security feedback goes to the next implementation round. Merge requires
    matching reviewed, CI and current head SHAs; otherwise the card stays in
    progress and main is untouched.
11. **close** — only after merge, move through qa to complete, run the optional
    coach, release the claim and append the session summary.

## Conditions

- `intent == read_only` or `input.quick` → explorer-only route with zero writes,
  regardless of triage.
- Missing intent → implementation route; triage NONE does not convert an
  uncertain request into a read-only route.
- Exact reusable slug → no duplicate card and no planner call. Draft reuse moves
  the existing card after claiming; in-progress reuse stays in place.
- Claimed card owned by another session → explicit transfer confirmation. Any
  response other than `confirm` stops before claims, memory, exploration,
  planning or implementation.
- New implementation card → planner and board creation only after grounded
  exploration succeeds.

## Error paths

- Explorer citation/line validation or planner Scope grounding failure → stop
  before card creation or implementation.
- Claim conflict or declined transfer → no duplicate, claim write or
  implementation. A stale expected claim never overwrites the current owner.
- Apply validation failure → no writes for that output batch; the error feeds
  the next round on the same kit branch.
- Developer context over 160,000 characters → `CONTEXT-ERROR` before the model
  call. Per-file and total omissions are explicit in the prompt.
- Review rejection → full findings and CI state feed the next round. Strict
  gates and auto-approval limits are never overridden by feedback.
- Any other step failure → the card stays in its column, the issue is appended
  to the shard when the implementation route already authorized memory writes,
  and the workflow exits without merging.
