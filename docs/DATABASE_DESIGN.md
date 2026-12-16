# Local database design

SQLite is the system of record under the user's LocalAppData profile. Phase 6 caches embeddings in SQLite and builds a scoped ChromaDB collection in memory for each semantic query. The implemented schema and retention behavior are documented in the [memory guide](MEMORY_SYSTEM.md). The table and recovery plan below describe the longer-term design, including a persistent index worker. Store UTC timestamps, stable generated IDs and schema versions. Enable foreign keys on every connection. Use short transactions, WAL and bounded busy retries.

| Table | Main fields and integrity rules |
|---|---|
| projects | id PK, name, approved workspace root. Archive projects explicitly. |
| conversations / messages | Conversation has optional project FK. Message has conversation FK, sequence, role, content and created time. Unique conversation and sequence orders streaming replies. Persist completion or interruption. |
| memories | id PK, scope, optional project FK, kind, text, provenance, consent, revision and expiry. Project scope requires a project. Personal scope requires a null project. Preferences have a stable key unique within each scope. |
| index_jobs | memory ID, revision, operation, embedding profile and retry state. Unique operation per ID, revision and profile. Deletion jobs retain the ID after source deletion. |
| tasks / steps | Task belongs to a session and optional project. Steps carry dependency IDs, tool version, canonical request, status, attempt ID and sanitized receipt. Validate dependencies within the same task and reject cycles. |
| approvals | id PK, step FK, request digest, principal, scope, target preconditions, decision, expiry and consumed time. A conditional update consumes a pending approved grant once. |
| reminders / occurrences | Rule with local time, named timezone and next UTC due time. Unique reminder and occurrence instant prevents double claims after resume. Store delivery state. |
| settings | Versioned nonsecret values for local-only policy, devices, retention and selected models. Store credential references only. |
| audit_events / migrations | Append redacted action transitions with correlation ID and timestamp. Track applied migration versions and checksums separately. |

## Consistency and recovery

1. Save a memory edit and enqueue its index job in the same SQLite transaction. A single index worker processes revisions in order and retries interrupted upserts. Use stable IDs and separate collections per embedding model, dimension and schema version.
2. Filter retrieval by permitted scope, then rehydrate hits from SQLite and check consent, revision and expiry. Ignore deleted or stale hits. Use scoped lexical retrieval while Chroma is offline or rebuilding.
3. A forget request deletes canonical content, removes linked retained copies in the requested scope and queues vector deletion. Show cleanup status until complete. Apply retention to transcripts, action payloads and receipts too. Expire backup copies on a disclosed schedule and honor deletions before making restored data searchable.
4. Persist the execution claim before invoking a side effect. Commit the result afterward. A crash between these commits yields an unknown outcome. Reconcile using an idempotency key or provider receipt where supported. Require user review before repeating an uncertain action.

## Operations

Index messages by conversation and sequence, memories by project and kind, jobs by readiness, and reminders by due time. Take consistent backups with the SQLite backup interface before versioned migrations. Stop writers during migration, verify integrity and foreign keys, and preserve the previous backup on failure. Restore into a separate profile, verify schema and rebuild Chroma before switching profiles. Test upgrades with earlier schema fixtures and interruptions. Backups contain private data and require the same access controls as the live profile.
