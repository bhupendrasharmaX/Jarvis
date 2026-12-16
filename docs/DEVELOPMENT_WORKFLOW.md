# Development workflow

## Starting point and approval

The inspected workspace contained local agent tooling under `.agents`. No application files, Git metadata or AGENTS.md were found. This milestone delivers the six design documents. Record the owner's architecture approval before beginning Phase 1. Recheck repository state and applicable AGENTS.md files at the start of each future change.

## Implementation cycle after approval

1. Establish Git history in the intended project checkout. Use a focused branch per slice. Keep model weights, local profiles, environment secrets, test recordings and tokens outside Git. Use GitHub for reviewed changes once the repository destination is configured.
2. Work in Google Antigravity or Codex CLI against the same Python 3.12 virtual environment. Declare core and optional dependencies separately in project metadata and lock tested versions. Provision models explicitly and record their versions, licenses and integrity information.
3. Choose one observable behavior from the [roadmap](ROADMAP.md). Trace the normal UI entry point, affected contracts, failure states and security decision. Add automated tests for success, failure and relevant regressions, then implement the smallest working slice.
4. After every meaningful change run its targeted tests, followed by the affected integration suite. Before merge run the full suite, static checks and a Windows 11 smoke test. Record exact commands, versions, results and any unavailable prerequisites. A skipped device test requires a separate hardware run before claiming device support.
5. Update the relevant design or setup document, inspect Git status, staged and unstaged diffs, and review security-sensitive changes against [security policy](SECURITY.md). Confirm no unrelated files or secrets are included. Commit a coherent change and preserve a reversible migration path.

## Test boundaries

| Layer | Verification |
|---|---|
| Domain and policy | Use pytest and a controlled clock for scope, budgets, cancellation, approval expiry and scheduling across timezone changes. |
| Storage and adapters | Use temporary real SQLite and Chroma profiles for migrations, retention and recovery. Exercise installed Ollama and approved tool handlers through their public contracts. |
| Desktop and hardware | Exercise queued events, approval previews and shutdown using Qt tests. Perform real microphone, speaker, camera and wake checks on Windows. |
| External services | Use test-only doubles for deterministic rate limits and timeouts. Run opt-in contract checks with dedicated accounts and explicit approval of outbound effects. |
| Release | Install on a clean profile, disconnect the network after provisioning, restore a backup and repeat the primary flows. |

Production adapters report unavailable capabilities and typed failures. Keep doubles confined to tests. Record stack traces with sensitive values removed, show actionable failures in the dashboard and preserve unknown outcomes for reconciliation. For documentation-only changes, check relative links, diagram fences, cross-document terminology and phase boundaries.
