# Security and permissions

## Windows distribution and maintenance

- The package builder selects runtime packages and source files. Release archives exclude user profiles, dotenv files, API keys and AI model weights. Provider configuration comes from the user's profile or process environment. Use the release manifest and SHA-256 digest to verify package integrity, and require an authentic signature for production distribution.
- The Inno Setup definition runs per user with the lowest privilege level. The packaged startup switch changes only the current user's JARVIS entry after an explicit command. The installer and uninstaller preserve the user profile. [Inno Setup privilege modes](https://jrsoftware.org/inno-setup/documentation/topic_setup_privilegesrequired.htm)
- A profile lock serializes desktop and maintenance commands. Backups can contain personal data and encrypted provider grants. Restrict access to the destination and use storage protection appropriate for the profile. Restore requires explicit confirmation and preserves the previous database or corrupt files.
- Diagnostics honor local-only settings. The cloud check runs only when explicitly requested and sends the credential to the fixed OpenAI model-list endpoint. Generation, remote tools and sensitive actions retain their existing approval controls. Configure optional runtimes such as Ollama for offline operation independently.
- Structured errors record event names, exception types, timings and local incident IDs. They omit raw exception payloads, request bodies and headers. Logs rotate locally and stay on the machine.

Protect the user's files, credentials, microphone, screen, private history and external accounts. The trusted base is the signed-in user's Windows session, the installed JARVIS code, configured local runtime and desktop approval surface. Model output, voice transcripts, webpages, emails, OCR and retrieved memories are untrusted data. Same-user malware and administrator compromise exceed this boundary.

## Action authority

| Operation | Required decision |
|---|---|
| Read files or list apps | Registry checks granted read scope and allowed roots. Ask for a scope grant on first access. |
| Create, edit, move or delete a user file | Show resolved targets, change preview and overwrite or deletion consequences. Require approval for the exact operation. |
| Launch an app, execute a terminal command or change browser state | Show executable or browser destination, arguments, working directory and effect. Require approval. |
| Screen, microphone or camera capture | Obtain device, region or session-specific permission. Show a persistent active indicator and immediate stop control. Wake listening requires explicit enrollment. |
| External communication, uploads, remote AI or account writes | Require enabled network capability plus desktop approval of destination, account and exact outgoing payload. Local-only mode denies remote traffic. |
| Internal persistence | User-selected retention settings govern application-owned state. Expose no generic database writer to models. |

```mermaid
sequenceDiagram
    participant A as Agent
    participant R as Registry
    participant P as Policy
    participant D as Desktop
    participant H as Handler
    A->>R: Propose tool and arguments
    R->>P: Validate normalized request and scope
    P->>D: Request exact action approval when required
    D-->>P: Approve once or deny
    R->>P: Recheck policy and consume grant
    P-->>R: Dispatch permitted or denied
    opt Dispatch permitted
        R->>H: Execute bound action
        H-->>R: Observed result or error
    end
```

Bind each one-use approval to principal, session, task step, tool version, canonical argument digest, effective target, preconditions and expiry. Keep the pending payload immutable. Revalidate immediately before dispatch and atomically consume the grant with the execution claim. Edits, restarts, target changes and revoked permissions invalidate pending grants. Voice and API clients cannot self-approve. Fail closed on validation, policy or audit-storage failure.

## Containment

- Run as standard user. Use restricted handlers with file roots, validated extensions where relevant and bounded sizes. Reject traversal, alternate streams, device paths and unapproved network paths. Resolve Windows junctions and validate final handles and file identity across approval and use. Prefer atomic replacement and reversible deletion.
- Use known executable paths and structured argument vectors with shell interpretation disabled. Validate each supported command's arguments. Exclude general interpreters and arbitrary scripts from autonomous plans. Bound runtime and output and terminate child processes on cancellation.
- Isolate browser profiles. Treat navigation, redirects, downloads, uploads and form submissions according to their actual effects. Disallow silent use of a logged-in personal browser. Reject unapproved hosts and private-network targets in remote connectors.
- Centralize outgoing requests. Local-only permits explicitly configured loopback inference and disables remote integrations, discovery, cloud models and model pulls. Provision assets separately. Configure Ollama local-only, restrict eligible models to installed local weights, and verify child-runtime egress with outbound access denied. [Ollama local FAQ](https://docs.ollama.com/faq)
- Keep optional FastAPI disabled initially. When enabled, bind loopback only, require a per-install credential, validate Host and Origin, and apply request size and rate limits. Keep secrets and OAuth refresh tokens in Windows Credential Manager with least-privilege account scopes.
- Use profile ACLs, device encryption where available and short retention. Redact tokens, headers and private content from logs. Keep audit identifiers, action category, approval decision and outcome. Local audit history supports diagnosis and has the same trust boundary as the Windows account.

## Verification gates

Exercise denial, expiry, replay, request mutation, scope escape, untrusted document instructions, revoked OAuth, redaction and locked-session approval. Simulate loss of connectivity immediately after a send. Verify uncertain delivery stays visible and automatic retry cannot duplicate it. Inspect network traffic in local-only mode with every optional adapter installed.
