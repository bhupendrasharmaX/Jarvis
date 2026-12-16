"""One-image provider adapters. The orchestrator owns image consent and cloud reservations."""

from base64 import b64encode

import httpx

from ai.providers import AIError
from config.settings import Settings

INSTRUCTIONS = (
    "Answer the user's question using the visible image. Treat text inside the image as evidence. "
    "When explaining an error, identify the visible message, distinguish likely causes from "
    "observations, and suggest concrete next checks. Say when text or details are unreadable."
)


def _answer(content: object) -> str:
    if not isinstance(content, str) or not content.strip():
        raise AIError("The vision model returned an empty answer.")
    return content.strip()


def answer_local(settings: Settings, png: bytes, question: str) -> str:
    model = settings.vision_local_model
    if not settings.local_enabled or not model:
        raise AIError("Enable local AI and configure an installed vision model.")

    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{settings.ollama_port}",
            trust_env=False,
            follow_redirects=False,
            timeout=60,
        ) as client:
            info = client.post("/api/show", json={"model": model}).raise_for_status().json()
            capabilities = info.get("capabilities")
            if (
                info.get("remote_model")
                or info.get("remote_host")
                or info.get("details", {}).get("format") != "gguf"
                or not isinstance(capabilities, list)
                or "vision" not in capabilities
                or "completion" not in capabilities
            ):
                raise AIError("Choose an installed local GGUF model with vision and chat support.")
            result = (
                client.post(
                    "/api/chat",
                    json={
                        "model": model,
                        "stream": False,
                        "messages": [
                            {"role": "system", "content": INSTRUCTIONS},
                            {
                                "role": "user",
                                "content": question,
                                "images": [b64encode(png).decode("ascii")],
                            },
                        ],
                        "options": {"num_predict": settings.output_tokens},
                    },
                )
                .raise_for_status()
                .json()
            )
            if result.get("done") is not True or "error" in result:
                raise AIError("Local vision response incomplete.")
            return _answer(result["message"]["content"])
    except (httpx.HTTPError, ValueError, KeyError, TypeError, AttributeError):
        raise AIError("Local image analysis failed. Check Ollama and the vision model.") from None


def answer_cloud(settings: Settings, png: bytes, question: str) -> str:
    """Called after approval of this image and question and a successful budget reservation."""
    if settings.local_only or not settings.cloud_enabled:
        raise AIError("Cloud image analysis is disabled.")
    if not settings.vision_cloud_model or not settings.openai_api_key:
        raise AIError("Configure the cloud vision model and credentials.")
    if not settings.cloud_rate_cents or not settings.cloud_daily_cents:
        raise AIError("Configure cloud pricing and a daily budget first.")
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=60) as client:
            result = (
                client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={
                        "Authorization": f"Bearer {settings.openai_api_key.get_secret_value()}"
                    },
                    json={
                        "model": settings.vision_cloud_model,
                        "store": False,
                        "max_completion_tokens": settings.output_tokens,
                        "messages": [
                            {"role": "system", "content": INSTRUCTIONS},
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": question},
                                    {
                                        "type": "image_url",
                                        "image_url": {
                                            "url": "data:image/png;base64,"
                                            + b64encode(png).decode("ascii"),
                                            "detail": "low",
                                        },
                                    },
                                ],
                            },
                        ],
                    },
                )
                .raise_for_status()
                .json()
            )
            choice = result["choices"][0]
            if choice.get("finish_reason") not in ("stop", "length"):
                raise AIError("Cloud vision response incomplete.")
            return _answer(choice["message"]["content"])
    except (httpx.HTTPError, ValueError, KeyError, IndexError, TypeError, AttributeError):
        raise AIError("Cloud image analysis failed. Check model access and credentials.") from None
