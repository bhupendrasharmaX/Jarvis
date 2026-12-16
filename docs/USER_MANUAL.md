# JARVIS user manual

| Task | Desktop location or command |
|---|---|
| Start a conversation | **AI Conversation**. Select an installed model in **AI Model Management**. |
| Read or forget saved conversations | **Memory Management**. Saving a conversation is an explicit action. |
| Dictate or hear a reply | **Voice Control**. Configure the local voice assets and enable the microphone first. |
| Review automated actions | **Active Tasks** to request an action and **Task History** to inspect its outcome. |
| Set reminders or connect a service | **Integrations**. Approve sensitive actions in the preview. |
| Analyze a screenshot or image | **Visual Intelligence**. Review the captured image before sharing it. |
| Watch performance | **System Monitoring** shows host CPU and memory plus JARVIS CPU and resident memory. |
| Check the build and provider status | **Settings** shows the version. The dashboard shows provider status. Use the diagnostic commands for details. |

## Local-only and provider checks

Local-only mode is the default. Turn it on in **Settings** for persistent desktop use or launch `JARVIS.exe --offline` to enforce it for one session. Local AI uses loopback Ollama and installed model weights. Local-only mode blocks cloud requests and remote integrations even if their service switches are enabled.

Run `jarvis-cli.exe --validate` to check settings and dependencies without provider calls. Run `jarvis-cli.exe --diagnostics` to include installed Ollama model availability. For an explicitly authorized OpenAI check, run `jarvis-cli.exe --diagnostics --check-cloud` with cloud access enabled and configured. This sends the configured credential to OpenAI's model-list endpoint. It sends no chat content and tests model visibility. Cloud generation still requires its own approval and budget configuration.

## Backup and restore

Close JARVIS before maintenance. In PowerShell, run these commands from the package directory. Choose a destination outside the active profile for backups.

```powershell
.\jarvis-cli.exe --backup "D:\Backups\jarvis-2026-12-11.sqlite3"
.\jarvis-cli.exe --restore "D:\Backups\jarvis-2026-12-11.sqlite3" --yes
```

Restore validates the snapshot and keeps a safety copy under the profile's `backups` directory. If the active database is corrupt, restore preserves the original files in that directory before replacing them. A database snapshot includes saved chats, schedules and desktop preferences. Keep it private. Back up external model assets and your profile's configuration separately. Windows-protected OAuth grants can require reconnection after a restore to another Windows account or machine.

Use the window close button to stop the desktop. A running action may need time to reach its next cancellation point. On the next launch after a crash, JARVIS checks the database and marks unfinished agent tasks as interrupted. Review **Task History** and the external service when a write may have been dispatched.
