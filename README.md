# JARVIS — Just A Rather Very Intelligent System

JARVIS is a local-first assistant for Windows 11 with a native desktop and a maintenance CLI. Startup validates settings, opens the SQLite profile and writes structured lifecycle logs. Use the one-shot health check for database readiness and the diagnostic command for provider and dependency status.

## Install and run

For Windows packages, first launch, backup, and upgrades, see the
[installation guide](docs/INSTALLATION.md), [user manual](docs/USER_MANUAL.md),
[troubleshooting guide](docs/TROUBLESHOOTING.md), and [release notes](docs/RELEASE_NOTES.md).

From the project root in PowerShell with Python 3.12 installed:

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python -m pip install -e ".[dev]"
.\.venv\Scripts\python -m app --check
.\.venv\Scripts\python -m app
```

A healthy check prints `{"healthy": true, "database": "ready"}` and exits with code 0. Invalid settings return 2. Storage or runtime failures return 1. Check profile permissions, available disk space and the configured path on failure.

## Configuration and storage

### Local laptop assistant on Windows 11

For a 16 GB laptop, start with Python 3.12, Ollama and a small local text model.
From the project virtual environment run:

```powershell
.\.venv\Scripts\python -m pip install -e ".[desktop,vision,voice]"
ollama pull llama3.2:1b
.\.venv\Scripts\python -m app --desktop
```

Set `JARVIS_LOCAL_ONLY=true` and configure your local microphone, multilingual Whisper
directory and Piper voice as described in [voice setup](docs/VOICE_SETUP.md).
In **AI Conversation**, choose **Local voice chat**. Pause after each question.
JARVIS transcribes, answers aloud and listens for the next turn. Click **Stop** at any
time or say “end voice chat” during a listening turn. With a configured Hey Jarvis wake
model, say “Hey Jarvis” during playback, then give your next request when listening resumes.
A headset helps prevent the microphone picking up the speakers.

- Say “Open Notepad” to review a Windows action. Run JARVIS as a standard Windows user.
- Say “Read my screen” for one approved screenshot and local Windows OCR.
- For “What is on my screen?”, install a small local vision model, for example
  `ollama pull gemma3:4b`, and set `JARVIS_VISION_LOCAL_MODEL=gemma3:4b`.
  The same screen questions also work as typed messages. Detailed error text can use OCR alone.

These paths use local inference without an API key. Model downloads need an initial internet
connection. Speed depends on the GPU, available VRAM and other running applications.

### Windows desktop

```powershell
.\.venv\Scripts\python -m pip install -e ".[desktop]"
.\.venv\Scripts\python -m app --desktop
```

The Home Dashboard shows measured CPU and RAM utilization, provider status, foreground activity
and microphone amplitude during consented capture. Model discovery runs on launch and on refresh.
Active Tasks and Task History cover operations from this desktop session. Memory Management
can save the current conversation, inspect saved chats and forget a selected chat after confirmation.

Settings saves desktop preferences in the local profile database. These override the corresponding
environment defaults for desktop launches. API credentials and cloud pricing use the existing
environment configuration. Each cloud turn requires approval. Voice input fills the message
composer for review before sending. Enable microphone permission and install the voice extras
and local models to use dictation, one-shot wake listening or spoken playback. Stop requests
take effect between stream chunks or audio blocks. Shutdown waits for in-flight backend calls.

Active Tasks also provides Windows automation through a typed tool registry. Grant a workspace
to use file tools and review each sensitive action before dispatch. See the
[automation catalog and security guide](docs/AUTOMATION_SECURITY.md).

Use **Active Tasks → Agent task** to prepare a weekly development report from a granted
workspace or inspect system status. The [agent engine guide](docs/AGENT_ENGINE.md)
covers evidence sources, verified saves, approvals, cancellation and task history.

Open **Memory Management → Memories** to review and save preferences, project notes, summaries
and document excerpts. Use `--chat --project ForgePilot` for project-scoped terminal conversations.
The [memory guide](docs/MEMORY_SYSTEM.md) covers retention, corrections, deletion, and local
semantic search.

Open **Visual Intelligence** to review one screenshot, camera frame, or PNG/JPEG, extract
text locally, explain an error, or ask a vision model about the image. See the
[visual intelligence guide](docs/VISION_SYSTEM.md) for setup and image-sharing controls.

Open **Integrations** to connect GitHub, Google Calendar or Gmail, browse public pages, extract
workspace documents, or set local reminders. See the [integrations guide](docs/INTEGRATIONS.md)
for setup, approvals, and diagnostic schedules.

Use “call Mom” to look up a contact, or “SMS +15550102030: See you soon” to draft a message.
Review the number or message on the phone and press Call or Send yourself.

Connect an Android phone over USB or Wi-Fi to open apps, press buttons, tap, type, take
screenshots and read notifications from **Active Tasks → Single tool** (`phone.*` tools).
Every action that changes the phone asks for approval first. See the
[phone setup guide](docs/PHONE_SETUP.md).

Type or say commands such as "open WhatsApp on my phone", "phone volume up" or
"phone pe whatsapp kholo" in desktop chat, terminal chat or voice. JARVIS asks before acting
and answers anything else as ordinary conversation. See [chat and voice commands](docs/COMMANDS.md).

Phase 3 adds an opt-in local voice CLI. See [voice setup and controls](docs/VOICE_SETUP.md)
for microphone selection, English and Hindi model provisioning, and the real-device check.

For Phase 2 text conversations, model discovery, optional saved history and cloud setup,
see the [AI provider setup guide](docs/AI_PROVIDER_SETUP.md).

Defaults use `%LOCALAPPDATA%\JARVIS` on Windows. Set `JARVIS_PROFILE_DIR` to change the profile. SQLite uses `data/jarvis.sqlite3` beneath it. Rotating UTF-8 JSON Lines logs use `logs/jarvis.log`. Set `JARVIS_LOG_LEVEL` to DEBUG, INFO, WARNING or ERROR. Copy `.env.example` to `.env` for private local settings. Environment variables override the working directory's dotenv file, which overrides defaults. Use an absolute profile path for consistent storage across launch directories.

## Development

```powershell
.\.venv\Scripts\python -m pytest
.\.venv\Scripts\python -m ruff check .
.\.venv\Scripts\python -m ruff format --check .
```

The CLI in `app` wires settings, logging, lifecycle and database services together. `database.store.Database.session()` opens a transaction, commits on success, rolls back on error and closes the session. The caller owns session scope and must finish it before shutdown. Health checks query the live database. Feature directories reserve the package layout for later phases. The current process uses only local storage. See the [architecture](docs/ARCHITECTURE.md) and [roadmap](docs/ROADMAP.md).
