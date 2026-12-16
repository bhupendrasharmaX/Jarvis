from functools import partial

import httpx

from agents.commands import local_suggester, question
from ai.conversation import Conversation
from ai.providers import Ollama
from ai.router import ModelRouter
from config.settings import Settings
from database.conversations import Conversations
from database.store import Database
from voice.audio import Microphone, VoiceError
from voice.recognition import Recognizer
from voice.session import VoiceSession
from voice.synthesis import Speaker
from voice.wake import wake_detector


def run_voice(settings: Settings, db: Database, *, devices: bool) -> int:
    try:
        import sounddevice as audio
    except (ImportError, OSError):
        print("Install the voice extra and check PortAudio availability.")
        return 1
    if devices:
        try:
            print(audio.query_devices())
        except audio.PortAudioError:
            print("Could not enumerate audio devices.")
            return 1
        return 0
    mic = Microphone(audio, settings.input_device, settings.microphone_enabled)
    with httpx.Client(
        base_url=f"http://127.0.0.1:{settings.ollama_port}", trust_env=False, timeout=90
    ) as client:
        local = Ollama(client)
        conversation = Conversation(ModelRouter(settings, local, None), Conversations(db))
        commands = None
        holder = {}
        if settings.commands_enabled:
            from core.orchestrator import Orchestrator

            orchestrator = Orchestrator(
                db,
                lambda tool, preview, run: holder["session"].confirm(question(tool.name, preview)),
                lambda: settings,
            )
            suggest = (
                local_suggester(local, settings.local_model)
                if settings.ai_commands and settings.local_enabled
                else None
            )

            def commands(transcript):
                return orchestrator.commands.handle(transcript, holder["session"].cancel, suggest)

        session = VoiceSession(
            mic,
            Recognizer(settings.whisper_dir, settings.voice_language),
            Speaker(
                audio, settings.output_device, {"en": settings.piper_en, "hi": settings.piper_hi}
            ),
            conversation,
            settings.utterance_seconds,
            lambda msg: print(msg, flush=True),
            commands,
        )
        holder["session"] = session
        print(
            "Microphone OFF. talk starts capture; send ends capture. stop cancels a turn. "
            "WAKE ONCE listens until Hey Jarvis or stop. mute disables access. status / quit."
        )
        try:
            while True:
                command = input().strip()
                try:
                    if command == "talk":
                        session.start()
                    elif command == "WAKE ONCE":
                        session.start(
                            partial(wake_detector, settings.wake_model, settings.wake_threshold)
                        )
                    elif command == "send":
                        session.finish.set()
                    elif command in ("stop", "mute"):
                        session.cancel.set()
                        if command == "mute":
                            mic.enabled = False
                            print("Microphone disabled for this session.")
                    elif command == "status":
                        print(session.state, "access enabled" if mic.enabled else "access disabled")
                    elif command == "quit":
                        break
                    else:
                        print("Use talk, send, WAKE ONCE, stop, mute, status or quit.")
                except VoiceError as error:
                    print(str(error))
        except EOFError:
            pass
        finally:
            session.close()
    return 0
