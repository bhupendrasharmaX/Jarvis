from collections.abc import Callable
from contextlib import closing
from threading import Event, Thread

from agents.commands import is_yes
from ai.conversation import Conversation
from ai.providers import AIError
from voice.audio import Microphone, VoiceError
from voice.recognition import Recognizer
from voice.synthesis import Speaker


class VoiceSession:
    """Commands are serialized by the CLI thread. Audio and inference run on one worker."""

    def __init__(
        self,
        mic: Microphone,
        asr: Recognizer,
        speaker: Speaker,
        conversation: Conversation,
        seconds: int,
        display: Callable[[str], None],
        commands: Callable[[str], str | None] | None = None,
    ) -> None:
        self.mic = mic
        self.asr = asr
        self.speaker = speaker
        self.conversation = conversation
        self.seconds = seconds
        self.display = display
        self.commands = commands
        self.cancel = Event()
        self.finish = Event()
        self.worker: Thread | None = None
        self.state = "Idle (microphone OFF)"

    def status(self, state: str) -> None:
        self.state = state
        self.display(state)

    def start(self, detector_factory: Callable[[], Callable[[bytes], bool]] | None = None) -> None:
        if not self.mic.enabled:
            raise VoiceError("Microphone access disabled.")
        if self.worker and self.worker.is_alive():
            raise VoiceError("Voice turn already active.")
        self.cancel.clear()
        self.finish.clear()
        self.worker = Thread(target=self._turn, args=(detector_factory,), name="jarvis-voice")
        self.worker.start()

    def _turn(self, detector_factory: Callable[[], Callable[[bytes], bool]] | None) -> None:
        try:
            trigger = detector_factory() if detector_factory else None
            pcm = self.mic.capture(self.finish, self.cancel, self.seconds, self.status, trigger)
            if not pcm or self.cancel.is_set():
                return
            self.status("Transcribing (microphone OFF)")
            transcript, language = self.asr.transcribe(pcm)
            del pcm
            if self.cancel.is_set():
                return
            self.display("You: " + transcript)
            if self.commands:
                self.status("Checking for a command (microphone OFF)")
                answer = self.commands(transcript)
                if answer is not None:
                    if self.cancel.is_set():
                        return
                    self.display("JARVIS: " + answer)
                    self.status("Speaking (microphone OFF)")
                    self.speaker.speak(answer, "en", self.cancel)
                    return
            self.status("Generating (microphone OFF)")
            parts = []
            with closing(self.conversation.stream(transcript)) as stream:
                for part in stream:
                    if self.cancel.is_set():
                        return
                    parts.append(part)
            if self.cancel.is_set():
                return
            reply = "".join(parts)
            self.display("JARVIS: " + reply)
            self.status("Speaking (microphone OFF)")
            self.speaker.speak(reply, language, self.cancel)
        except (AIError, VoiceError) as error:
            self.display(str(error))
        except Exception as error:
            self.display(
                f"{self.state}: {type(error).__name__}. Check voice packages, "
                "model files and device availability."
            )
        finally:
            self.status("Idle (microphone OFF)")

    def confirm(self, prompt: str, seconds: int = 4) -> bool:
        """Ask a yes/no question aloud and listen briefly for the answer."""
        self.display("JARVIS: " + prompt + " (say yes or no)")
        self.status("Speaking (microphone OFF)")
        self.speaker.speak(prompt, "en", self.cancel)
        if self.cancel.is_set():
            return False
        pcm = self.mic.capture(Event(), self.cancel, seconds, self.status)
        if not pcm or self.cancel.is_set():
            return False
        self.status("Transcribing (microphone OFF)")
        answer, _ = self.asr.transcribe(pcm)
        self.display("You: " + answer)
        return is_yes(answer)

    def close(self) -> None:
        self.cancel.set()
        if self.worker:
            self.worker.join()
