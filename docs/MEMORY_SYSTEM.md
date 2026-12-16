# Persistent memory

Open **Memory Management → Memories**. Leave the scope blank for personal memory. To work on a project, enter its name and choose **Switch scope**. Switching starts a fresh working conversation. Existing saved conversations remain available in their original scope under **Saved conversations**.

## Continue a project across sessions

1. Switch to `ForgePilot`. Choose **New**, select **project**, and enter a title such as “Next release” with the note “Build the offline installer before adding the updater.” Select **Save**.
2. Restart JARVIS. In a fresh local chat, ask “Continue my ForgePilot project.” An exact named continuation selects that existing project and retrieves its project notes and summaries. During an existing conversation, use the scope selector to switch deliberately.
3. For a local CLI chat use `python -m app --chat --project ForgePilot`. Adding `--save` opts into transcript retention. A resumed saved chat restores its original project. Older saved chats belong to the personal scope.

| Memory | Retention and use |
|---|---|
| Working memory | Current user and assistant turns stay in process memory by default. Switching projects clears the working transcript. |
| Conversation memory | Explicitly save a conversation for later inspection, or choose **Draft summary of current chat**. The offline summarizer extracts recent statements, preferring decisions and next steps. Review, edit and save the draft to make it retrievable. |
| Personal preferences | Save a preference in the personal scope. Relevant personal preferences can supplement an active project. |
| Project memory | Save a project note under a named scope. Retrieval can access that project's records and relevant global preferences. |
| Knowledge and documents | Paste a fact or document excerpt, enter its title and source, and save it in the intended scope. Each entry accepts up to 12,000 characters. For longer documents, save separately titled sections. |

## Inspect, correct and forget

Search or refresh the current scope and select an entry to inspect its content, source, revision, update date and expiry. Edit the selected entry and choose **Save**. Choose **New** for a separate record. Corrections preserve the record ID and invalidate cached embeddings. The store rejects stale edits and deletions. Within a scope and type, normalized duplicate content or an existing title requires editing the existing record.

Set **Expires in days** to a positive value for automatic expiration. Zero means retain until deletion. Expired records are excluded on lookup and purged during a memory read or write. Deleting a selected record requires confirmation in the dashboard and cascades to its stored vectors. Explicitly saved transcripts, separately saved summaries, backups and previously generated replies have independent lifetimes. Forget a saved transcript from its own tab. SQLite storage follows the existing Windows profile permissions.

## Retrieval and privacy

An exact request such as “Continue my ForgePilot project” uses project notes only when that project is active or can be selected in a fresh chat. If the named project is unknown or another scope is active, JARVIS sends the prompt without retrieved notes. A cancelled or failed first reply leaves the working scope unchanged. A more specific request such as “Continue ForgePilot installer testing” needs a topical match.

Dashboard searches rank records from the selected scope. Switch to the personal scope to inspect or edit global preferences. Conversation recall can also use a relevant personal preference within a project.

SQLite through SQLAlchemy owns the canonical text, metadata, revisions and expiration timestamps. Project IDs use normalized case and whitespace. A personal conversation retrieves personal records. A project conversation excludes other projects and personal documents. Typing another project's name into an ongoing project conversation does not grant access to it.

Lexical scoring measures query-word coverage with a title-match bonus. Semantic matches require cosine similarity of at least 0.78. Recency adds a small bonus only after a relevance threshold is met. For a project continuation, current project notes and summaries can qualify even when the user supplies no topic keywords. Queries with no qualifying evidence inject nothing.

Local generation takes up to three records, selects bounded excerpts, and includes their IDs and titles as untrusted reference data alongside the user request. Retrieved text has no tool authority. The request budget still applies. Context is assembled for each request and the original prompt is retained as the conversation turn. Cloud turns skip fresh memory retrieval and remain subject to the existing outbound conversation preview. That preview may include earlier replies that referenced memories.

Only explicit saves create durable notes. Inputs including titles, project names, source labels, summaries and corrected text are screened for credential labels and recognizable key formats before storage or indexing. Newly saved transcript turns with detected credentials omit both sides of the exchange. Arbitrary unlabelled secrets can resemble ordinary prose. Review text before saving it. Existing legacy transcripts are not rewritten during upgrade.

## Optional semantic search

The default retrieval path requires only SQLite. **Settings → Use relevant memories in local chats** controls injection. **Enable local semantic search** enables the Chroma path for search and recall. To provision it in PowerShell from the project root:

```powershell
.\.venv\Scripts\python -m pip install -e ".[desktop,memory]"
ollama pull nomic-embed-text
```

Use the exact installed tag in **Ollama embedding model**. Environment equivalents are `JARVIS_MEMORY_RECALL`, `JARVIS_SEMANTIC_MEMORY` and `JARVIS_EMBEDDING_MODEL`. The adapter checks local model metadata and calls the loopback embedding endpoint. Provisioning is manual. [Ollama embedding API](https://docs.ollama.com/api/embed)

The embedding interface exposes model identity and batch embedding. SQLite caches vectors by memory ID, revision and model identity including the installed digest. Each semantic query builds a temporary Chroma cosine collection with eligible record IDs and vectors. This keeps the search index scoped to the request and gives SQLite one transaction for correction, deletion and cache invalidation. The tradeoff is query-time index construction proportional to the size of the eligible scope. Chroma receives no source documents. Its default embedding function and anonymized telemetry are disabled. On dependency, model or index failure, JARVIS logs the failure class and uses lexical matches. The dashboard search reports degraded status. Canonical revisions and expiry are checked again before returning results.
