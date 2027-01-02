# Plan Board Contract

Ported from the OpenCode plan-board (CLI + native `plan_board` tool). The board
is a file-based kanban in the target repository.

## Layout

```
plan/
├── README.md
├── draft/        # planner output, not yet adopted
├── in-progress/  # adopted, being implemented (one phase at a time)
├── qa/           # implementation done, under test/review
└── complete/     # verified
```

A plan card is a nine-section markdown file. An `in-progress` card carries the
holding session's `memory` id (the session shard that claimed it); a card
claimed by another session denies plan-scoped dispatch for everyone else.

## Operations

Deterministic, exit-code contract: `0` = ok (warnings allowed), `1` = blocking
error. Outcome is a JSON payload.

| Command | Effect |
| --- | --- |
| `check` | Audits board structure and card conformance. |
| `move`  | Promotes a plan between columns (draft → in-progress → qa → complete). |
| `new`   | Creates a plan card from a nine-section markdown body. |
| `adopt` | Normalises a legacy/non-conforming plan file. |
| `claim` | Sets or releases a card's `memory`; optional `expected_memory` guards the exact previous claim. |

## Claim transfer

Reusing a draft or in-progress card must not create a duplicate. A card already
claimed by another session requires explicit interactive confirmation before
ownership transfers. The write must supply the exact previous `memory` value as
`expected_memory`; a stale or different value fails with `claim_conflict` and
performs no write. Declining the confirmation performs no claim, card or
implementation mutation.

## Authorization

- **Standing** (`plan-board-standing-v1`): `check` and `move` of
  already-conforming files need no fresh approval.
- **Per-dispatch**: `new`, `adopt`, `claim`, body edits, deletion, rename —
  each requires an approved Mutation Summary for that dispatch.
- Mutations must stay under the board root `plan/`.

## Porting notes

- The deterministic logic (pure, no host dependencies) lives in the original
  `plugin/src/plan-board.ts` and `scripts/` of the source kit and is portable
  as-is to any port as a tool or script.
- `port-vibe` runs it as a shell script / tool wrapper.
- `port-studio` exposes it as a custom tool or a workflow step.
