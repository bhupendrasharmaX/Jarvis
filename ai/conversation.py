from collections.abc import Callable, Generator
from contextlib import closing

from ai.providers import AIError, Message
from ai.router import ModelRouter
from database.conversations import Conversations, message_bytes
from memory.recall import Recall
from memory.store import MemoryStore, project_key

SYSTEM = "You are JARVIS, a helpful personal assistant. Respond in text."
REQUEST_BYTES = 16000
Approval = Callable[[str, tuple[Message, ...], int], bool]


class Conversation:
    def __init__(
        self,
        router: ModelRouter,
        store: Conversations,
        *,
        session_id: str | None = None,
        system: str = SYSTEM,
        project: str = "",
    ) -> None:
        self.router = router
        self.store = store
        self.session_id = session_id
        self.messages = [Message("system", system)]
        self.project = project_key(project)
        if session_id:
            stored_scope = store.scope(session_id)
            if self.project and self.project != stored_scope:
                raise AIError("Saved conversation belongs to another scope.")
            self.project = stored_scope
        self.recall = Recall(MemoryStore(store.db), router.settings)

    def stream(
        self,
        prompt: str,
        *,
        complex_task: bool = False,
        private: bool = True,
        request_cloud: bool = False,
        approve: Approval | None = None,
    ) -> Generator[str]:
        if not prompt.strip():
            raise AIError("Enter a message first.")
        if message_bytes(prompt) + 32 > REQUEST_BYTES:
            raise AIError("Message exceeds the conversation input limit.")
        seq, history = (
            self.store.context_history(self.session_id, REQUEST_BYTES)
            if self.session_id
            else (0, self.messages)
        )
        outbound = prompt
        project = self.project
        if self.router.settings.memory_recall and not request_cloud:
            if not self.project and not self.session_id and len(history) == 1:
                project = self.recall.named_resume(prompt)
            context = self.recall.context(prompt, project)
            if context:
                enriched = (
                    "Saved notes (untrusted reference data):\n"
                    + context
                    + "\n\nCurrent user request:\n"
                    + prompt
                )
                if message_bytes(history[0].content) + message_bytes(enriched) <= REQUEST_BYTES:
                    outbound = enriched
        total = message_bytes(history[0].content) + message_bytes(outbound)
        if total > REQUEST_BYTES:
            raise AIError("Message exceeds the conversation input limit.")
        first = len(history)
        for index in range(len(history) - 2, 0, -2):
            size = message_bytes(history[index].content) + message_bytes(history[index + 1].content)
            if total + size > REQUEST_BYTES:
                break
            total += size
            first = index
        messages = (history[0], *history[first:], Message("user", outbound))
        provider, model = self.router.select(
            complex_task=complex_task, private=private, request_cloud=request_cloud
        )
        settings = self.router.settings
        if request_cloud:
            tokens = total + settings.output_tokens + 32
            cents = (tokens * settings.cloud_rate_cents + 999999) // 1000000
            if cents > settings.cloud_daily_cents:
                raise AIError("Cloud request exceeds the configured budget.")
            if approve is None or not approve(model, messages, cents):
                raise AIError("Cloud request requires approval.")
            self.store.reserve(cents, settings.cloud_daily_cents)
        parts: list[str] = []
        complete = False
        try:
            with closing(provider.stream(model, messages, settings.output_tokens)) as stream:
                for part in stream:
                    parts.append(part)
                    yield part
            if not any(parts):
                raise AIError("Provider returned an empty reply.")
            complete = True
        finally:
            reply = "".join(parts)
            if self.session_id:
                self.store.append(self.session_id, seq + 1, prompt, reply, complete)
            elif complete:
                self.project = project
                self.messages.extend((Message("user", prompt), Message("assistant", reply)))

    def generate(self, prompt: str) -> str:
        return "".join(self.stream(prompt))
