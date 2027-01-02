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
│   ├── orchestrator.py         # conversational workflow + kit activities
│   ├── special.py              # tier/model binding and runtime boundaries
│   ├── plan_board.py           # deterministic plan-board operations
│   └── repo_io.py              # GitHub repository access and entry types
└── contracts/                  # snapshot of contracts/ (scripts/sync-contracts.sh)
```

## Configuration (deployment environment)

| Variable | Meaning | Default |
| --- | --- | --- |
| `kit_github_token` | GitHub PAT with read/write on the target repo (required; the worker also accepts `KIT_GITHUB_TOKEN`) | — |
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

## Workflow input and intent

`KitInput` keeps `quick`, `research` and `recall`, and adds two optional fields:

- `request`: when non-empty, skips the initial conversational prompt. Ambiguity
  confirmation still uses interactive input when required.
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

Intent is classified separately from NONE/LIGHT/DEEP triage. `read_only` always
takes the explorer-only quick path. Bootstrap is read-only, and this path performs
no scaffold, memory, board, branch or implementation writes. Missing or uncertain
intent fails safe toward `implementation`; triage alone never authorizes writes.
Scaffold creation is deferred until an implementation path actually needs it.

## Grounding and card reuse

Bootstrap inventories draft and in-progress cards with Goal, Scope and claim.
The intake may select an exact existing slug. Reuse skips planner and `board_new`;
a draft is moved to in-progress after claiming. A card owned by another session
requires explicit interactive transfer confirmation. The claim write supplies the
exact previous `memory` as `expected_memory`; stale values and conflicts return
`claim_conflict` without writing. Declining performs no duplicate, claim or
implementation mutation.

Explorer and planner receive a deterministic repository tree plus text evidence
from manifests, documentation, project profile and CI workflows. Binary, missing
and over-budget evidence is named as omitted. Every nonempty explorer finding
must cite a real file; optional 1-based line ranges are checked against the file.
Planner Scope entries must be grounded in the same tree. Evidence read errors are
not silently converted into findings.

## Branch isolation, Scope and merge gates

The kit never commits implementation files directly to `main`.

- Implementation and test writes go only to `kit/<slug>`, created from `main`.
  Model output can never write `.context/` or `plan/`; the orchestrator owns
  session memory and board mutations through their dedicated activities.
- `Repo.read_entry` distinguishes file, directory and missing entries. Binary
  decode errors and directories are rejected before writes.
- After each implement+test round the kit opens or reuses a pull request from
  `kit/<slug>` to `main`, titled `kit: <goal>` with the card as description.
- `review` and `auto_approve` read the real PR diff, not the model-reported file
  list. `ci_status` reads the head of `kit/<slug>`.
- Merge requires an approved review, green CI on the PR head, and matching
  reviewed, CI and current PR SHAs. Otherwise the card stays in progress and
  `main` is untouched. Strict Scope and integral-rewrite gates remain in force.

### Card Scope format

The `## Scope` section is the allowlist for changed files: one repo-relative
literal, glob or directory per line, optionally bulleted and backtick-quoted.
Only `*` and `?` are glob operators. Square brackets are always literal,
including inside mixed globs. A trailing `/` allows files under that directory.
Free prose and `###` subsections are ignored.

```markdown
## Scope
- src/components/Results.jsx
- scripts/*.py
- pages/comune/[slug].js
- docs/
```

Planner validates literals, matching globs and existing directories against the
repository tree. New files planned by the model belong under an existing
directory entry. `apply_files` validates every output path before any write and
rejects unsafe, main-only or out-of-Scope paths.

### Targeted developer edits and context budget

The developer uses fenced file blocks containing ordered SEARCH/REPLACE edits:

````text
```src/app.py
<<<<<<< SEARCH
exact existing text
=======
replacement text
>>>>>>> REPLACE
```
````

Each nonempty SEARCH must match exactly once. Empty SEARCH is allowed only for a
new or empty file. Missing, ambiguous, malformed and no-op edits are rejected.
Multiple edits apply in output order, and every block is validated before the
first write. Complete-file developer output is rejected. The test-engineer
transport remains complete-file fenced blocks and is still subject to Scope and
review gates.

Developer context is capped at 20,000 characters per file and 120,000 characters
across original files. Omitted, binary, missing and directory entries are named
in the prompt. A final prompt over 160,000 characters returns `CONTEXT-ERROR`
before the model call. Review and security feedback passes in full to the next
round rather than being truncated.

## Run locally

```bash
uv sync --frozen
export MISTRAL_API_KEY=...      # your API key (local dev only)
export KIT_GITHUB_TOKEN=...     # PAT for the target repo
uv run python -m entrypoints.worker
uv run python -m unittest discover -s tests -v
```

## Deploy (managed)

1. Push the repo; install the [Mistral GitHub App](https://github.com/apps/mistralai) on it.
2. Create the secret `kit_github_token` in the deployment's workspace.
3. Create the deployment with:
   - repository: this repo, branch `main`
   - `build_directory`: `port-studio/src`
   - `dockerfile_path`: `Dockerfile`
4. Run `mistral-orchestrator` from Studio or attach it in Vibe Work.

## Notes

- The router invariant is structural: intake has no write primitives.
- Specialist runtime prompts declare no tools, treat repository contents as
  untrusted data, and give the activity's explicit transport precedence over
  generic contract Output formats.
- Session memory shards live at `.context/sessions/<session-id>/` in the target
  repository (progress / decisions / issues, append-only).
- Plan board operations follow `contracts/board/PLAN-BOARD.md`; mutations stay
  under `plan/` and claims enforce single-session ownership.
