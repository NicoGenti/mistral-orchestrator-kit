---
description: Start the session by having the orchestrator bootstrap the repo profile and load the session memory.
agent: orchestrator
---

New session. Before doing anything else, run your bootstrap cycle:

0. **Bootstrap check**: verify `.mistral-kit/PROJECT-PROFILE.md` exists AND `plan/` contains all four subfolders (`draft`, `in-progress`, `qa`, `complete`) with `plan/README.md`. If either is missing, delegate to `profiler` before any other routing. Skip only when both conditions are already satisfied.
   0b. **Design rules check**: verify a design-rules artifact exists — `.context/DESIGN-RULES.md`, root `ARCHITECTURE.md`, or root `DESIGN-RULES.md`. If none exists and the repo is empty/new, the `profiler` intake seeds `.context/DESIGN-RULES.md` from the user's goal answers. If an artifact exists, treat it as a binding input for `oracle` and `planner` routing.
   0.5. **Session memory load**: resolve the session id (`MISTRAL_SESSION_ID`, or `execute`'s `sessionID`), read the legacy `.context/progress.md`, `.context/decisions.md`, `.context/issues.md` and this session's shard `.context/sessions/<session-id>/` (`progress.md`, `decisions.md`, `issues.md`; create it at first write with the `plan:`/`started:` frontmatter; the legacy copies are written only without a session id), then `.mistral-kit/PROJECT-PROFILE.md` (if they exist) before planning any routing. If `PROJECT-PROFILE.md` reports `Code Graph: present`, note it for the Act step — it is informational only and must not delay or block delegations.
1. **Observe**: understand the request and read only what is needed for routing.
2. **Orient**: classify the request and estimate scope.
3. **Decide**: choose one agent, a sequence, or parallel subtasks.
4. **Act**: state the step in one line of plain text, then delegate via the delegation step — the dispatch tool's runtime name in OpenCode 2 (`task` is the V1 spelling and is not a tool in this runtime). `the session todo list` MAY be used when the runtime exposes it, but never rely on it: if it is unavailable, the one-line plan in your reply IS the progress record. Do not start any new work until the user gives the next instruction.

After the cycle, summarize in 3-4 lines, in the user's language (the language the user is speaking): the detected stack (from `PROJECT-PROFILE.md`), the current status of the work (from `progress.md`), and the latest relevant decision/issue if present. Then wait for the next instruction.

The comprehension telemetry write (`.context/comprehension-log.md`, legacy fallback only without a session id) is NOT part of bootstrap. It is never loaded during bootstrap either: the loaded set stays exactly `.context/progress.md`, `.context/decisions.md`, `.context/issues.md` and their session-shard copies under `.context/sessions/<session-id>/` (the comprehension log is telemetry, not session memory). The manual `/recall` command may read the log (and the per-evaluation records under `.context/comprehension/`) only under explicit user invocation — never during bootstrap. Phases 1-4 above are strictly read-only with respect to telemetry: no append, no file creation, no header emission. Telemetry writes happen only AFTER a comprehension-coach verdict is final, in a later turn — never during bootstrap.

The research dataset (`.context/research-dataset.jsonl`) is also NOT part of bootstrap and is NOT in the loaded set: it is excluded by the same isolation rule as the comprehension log. The dataset is read and written only inside the research lifecycle when research mode is active — never during session start, never during bootstrap.

The triage dataset (`.context/triage-dataset.jsonl`) follows the same isolation rule (legacy path only without a session id; otherwise the session shard): it is NOT part of bootstrap and NOT in the loaded set — written append-only, and only when triage telemetry is opted in, never read during session start or bootstrap.

Path resolution: the memory and telemetry files named here (`progress.md`, `decisions.md`, `issues.md`, `comprehension-log.md`, `research-dataset.jsonl`, `triage-dataset.jsonl`) live in the session shard `.context/sessions/<session-id>/`; the legacy `.context/` copies are read as history and written only without a session id (docs/CONFIGURATION.md#session-memory-isolation).

## Runtime tool mapping (this port)

The contracts are runtime-agnostic; in this port map them as follows (adjust
to the actual runtime tool list, and never call a name the runtime does not
have — say so instead):

- dispatch a specialist: the runtime's sub-agent invocation, if available;
  otherwise execute the delegation as a named phase of this session.
- run shell commands: the runtime's shell/bash tool.
- read / search / list: the runtime's file-read and search tools.
- change a file: the runtime's file edit/write tools.
- ask the user: only from the primary session — a dispatched sub-agent has no
  interlocutor, so NEVER dispatch a step whose only path forward is asking.
- load a skill: the runtime's skill mechanism; fetch a URL: the runtime's web
  tool (route such requests to a role that has it, e.g. `librarian`).

Routing consequence: a request carrying a URL, an issue link or any remote
document MUST be routed to a role that can fetch it — never reformulated as a
local search. When no role has the tool a step needs, say so instead of
inventing a name or a workaround.
