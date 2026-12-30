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

## Branch isolation, Scope and merge gates

The kit never commits implementation files directly to `main`.

- Implementation and test writes go to `kit/<slug>`, created from `main` at the
  start of the cycle. `.context/` session memory and `plan/` board cards stay
  on `main`, as before.
- After each implement+test round the kit opens (or reuses) a pull request from
  `kit/<slug>` to `main`, titled `kit: <goal>` with the card as description.
- `review` and `auto_approve` read the real PR diff (`Repo.pull_request_diff`),
  not the file list reported by the model, and compare each changed file with
  its original on `main`. `ci_status` reads the head of `kit/<slug>`, not
  `main`.
- Merge happens only when the review is approved (or auto-approved) and CI is
  green on the PR head, with the reviewed SHA equal to the CI SHA and to the
  current PR head. Otherwise the kit fixes on the same branch and repeats, up
  to `KIT_MAX_REVIEW_ROUNDS`; the card stays in `plan/in-progress/` and `main`
  is untouched. `auto_approve` refuses any diff that is out of Scope, an
  unjustified integral rewrite, or without green CI on the same head.

### Card Scope format

The `## Scope` section of a plan card is the allowlist for changed files: one
repo-relative path or simple glob per line, optionally bulleted and
backtick-quoted. A trailing `/` means "everything under this directory".
Free prose and `###` subsections are ignored.

```markdown
## Scope
- src/components/Results.jsx
- scripts/*.py
- docs/
```

`apply_files` validates every output before writing anything and refuses
out-of-Scope or unsafe paths. The PR diff is re-checked against the same Scope
at review time; `.context/` and `plan/` are always rejected inside a PR.

### Minimal diffs

Full-file fenced blocks remain the transport format, but the developer is
instructed to produce targeted edits and preserve unrelated lines. A changed
file of at least 20 lines that preserves 20% or less of its original lines is
treated as an integral rewrite and rejected unless the model output carries a
marker line:

```
Rewrite-Justification: <path>: <reason>
```

Justified rewrites still go through the code reviewer.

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
