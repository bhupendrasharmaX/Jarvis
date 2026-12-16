# Desktop integrations and scheduling

In **Integrations**, choose a tool and click **Open integration tool**. JARVIS opens the **Single tool** tab in **Active Tasks** with the tool selected. Edit its JSON arguments, click **Request tool**, and review the request when prompted. Results appear in the same tab.

## Remote services

In **Settings**, clear **Enforce local-only mode** and enable the service you want. Each remote request requires approval. JARVIS checks the service setting again before dispatch. Local-only mode blocks remote requests and leaves local documents and schedules available.

Set the relevant credentials in the environment that launches JARVIS. Keep client secrets out of project files.

| Service | Process environment | `accounts.connect` capability | Available actions |
|---|---|---|---|
| GitHub | `JARVIS_GITHUB_CLIENT_ID`, `JARVIS_GITHUB_CLIENT_SECRET` | `github` | Read repositories, issues, pull requests, commits and branches with the public-access grant. |
| Google Calendar | `JARVIS_GOOGLE_CLIENT_ID`, `JARVIS_GOOGLE_CLIENT_SECRET` | `calendar.read`, `calendar.write` | List upcoming events on the primary calendar or create an event there. |
| Gmail | `JARVIS_GOOGLE_CLIENT_ID`, `JARVIS_GOOGLE_CLIENT_SECRET` | `email.read`, `email.send` | List message IDs, read selected headers, or send the reviewed recipient, subject and body. |

`accounts.connect` opens the provider's authorization page and receives the response on a temporary `127.0.0.1` callback at `/callback`. Connect the capability required by the selected tool. `accounts.status` shows local grants. `accounts.disconnect` removes a local grant. Use the provider's account settings to revoke access there. If a remote write returns an uncertain outcome, check the provider for the event or message before retrying.

Select **Enable browser integration** to use the browser tools. `browser.open` and `browser.search` launch an isolated Edge session. `browser.read` and `browser.summarize` retrieve public HTTPS page text. `browser.follow` opens a numbered link from the most recently retrieved page after approval.

For MCP, set `JARVIS_MCP_URL` to a trusted HTTPS endpoint or an HTTP endpoint on `127.0.0.1` or `::1`. Set `JARVIS_MCP_TOOLS` to a JSON object mapping each allowed tool name to `read` or `write`. Enable the MCP service and run `mcp.discover`. Then use `mcp.read` or `mcp.write` with the approved tool name and arguments. Changes to the endpoint, allowlist or tool schema require rediscovery.

## Workspace documents

Grant a folder in **Active Tasks**. Use `documents.extract` with a workspace-relative `path` or `documents.search` with a `query`. Both tools support PDF, DOCX and TXT. PDF extraction uses the text layer and requires Qt PDF from the desktop dependencies.

## Local reminders and diagnostics

Use `reminders.create` with a `message`, `due` and optional `repeat`. Use `schedules.create` with `tool` set to `system.info` or `apps.list` for a read-only diagnostic. For example, `{"message":"Review build","due":"2027-01-02T09:00:00+05:30","repeat":"once"}` creates a one-time reminder after approval.

The `due` value requires a UTC offset. `daily` and `weekly` repeat after fixed 24-hour and 7-day intervals. JARVIS checks for due schedules while the desktop is open and delivers one occurrence for each overdue schedule when the desktop resumes or reopens. Use `schedules.list` to find schedule IDs and `schedules.history` to review recent notifications and diagnostic results. `schedules.remove` deletes the selected schedule and its history after approval.
