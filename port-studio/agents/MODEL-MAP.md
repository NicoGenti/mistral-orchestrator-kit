# Model Map (Port A)

Binding table: contract → Studio agent → Mistral model class. Each Studio
agent's system instructions are the body of the corresponding contract file
(`contracts/agents/<id>.md`) with the runtime-mapping note resolved by this
port (file tools via the repo connector, no OpenCode-specific tools).

| Contract (tier) | Studio agent | Mistral model class | Write surface |
| --- | --- | --- | --- |
| `orchestrator` (TIER_ROUTER) | `kit-intake` | small / cheap instruct | none (no file tools) |
| `explorer` (TIER_FAST) | `kit-explorer` | small / cheap instruct | read-only |
| `profiler` (TIER_FAST) | `kit-profiler` | small / cheap instruct | `.mistral-kit/`, `.context/`, `plan/` scaffold only |
| `planner` (TIER_REASONING) | `kit-planner` | large reasoning | `plan/draft/` only |
| `plan-writer` (TIER_REASONING) | `kit-plan-writer` | large reasoning | `plan/` (sole board owner) + `plan_board` tool |
| `oracle` (TIER_REASONING) | `kit-oracle` | large reasoning | none (design consult) |
| `developer-fixer` (TIER_CODE) | `kit-developer` | code-specialized | delegated scope + tests |
| `test-engineer` (TIER_CODE) | `kit-test-engineer` | code-specialized | test files |
| `code-reviewer` (TIER_REVIEW) | `kit-reviewer` | strong general model | read-only |
| `security` (TIER_REASONING) | `kit-security` | large reasoning | read-only |
| `comprehension-coach` (TIER_FAST) | `kit-coach` | small / cheap instruct | read-only + telemetry sink |
| `librarian` (TIER_FAST) | `kit-librarian` | small / cheap instruct + web tool | none |
| `build-helper` / `npm-helper` / `deploy-helper` (TIER_FAST) | `kit-ops` | small / cheap instruct | build/deploy surfaces, routed on matching failures only |
| `orchestrator-quick` (TIER_ROUTER) | entrypoint, not an agent | — | see `workflows/ENTRYPOINTS.md` |

## Tier fallbacks

Same one-hop fallbacks as the original kit, applied when a tier's model is
unavailable in the workspace: `TIER_ROUTER → TIER_REASONING`,
`TIER_REVIEW → TIER_CODE`. Never chained.

## Enforcement

- The router invariant (intake never writes code) is **structural**: the
  intake agent gets no file-write tools, only the classification schema and
  the dispatch decision.
- Boundaries of each specialist (read-only, `plan/draft/` only, etc.) are
  declared in the agent's tool grants, mirroring the contract bodies.
