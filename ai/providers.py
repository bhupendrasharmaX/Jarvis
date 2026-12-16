"""Text generation contracts. No provider has access to tools or conversation storage."""

import json
from collections.abc import Generator, Sequence
from dataclasses import asdict, dataclass
from typing import Literal, Protocol

import httpx


class AIError(RuntimeError):
    """Safe user-facing diagnostic."""


@dataclass(frozen=True)
class Message:
    role: Literal["system", "user", "assistant"]
    content: str


class Provider(Protocol):
    def stream(self, model: str, messages: Sequence[Message], limit: int) -> Generator[str]: ...


class Ollama:
    def __init__(self, client: httpx.Client) -> None:
        self.client = client

    def models(self) -> list[str]:
        try:
            response = self.client.get("/api/tags")
            response.raise_for_status()
            return [
                item["name"]
                for item in response.json()["models"]
                if item.get("details", {}).get("format") == "gguf"
                and not item.get("remote_model")
                and not item.get("remote_host")
                and isinstance(item["name"], str)
            ]
        except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
            raise AIError("Local model discovery failed. Check Ollama and its port.") from None

    def _require_local(self, model: str) -> None:
        details = self.client.post("/api/show", json={"model": model})
        details.raise_for_status()
        info = details.json()
        if (
            info.get("remote_model")
            or info.get("remote_host")
            or info.get("details", {}).get("format") != "gguf"
            or "completion" not in info.get("capabilities", [])
        ):
            raise AIError("Model requires local GGUF weights and chat capability.")

    def choose(self, model: str, system: str, prompt: str, limit: int = 200) -> str:
        """One short, deterministic JSON reply. Used only to suggest a command."""
        try:
            self._require_local(model)
            response = self.client.post(
                "/api/chat",
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system},
                        {"role": "user", "content": prompt},
                    ],
                    "stream": False,
                    "format": "json",
                    "options": {"num_predict": limit, "temperature": 0},
                },
            )
            response.raise_for_status()
            content = response.json()["message"]["content"]
            if not isinstance(content, str):
                raise AIError("Invalid Ollama response.")
            return content
        except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
            raise AIError("Ollama request failed. Check the model and connection.") from None

    def stream(self, model: str, messages: Sequence[Message], limit: int) -> Generator[str]:
        try:
            self._require_local(model)
            payload = {
                "model": model,
                "messages": [asdict(m) for m in messages],
                "stream": True,
                "options": {"num_predict": limit},
            }
            with self.client.stream("POST", "/api/chat", json=payload) as response:
                response.raise_for_status()
                for line in response.iter_lines():
                    if not line:
                        continue
                    part = json.loads(line)
                    if "error" in part:
                        raise AIError("Ollama reported a generation error.")
                    content = part["message"]["content"]
                    if not isinstance(content, str):
                        raise AIError("Invalid Ollama response.")
                    if content:
                        yield content
                    if part["done"] is True:
                        return
        except (httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError):
            raise AIError("Ollama request failed. Check the model and connection.") from None
        raise AIError("Ollama stream interrupted.")


class OpenAIProvider:
    def __init__(self, key: str) -> None:
        self._key = key

    def stream(self, model: str, messages: Sequence[Message], limit: int) -> Generator[str]:
        try:
            from openai import OpenAI
        except ImportError:
            raise AIError("Install the optional cloud SDK.") from None
        try:
            with OpenAI(
                api_key=self._key,
                base_url="https://api.openai.com/v1",
                http_client=httpx.Client(trust_env=False, follow_redirects=False),
                max_retries=0,
                timeout=60,
            ) as client:
                with client.chat.completions.create(
                    model=model,
                    messages=[asdict(m) for m in messages],
                    max_completion_tokens=limit,
                    stream=True,
                    store=False,
                ) as stream:
                    for chunk in stream:
                        if not chunk.choices:
                            continue
                        choice = chunk.choices[0]
                        if choice.delta.content:
                            yield choice.delta.content
                        if choice.finish_reason in ("stop", "length"):
                            return
                        if choice.finish_reason is not None:
                            break
        except Exception:
            # SDK exceptions may carry headers, request bodies and remote error text.
            raise AIError("Cloud request failed. Check model access and credentials.") from None
        raise AIError("Cloud response incomplete.")
