# Mistral Orchestrator Kit

The [opencode-orchestrator-kit](https://github.com/NicoGenti/opencode-orchestrator-kit)
— a cost-aware, multi-agent coding workflow (router that never writes code,
specialists on the cheapest adequate model, plan board and session memory in
your repository) — ported to Mistral, in **two ports that share one set of
contracts**.

## Repository layout

```
contracts/      Single source of truth: agent contracts, skills, plan board.
port-studio/    Port A: Mistral Studio (workflows + agents).
port-vibe/      Port B: Mistral coding agent sessions (Vibe Code protocol).
```

## Which port do I use?

| You are working in… | Use | Why |
| --- | --- | --- |
| **Mistral Studio** — you want a hosted, repeatable pipeline with per-step model choice, scheduled or API-triggered runs | `port-studio/` | The kit becomes a workflow: an orchestrator step routes to specialist agents/steps, each bound to a Mistral model matching its tier. Plan board and `.context/` live in the connected repository. |
| **An interactive Mistral coding agent** (Vibe Code / agentic session on a repo) | `port-vibe/` | The kit becomes an operating protocol: the same contracts as system-prompt rules and skills, session memory and plan board as files in the repo, tier discipline applied through model selection of the session and any subagents. |

Both ports read the same `contracts/`. The contracts are binding; the ports own
only the runtime mapping (tool names, config paths, how agents are
instantiated). If a contract changes, both ports change with it.

## Core ideas (unchanged from the original kit)

- **The orchestrator only routes.** It classifies, delegates, checkpoints. It
  cannot edit application code or run tests.
- **Models are matched to tasks** via five tiers: `ROUTER`, `REASONING`,
  `CODE`, `FAST`, `REVIEW`.
- **Context stays small**: per-session memory shards under
  `.context/sessions/<session-id>/`, compact repo map at
  `.context/repo-map.md`, one plan phase at a time with fresh context.
- **Every delegation is a 9-section task spec** (Goal, Success Criteria, Scope,
  Safety, Inputs, Outputs, Test Plan, Verification, Edge Cases), never a
  free-form prompt.
- **Ambiguous requests are restated and confirmed** before dispatch; triage is
  categorical (NONE / LIGHT / DEEP).

## Status

Work in progress. See each port's README for its coverage matrix against the
original kit.

## License

MIT — see [LICENSE.txt](LICENSE.txt). Derived from
[opencode-orchestrator-kit](https://github.com/NicoGenti/opencode-orchestrator-kit) (MIT).
