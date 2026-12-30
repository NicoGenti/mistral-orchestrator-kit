# Managed worker (port-studio/src)

Standalone worker project for the managed deployment of the
`mistral-orchestrator` workflow. Build directory: this folder
(`build_directory: port-studio/src` in the deployment spec).

## Layout

```
port-studio/src/
├── Dockerfile                  # worker image (docs: managed deployments)
├── pyproject.toml / uv.lock
├── entrypoints/worker.py       # discovers workflows in the `workflows` package
├── workflows/
│   ├── orchestrator.py         # the conversational workflow + kit activities
│   ├── special.py              # tier→model binding, contract-driven specialists
│   ├── plan_board.py           # deterministic plan-board port (check/move/new/adopt/claim)
│   └── repo_io.py              # GitHub repository access (memory, board, code)
└── contracts/                  # snapshot of contracts/ (scripts/sync-contracts.sh)
```

## Configuration (deployment environment)

| Variable | Meaning | Default |
| --- | --- | --- |
| `kit_github_token` | GitHub PAT with read/write on the target repo (**required** — created as the workspace secret `kit_github_token`; the binding keeps the secret's case, and the worker also accepts `KIT_GITHUB_TOKEN`) | — |
| `KIT_TARGET_REPO` | Default `owner/repo` the kit works on | `NicoGenti/mistral-kit-test` |
| `KIT_ALLOWED_REPOS` | Comma-separated `owner/repo` allowlist for the optional `target_repo` input. If unset, only `KIT_TARGET_REPO` is allowed. | `KIT_TARGET_REPO` |
| `KIT_MODEL_ROUTER` | TIER_ROUTER model | `mistral-small-latest` |
| `KIT_MODEL_REASONING` | TIER_REASONING model | `mistral-large-latest` |
| `KIT_MODEL_CODE` | TIER_CODE model | `codestral-latest` |
| `KIT_MODEL_FAST` | TIER_FAST model | `mistral-small-latest` |
| `KIT_MODEL_REVIEW` | TIER_REVIEW model | `mistral-large-latest` |
| `KIT_MAX_REVIEW_ROUNDS` | review-rejection loop cap | `2` |

Tier fallbacks (one hop, per the contracts): `TIER_ROUTER → TIER_REASONING`,
`TIER_REVIEW → TIER_CODE`.

## Workflow input

`KitInput` keeps `quick`, `research` and `recall`, and adds two optional fields:

- `request`: when non-empty, skips the initial conversational prompt. Ambiguity
  confirmation still uses the interactive input when required.
- `target_repo`: `owner/repo` to use for this execution. It is validated before
  bootstrap against `KIT_ALLOWED_REPOS` and propagated explicitly to every
  activity. Precedence: input, `KIT_TARGET_REPO`, then the built-in default.

```json
{
  "quick": false,
  "research": false,
  "recall": false,
  "request": "Aggiungi il modulo temperature e i relativi test",
  "target_repo": "NicoGenti/mistral-kit-test"
}
```

Both fields can be omitted to preserve the existing conversational behavior.

## Run locally

```bash
uv sync --frozen
export MISTRAL_API_KEY=...      # your API key (local dev only)
export KIT_GITHUB_TOKEN=...     # PAT for the target repo
uv run python -m entrypoints.worker
```

## Deploy (managed)

1. Push the repo; install the [Mistral GitHub App](https://github.com/apps/mistralai) on it.
2. Create the secret `kit_github_token` in the deployment's workspace (lowercase: the binding carries the secret's name verbatim into the environment).
3. Create the deployment with:
   - repository: this repo, branch `main`
   - `build_directory`: `port-studio/src`
   - `dockerfile_path`: `Dockerfile`
4. Run `mistral-orchestrator` from Studio or attach it in Vibe Work
   (it returns `ChatAssistantWorkflowOutput`, so it publishes as an assistant).

## Notes

- The router invariant is structural: the intake step calls only the router
  model with a classification prompt; it has no write primitives.
- Session memory shards: `.context/sessions/<session-id>/` in the target repo
  (progress / decisions / issues, append-only).
- Plan board operations follow `contracts/board/PLAN-BOARD.md`; mutations
  stay under `plan/` and the claim frontmatter enforces single-session
  ownership of an in-progress card.
