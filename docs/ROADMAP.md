# Delivery sequence

The owner authorized Phase 1 as a headless Python foundation. The text dashboard and Ollama conversation slice follow this foundation in a later iteration. Each row is an incremental, independently verifiable slice. Existing slices remain usable as later capabilities are added.

| Phase | Deliverable | Exit demonstration |
|---|---|---|
| 1. Foundation | Python 3.12 lifecycle, validated settings, structured logging, SQLite sessions and a CLI health service. | Start and stop cleanly, verify a real database connection and exercise failure recovery through tests. |
| 2. AI intelligence engine | CLI conversations, local model discovery, streaming, saved sessions and individually approved cloud requests. | Stream a reply, resume a saved session and reject requests that exceed privacy or spending limits. |
| 3. Voice | Push-to-talk, bilingual ASR, offline synthesis and opt-in wake detection. | Demonstrate English and Hindi exchanges, interrupt playback and measure false wakes with local assets. |
| 4. Native desktop | PySide6 dashboard for conversations, voice, models, saved chats, runtime monitoring and permissions. | Stream and cancel a reply, review a cloud request, select a model and forget a saved conversation. |
| 5. Windows automation (complete) | Secure tool registry, scoped document operations, application and window controls, process information, clipboard approval, fixed terminal commands and audit history. | Verified approval denial and expiry, unsafe path rejection, an approved document lifecycle and a fixed diagnostic command on Windows 11. See the [automation guide](AUTOMATION_SECURITY.md). |
| 6. Persistent memory (implemented) | Explicitly retained preferences, project notes, document excerpts and conversation summaries, with scoped recall and optional local semantic search. See the [memory guide](MEMORY_SYSTEM.md). | Verified project continuation after restart, correction, deletion and expiration. Live ChromaDB verification requires the optional memory dependency. |
| 7. Autonomous agent engine | Bounded multi-step planning, registry execution, approval checkpoints, verified reports and durable task history. | Use the [agent engine](AGENT_ENGINE.md) to prepare and verify a weekly report, deny sharing, cancel a run and recover from a temporary read failure. |
| 8. Visual intelligence | One-shot capture and preview, local OCR, error recognition and image questions through the central orchestrator. | Capture with consent, inspect extracted text, explain a visible error and review each cloud transfer. See the [vision guide](VISION_SYSTEM.md). |
| 9. Integrations and scheduling | Desktop tools for GitHub, Google Calendar, Gmail, public web pages, workspace documents, configured MCP servers, local reminders and scheduled diagnostics. | Verify approval and local-only behavior, extract workspace text and recover a reminder after restart. Live account verification requires configured provider credentials. See the [integrations guide](INTEGRATIONS.md). |
| 10. Production readiness and Windows deployment | Portable Windows executable, per-user installer definition, opt-in startup, recoverable profiles and deployment documentation. | Start and close the portable desktop, run offline diagnostics, restore a snapshot and verify dependency and release manifests. See the [installation guide](INSTALLATION.md) for build and installer verification. |
| 11. Android phone control | ADB-based tools for device status, opening apps, keys, taps, swipes, text input, links, dialer, screenshots, notifications and Wi-Fi pairing, all through the tool registry with approvals and audit. | List a USB-connected phone, open an app after approval, deny an action and confirm nothing was sent, then connect over Wi-Fi. See the [phone setup guide](PHONE_SETUP.md). |
| 12. Chat and voice commands | Typed, dictated and spoken requests run through the tool registry, matched by built-in English and Hinglish phrases with an optional local-model suggestion limited to an allowlist. Voice asks for spoken approval and speaks the result. | Open a phone app from desktop chat after approval, deny a spoken approval and confirm nothing was sent, and get an ordinary answer to a question. See [chat and voice commands](COMMANDS.md). |

Phone commands also support approved contact lookup, SMS and WhatsApp drafts, and swipes scaled to the phone display. Real-device validation remains pending.

## Risks that affect sequencing

Optional API service work remains on the release backlog.

| Risk | Decision or experiment |
|---|---|
| Model working set exceeds RAM or VRAM | Benchmark a short and a long conversation before enabling concurrent vision and ASR. Record latency and peak memory. |
| Native Python packages or assets lack suitable Windows builds | Exercise clean Python 3.12 installation and offline provisioning for each adapter before adopting it. Keep optional dependencies isolated. |
| Hindi voice quality or wake phrase reliability varies by device | Validate with the actual microphone, speaker and local voices. Keep push-to-talk and typed correction available. |
| Qt freezes during streaming or shutdown | Exercise slow inference, device disconnection and cancellation while interacting with the dashboard. |
| Stale index, changed file target or duplicate remote side effect | Test interruption between durable state changes, revalidate approvals at dispatch and reconcile uncertain operations. |
| Provider or browser behavior changes | Maintain adapter contract tests, pin tested versions and display capability health per integration. |
