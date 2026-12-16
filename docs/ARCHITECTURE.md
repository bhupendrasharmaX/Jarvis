# JARVIS architecture

Just A Rather Very Intelligent System is a single-user Windows 11 desktop application. Voice, tools, and integrations attach to the local conversation and orchestration layers.

## Windows deployment and lifecycle

The portable package has a GUI launcher and a console launcher. Both start the same isolated CPython runtime from a versioned folder beside the executables. The build selects source packages and runtime wheel files and keeps model weights in external storage. The installer definition places these files under the current user's Programs directory and preserves the separate profile through upgrades. [Installation guide](INSTALLATION.md)

PyInstaller was evaluated as a one-folder option with windowed and console entry points. The release build uses a bundled CPython runtime and two native launchers so the package can be assembled and checked with the Windows tooling available in the build environment. [PyInstaller packaging options](https://pyinstaller.org/en/stable/usage.html)

The CLI owns profile locking, structured logging and database lifecycle. A marker records whether the previous application session reached shutdown. The next launch after interruption uses SQLite recovery, checks integrity, and moves unfinished agent tasks to an interrupted status. Scheduled work follows its existing lease and receipt rules. The desktop requests cancellation before joining workers and closes the database after workers finish.

Backup copies a committed SQLite image with the SQLite backup API and publishes a verified snapshot without overwriting existing files. Restore uses the same profile lock, validates the snapshot, and keeps a safety copy. The profile, runtime folder, and externally provisioned model storage have independent lifecycles.

## Runtime and ownership

Use a Python 3.12 modular monolith. Qt owns the main thread. An application worker owns the async request loop and sends immutable events through queued Qt signals. Isolate blocking audio, inference clients and cancellable subprocesses from the UI thread. Keep SQLite and Chroma local to the signed-in Windows profile. Ollama runs as a separately managed loopback service. Introduce FastAPI only when a second client needs it.

```mermaid
flowchart LR
    UI[PySide6] --> Core[Orchestrator]
    Voice --> Core
    API[Optional FastAPI] --> Core
    Scheduler --> Core
    Core --> Memory
    Memory --> SQLite
    Memory --> Chroma
    Core --> Router --> Providers
    Core --> Agent --> Registry
    Registry --> Policy[Security and approvals]
    Registry --> Handlers[Automation, capture and integrations]
    Core --> Events[Progress, results and errors]
    Events --> UI
    Events --> Voice
```

| Module | Responsibility and communication |
|---|---|
| Application lifecycle | Compose adapters, load validated settings, migrate the store, probe enabled capabilities and start workers. On exit stop intake, cancel pending work, release devices and flush transactions. |
| Orchestrator | Accept a request with session, project, source and cancellation ID. Coordinate retrieval, inference and optional action proposals. Emit text deltas, approval requests and terminal outcomes. |
| AI providers | Translate typed generation, embedding or vision requests into provider calls with deadlines. Return content, usage and typed errors. |
| Model router | Select an eligible installed model using task, privacy, capabilities and resource budget. See [AI design](AI_DESIGN.md). |
| Voice | Manage device selection, wake detection, speech boundaries, transcription and playback. Submit transcripts as user input. |
| Memory | Manage user-approved retention and scoped retrieval. Load canonical records through repositories and maintain a derived vector index. |
| Vision | Analyze a user-selected image or registry-authorized frame. Return OCR spans, language and uncertain observations to the orchestrator. |
| Automation | Implement registered Windows file, app, terminal and browser operations. Return observed outcomes and bounded evidence. |
| Tool registry | Own a static catalog of versioned schemas, capabilities, policy requirements and trusted handlers. Validate and dispatch every assistant-requested computer action. |
| Agent execution | Validate proposed steps and dependencies, persist progress and submit one ready step at a time to the registry. Stop on denial, cancellation, ambiguity or budget exhaustion. |
| Integrations | Expose narrowly scoped GitHub, calendar and email operations as tools. Own provider-specific authentication, rate limits and receipt handling. |
| Scheduler | Claim due local reminders and enqueue user notifications or proposed actions through the orchestrator. After sleep coalesce missed reminders and require fresh approval for sensitive work. |
| Database | Own connections, migrations, backups and transactional repositories. See [database design](DATABASE_DESIGN.md). |
| API | Optional authenticated loopback adapter for the same request and event contracts. The desktop owns interactive approvals. |
| Desktop | Render dashboard, conversation, capability status, memory controls, approvals and task history. Forward user intent to application services. |
| Security | Resolve identity, evaluate policy and local-only restrictions, bind approvals and redact audit data. See [security design](SECURITY.md). |

## Example interaction

For “brief me on this project and email the summary,” retrieve only the active project's permitted records. Generate the summary locally and show the draft. Resolve the exact recipient before requesting send approval. The registry rechecks the approved payload, dispatches the mail adapter and records its receipt. A timeout after submission leaves delivery uncertain. The dashboard offers reconciliation and preserves the draft.

## Deployment envelope

Proposed sizing targets for validation on the owner's PC, assuming one active inference request. For text and push-to-talk, begin with a 64-bit Windows 11 CPU, 16 GB RAM, SSD and 20 GB free for small quantized models, speech assets and the profile. For larger contexts or concurrent vision and speech, evaluate 32 GB RAM and a supported GPU with 8 GB or more VRAM. Actual fit depends on weights, context and concurrent models. Measure peak memory, cold start and first-token latency before selecting a default. A microphone and speaker or headset enable voice. Camera features require an explicitly selected camera.

A free CPU-capable speech candidate is whisper.cpp with multilingual weights. Tesseract with English and Hindi language data is a free alternative to cloud OCR. Evaluate installed Windows voices for offline speech synthesis. SQLite text search provides a fallback while semantic indexing is unavailable. Check the distribution terms of each chosen model and voice pack separately. [whisper.cpp](https://github.com/ggml-org/whisper.cpp), [Tesseract](https://github.com/tesseract-ocr/tesseract)

Add providers through capability adapters and tools through reviewed registrations. Keep packages in one process until measurements or a trust boundary justify isolation. See the [delivery sequence](ROADMAP.md) and [development workflow](DEVELOPMENT_WORKFLOW.md).
