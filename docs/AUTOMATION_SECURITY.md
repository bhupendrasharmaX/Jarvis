# Windows automation

Open **Active Tasks** in JARVIS Desktop. Select a tool, enter its JSON arguments, then choose **Request tool**. **Grant workspace access** selects one existing folder for the current desktop session. **Revoke workspace access** clears the grant. Start JARVIS as a standard user. Refresh the desktop installation with `.\.venv\Scripts\python -m pip install -e ".[desktop]"` to install the Windows bindings.

For example, select `files.create` with `{"path":"notes.txt","content":"Review Friday's build."}`. The desktop approval includes the resolved destination and text in **Show Details**. After approving, use `files.read` with `{"path":"notes.txt"}` to inspect the actual result.

## Authority and implemented tools

| Permission | Tools and scope |
|---|---|
| SAFE | `system.info` returns OS and architecture. `process.list` returns up to 512 process IDs and names. `apps.list` discovers supported executables. `apps.activity` reports application launches and observed exit codes for this session. |
| SAFE within a granted workspace | `files.list`, `files.search`, `files.read`. Search matches literal substrings of names. Use `{"path":"root"}` to list the grant root. |
| APPROVAL REQUIRED | `files.mkdir`, `files.create`, `files.edit`, `files.delete`. A deletion permanently removes one approved document. Edits and deletions preview the existing text. |
| APPROVAL REQUIRED | `apps.launch` starts Notepad or Paint if its system executable exists. `windows.manage` requests minimize or restore for a visible window belonging to a still-running launch from this session. Some packaged apps hand off to a different process, which falls outside that scope. |
| APPROVAL REQUIRED | `clipboard.read` previews its access scope and checks the clipboard sequence number after approval. It displays Unicode text locally, capped at 4096 characters. `terminal.run` accepts exactly `{"command":"hostname"}` or `{"command":"identity"}`. |
| RESTRICTED | Unknown operations and restricted registrations are denied. The catalog has no general shell, elevation, credential-store, system destruction or security-control handler. Software installation, settings changes and external communication require separate reviewed handlers and approvals before they could be offered. |

## Dispatch and execution

The [agent engine](AGENT_ENGINE.md) adds registered report sources for approved local Git activity and scoped project checkboxes. Its optional clipboard output previews the report and requires approval for the replacement.

The desktop orchestrator accepts text conversations and structured tool requests through separate entry points. The conversation stream emits display text. Only an explicit tool submission reaches the registry. Clipboard results, process data and file contents stay in the local tool result pane. There is no automatic model-to-terminal path.

Each registration supplies a description, strict frozen Pydantic input schema, permission, preparation/validation handler, executable action and deadline. Extra fields such as `approved` fail validation. The registry owns the approval callback. The desktop renders a one-use decision for the exact prepared action, with denial as the default. A second submission prompts again. Approvals and workspace grants expire with the session.

Requests have a 60-second deadline including review time. Expiry, cancellation or scope revocation during review prevents dispatch. Search and process iteration check their deadlines between entries. Terminal commands run as absolute executables from the Windows system directory, with fixed argument vectors, shell interpretation disabled and a trusted working directory. Cancellation kills and waits for the command process. Short native calls finish at an OS boundary. Cancellation after a file change or application launch does not undo it. Application activity tracks only launches through this registry and does not capture keystrokes or window contents.

## File boundary

Choose a dedicated local NTFS directory containing documents you intend to share. Selecting it grants read access to eligible content throughout that tree. Drive roots, the profile root, Windows and application-data directories are excluded. File tools accept relative component names. They reject parent traversal, drive prefixes, UNC/device paths, alternate data streams, reserved names, dotted hidden components and short-name aliases. The root's volume and file ID bind the grant to the selected directory.

During execution the handler holds native handles along the path and checks the final handle paths and reparse flags. Document handles exclude multiple hard links and remain pinned across approval and use. Creation requires a new target, including when another writer creates a file during review. Reading, editing and deletion are limited to UTF-8 TXT, Markdown and CSV documents of at most 32 KiB. Directory search examines at most 4096 entries up to eight levels and returns at most 200 matches. Existing open handles or ACL restrictions may cause the operation to fail closed.

Edits write through the reviewed handle and attempt restoration on a write error. A power loss during an in-place edit can leave partial contents. File deletion is permanent. Local administrators and hostile code already running in the trusted JARVIS process exceed this boundary.

## Audit and recovery

Open **Task History** to see the 100 most recent automation events across desktop sessions, newest first. Select **Refresh automation audit** to reload them. Each row includes a UTC timestamp and request ID so you can follow one request from review to completion.

SQLite table `tool_audit` stores the request UUID, catalog tool name, UTC time and event. Events distinguish validation failure, denial, approval, cancellation, expiry, dispatch and completion. Records omit paths, document text, clipboard text, command output and credentials. The registry commits its dispatch record before invoking the action. If that write fails, execution stops. A dispatch without a final receipt has an uncertain outcome after a crash. Inspect the target before resubmitting. The audit is local diagnostic history, accessible to the Windows account that owns the profile.
