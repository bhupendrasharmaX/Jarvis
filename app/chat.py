import json
import sys
from contextlib import closing
from dataclasses import asdict
from threading import Event

import httpx

from agents.commands import local_suggester
from ai.conversation import SYSTEM, Conversation
from ai.providers import AIError, Message, Ollama, OpenAIProvider
from ai.router import ModelRouter
from config.settings import Settings
from database.conversations import Conversations
from database.store import Database


def confirm_cloud(model: str, messages: tuple[Message, ...], cents: int) -> bool:
    print(
        json.dumps(
            {
                "provider": "OpenAI",
                "model": model,
                "messages": [asdict(m) for m in messages],
                "reservation_us_cents": cents,
            },
            indent=2,
        )
    )
    return input("Send this request to OpenAI? Type SEND to approve: ") == "SEND"


def confirm_tool(tool, preview, run) -> bool:
    print(f"JARVIS wants to run {tool.name}: {tool.description}")
    if preview:
        print(json.dumps(preview, indent=2, ensure_ascii=False))
    return input("Allow? [y/N] ").strip().casefold() in {"y", "yes", "haan", "ha"}


def command_runner(settings: Settings, db: Database, local: Ollama):
    """Return a function that runs a typed command, or None when commands are off."""
    if not settings.commands_enabled:
        return None
    from core.orchestrator import Orchestrator

    orchestrator = Orchestrator(db, confirm_tool, lambda: settings)
    suggest = (
        local_suggester(local, settings.local_model)
        if settings.ai_commands and settings.local_enabled
        else None
    )
    return lambda prompt: orchestrator.commands.handle(prompt, Event(), suggest)


def run_chat(
    settings: Settings,
    db: Database,
    *,
    models: bool,
    save: bool,
    resume: str | None,
    cloud: bool,
    complex_task: bool,
    project: str = "",
) -> int:
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{settings.ollama_port}", trust_env=False, timeout=90
        ) as client:
            local = Ollama(client)
            if models:
                if not settings.local_enabled:
                    raise AIError("Local AI is disabled.")
                print(json.dumps(local.models()))
                return 0
            key = settings.openai_api_key
            remote = OpenAIProvider(key.get_secret_value()) if cloud and key else None
            router = ModelRouter(settings, local, remote)
            store = Conversations(db)
            identifier = store.create(SYSTEM, project) if save else resume
            if identifier:
                store.history(identifier)
                print("Conversation", identifier)
            conversation = Conversation(router, store, session_id=identifier, project=project)
            command = command_runner(settings, db, local)
            while True:
                prompt = input("You (/quit to exit)> ")
                if prompt == "/quit":
                    return 0
                answer = command(prompt) if command else None
                if answer is not None:
                    print(answer)
                    continue
                with closing(
                    conversation.stream(
                        prompt,
                        complex_task=complex_task,
                        request_cloud=cloud,
                        private=not cloud,
                        approve=confirm_cloud,
                    )
                ) as stream:
                    for delta in stream:
                        print(delta, end="", flush=True)
                print()
    except EOFError:
        return 0
    except AIError as error:
        print(str(error), file=sys.stderr)
        return 1
