# Plan Board Tool (Port A)

Spec for the custom tool that ports the OpenCode `plan_board` tool to Studio.

## Contract

Behavior, exit codes and authorization are exactly
`contracts/board/PLAN-BOARD.md`. Input schema:

```json
{
  "command": "check | move | new | adopt | claim",
  "path": "plan/<column>/<slug>.md",
  "column": "draft | in-progress | qa | complete",
  "body": "nine-section markdown (new only)",
  "memory": "session id (claim only)"
}
```

Output: JSON payload (`{ status, warnings[] }`), `status: "error"` is blocking.

## Implementation notes

- The pure logic (validation, column moves, frontmatter normalization, claim
  bookkeeping) is host-independent in the original kit
  (`plugin/src/plan-board.ts` + `scripts/`); port it as the tool's body with
  file access rewritten to the Studio repo connector.
- The tool is granted **only** to the `kit-plan-writer` agent.
- Authorization is enforced by the caller agent, per contract: `check`/`move`
  on conforming files under the standing approval; `new`/`adopt`/`claim`,
  body edits, delete, rename require a per-dispatch approved Mutation Summary
  in the step's payload.
- Mutations must stay under the board root `plan/` — the tool rejects anything
  else.
