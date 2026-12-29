# Task Spec Payload (Port A)

The 9-section task spec is the only inter-step payload. Every workflow hand-off
carries this schema; free-form prompts between steps are a protocol
violation.

```json
{
  "goal": "The outcome the user wants, one sentence.",
  "success_criteria": "Observable conditions that prove the goal is met.",
  "scope": { "in": ["paths/modules touched"], "out": ["explicit exclusions"] },
  "safety": "Constraints: no force-push, no secret exposure, no schema drops, …",
  "inputs": {
    "available": "Files, findings, repo-map sections, prior step outputs",
    "code_graph": "present | absent"
  },
  "outputs": "Artifacts the step must produce and where they are written.",
  "test_plan": "How the change is verified, before implementation.",
  "verification": "The exact commands the step ran, with raw output paths.",
  "edge_cases": "Failure modes considered and how each is handled."
}
```

Rules:

1. A step starts only with a complete spec; a section that cannot be filled is
   a routing gap — the step refuses the dispatch instead of improvising.
2. The `verification` section is written by the step itself, with real command
   output; the review steps read it before opening files.
3. A sub-step that would need to ask the user is not dispatchable in an
   API-triggered run — the workflow fails fast with the restatement request
   instead.
