# AI, speech and perception

## Request and model selection

The orchestrator supplies a task type, language, privacy scope, input modalities, deadline and context budget. Each provider advertises installed model identity, locality, context capacity, supported modalities and structured-output support. Generation streams text or a typed proposal. Embedding returns a versioned vector. Timeout, cancellation, invalid output and unavailable model are distinct results.

1. Apply local-only, enabled-provider and data-sharing policy first. Default to Ollama on loopback, cloud disabled. A local endpoint must serve a verified local model.
2. Filter for required language, modality and context size. Prefer the user's configured eligible model, then the smallest locally validated candidate that meets the task's quality target. Use a dedicated embedding model for retrieval.
3. Reserve output space, trim older turns and cap retrieved context. Keep instructions, user input, retrieved evidence and tool receipts in distinct fields. Preserve source IDs for memory or document claims.
4. On memory pressure reduce concurrency or choose a validated smaller local model. If no model qualifies, report the missing capability. Cloud requires deliberate enablement, local-only off and approval of the outgoing material. A provider failure cannot switch privacy class automatically.

## Memory and planning

Keep the working transcript in session memory unless history retention is enabled. Explicit “remember” requests create scoped records after scope confirmation. Present inferred preferences as suggestions for review. Retrieve active-project records plus permitted personal preferences, rank by relevance and recency and allow correction or forgetting in the dashboard. Do not promote tool output to a user preference automatically.

For a task, request a bounded list of steps with tool name, arguments, dependencies and expected evidence. Parse against registered schemas. Reject unknown fields, invented tools and circular dependencies. Limit step count, revisions, runtime and model calls per task. Resolve each step's inputs from actual preceding receipts, then apply registry policy. A model's prediction of success has no execution status. Compose the final answer from completed, failed, skipped and uncertain step records.

## Voice and vision pipelines

- Start with push-to-talk. For opt-in “Hey Jarvis,” evaluate a local keyword detector with a licensed phrase model against recordings of the owner's accent and room noise. Keep only a rolling in-memory buffer, gate utterances with voice activity detection and pause listening during playback to avoid self-triggering.
- Use multilingual local ASR for English, Hindi and mixed utterances. Preserve the original script and expose transcript correction. On ambiguous names, paths or recipients ask for clarification. Render replies with an installed language-matched voice or an evaluated local neural voice. Interrupt playback on user cancellation. Missing voice assets leave the text response available.
- For screen understanding, send only an approved region to local OCR or a vision-capable model. Preserve bounding boxes for text references. Camera uses explicit session consent and stops on lock or cancellation. Discard raw frames and audio after analysis by default. Treat uncertain observations as questions before planning a computer action.

## Evaluation before selecting defaults

Use consented English, Hindi and code-switched samples. Record transcription errors, wake misses and false triggers per listening hour, time to first audio, naturalness judgments and memory use on target hardware. Test project isolation, grounded answers and correction after forgetting. Compare proposed tool schemas to labeled intents and ensure malformed or injected proposals never dispatch. Keep model identifiers, quantization, context size and device profile alongside results so upgrades can be compared.
