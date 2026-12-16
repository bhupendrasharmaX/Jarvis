# Troubleshoot JARVIS

| Symptom | Check |
|---|---|
| App fails to open | Keep the extracted executables and runtime folder together. Run `jarvis-cli.exe --check` and then `--validate --offline`. Check the profile logs for the incident ID shown. |
| Profile in use | Close other JARVIS sessions that use the same profile, then retry. Windows releases the profile lock when the process exits. |
| Local AI unavailable | Start Ollama, confirm its configured local port and run `--diagnostics --offline`. A missing-model result means the selected model was absent from the approved local model list. |
| Cloud disabled | Check the saved local-only setting, the launch flags and the cloud service toggle. Use `--diagnostics --check-cloud` only when you intend to contact OpenAI. |
| Optional feature unavailable | Read the relevant dependency group from `--validate` and the package manifest. Provision the optional runtime and expected model assets through a complete release or source installation. |
| Restore failed | Confirm JARVIS is closed and use a snapshot created by `--backup`. Verify free space, access rights and the profile logs. Preserve the current database and any safety copy. |
| Slow shutdown | Wait for the current network or device call to reach cancellation. A forced close can leave external writes in an uncertain state. |
| Windows sign-in did not start JARVIS | Check `--startup status` from the intended installation and review Windows Startup Apps. Re-enable explicitly after moving a portable folder. |

Local logs are in `%LOCALAPPDATA%\JARVIS\logs`, or under the custom profile. JARVIS writes JSON Lines to `jarvis.log` and retains three rotated files of approximately 1 MB each. Use the timestamp, event and incident ID when reporting a problem. Reports stay local unless you choose to share them. Review any attachments for personal information before sharing.
