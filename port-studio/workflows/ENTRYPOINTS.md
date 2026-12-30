# Entrypoints (Port A)

Equivalents of the original kit's five commands, as Studio entry prompts /
triggers.

| Command | Studio equivalent | Behavior |
| --- | --- | --- |
| `/start-session` | Entry prompt of the `mistral-orchestrator` workflow (or a conversation with the app front-end) | Runs intake bootstrap: profiler if needed, memory shard load, repo map, 3–4 line status summary. |
| One-shot/API run | Optional `KitInput.request` and `KitInput.target_repo` | Uses the supplied request without the initial prompt; validates the repository against `KIT_ALLOWED_REPOS` before bootstrap. |
| `/quick` | Trigger variable `quick: true` (or a separate `mistral-quick` workflow) | NONE triage: one direct specialist step, no plan board, no session memory. Escalates to the full workflow if more than one delegation is needed. |
| `/recall` | Conversation prompt `recall` | Explicit-only read of `.context/` lessons, comprehension records and telemetry. Never part of bootstrap. |
| `/research-mode` | Trigger variable `research: true` | Research lifecycle with the append-only `.context/sessions/<session.id>/research-dataset.jsonl` sink. |
| `/close-session` | End-of-run step (automatic) or conversation prompt `close` | Archive the shard, release the claimed card, emit the final summary. |

Notes:

- Interactive confirmation of a restated request requires a Studio app
  front-end (conversation). In scheduled/API-triggered runs the intake step
  fails fast with the restatement request as the error payload.
- Scheduled runs (nightly review, dependency sweeps) enter at step
  **review** with a synthetic task spec, never at intake.
