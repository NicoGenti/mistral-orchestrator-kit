# Skill loading map (Port B)

The skills live in `contracts/skills/` and stay runtime-agnostic. This map
says when to load each and how the host-specific names inside them resolve in
this port.

| Skill | Load when | Runtime mapping |
| --- | --- | --- |
| `workflow-intake` | Ambiguous request, or a `workflow.mode` decision. Never on a clear request under `auto`. | config at `.mistral-kit/workflow.config.json`; dispatch = the delegation step. |
| `security-audit` | Before routing `security` review; the change touches auth, crypto, input handling, secrets. | none needed — protocol only. |
| `build-debug` | Routed on a build failure. | shell tool for build commands. |
| `npm-debug` | Routed on dependency/npm failure. | shell tool. |
| `structural-search` | Structural (AST) questions during exploration. | use `sg`/ast-grep via shell when available; skip silently otherwise. |
| `comprehension-workflow` | A comprehension-coach verdict is requested. | telemetry sinks under `.context/sessions/<session-id>/`. |
| `dev-cleanup` | Post-phase cleanup before a card moves to `qa`. | shell + file tools. |
| `github-actions-cicd` | CI workflow or Actions failure routed to `build-helper`/`deploy-helper`. | shell; fetch via the runtime web tool if needed. |
| `examples` | Reference material; never loaded into a live context wholesale. | — |
