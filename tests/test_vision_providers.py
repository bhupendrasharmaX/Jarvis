import json
from base64 import b64decode
from types import SimpleNamespace

import httpx
import pytest
from pydantic import SecretStr

from ai.providers import AIError
from vision.providers import answer_cloud, answer_local

PNG = b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR4nGM48R8AApIByCgqTs8AAAAASUVORK5CYII="
)
QUESTION = "Explain the error."


@pytest.fixture
def settings():
    return SimpleNamespace(
        local_enabled=True,
        local_only=False,
        cloud_enabled=True,
        vision_local_model="local-test:latest",
        vision_cloud_model="cloud-test",
        openai_api_key=SecretStr("test-only"),
        ollama_port=12457,
        output_tokens=300,
        cloud_rate_cents=5,
        cloud_daily_cents=1,
    )


@pytest.fixture
def mock_responses(monkeypatch):
    client_type = httpx.Client

    def install(*responses):
        requests = []

        def handler(request):
            requests.append(request)
            return responses[len(requests) - 1]

        def make_client(**options):
            assert options["trust_env"] is False and options["follow_redirects"] is False
            return client_type(transport=httpx.MockTransport(handler), **options)

        monkeypatch.setattr("vision.providers.httpx.Client", make_client)
        return requests

    return install


def test_local_only_sends_pixels_after_vision_check(mock_responses, settings):
    requests = mock_responses(
        httpx.Response(
            200, json={"details": {"format": "gguf"}, "capabilities": ["vision", "completion"]}
        ),
        httpx.Response(200, json={"done": True, "message": {"content": "Local answer"}}),
    )
    assert answer_local(settings, PNG, QUESTION) == "Local answer"
    check, chat = requests
    assert str(check.url) == "http://127.0.0.1:12457/api/show"
    assert json.loads(check.content) == {"model": "local-test:latest"}
    assert str(chat.url) == "http://127.0.0.1:12457/api/chat"
    message = json.loads(chat.content)["messages"][-1]
    assert len(message["images"]) == 1 and b64decode(message["images"][0]) == PNG
    assert message["content"] == QUESTION


@pytest.mark.parametrize(
    "overrides",
    [
        {"remote_host": "private.invalid"},
        {"remote_model": "remote"},
        {"capabilities": ["completion"]},
        {"capabilities": "vision and completion"},
        {"details": {"format": "unknown"}},
    ],
)
def test_unverified_model_never_receives_image(mock_responses, settings, overrides):
    info = {"capabilities": ["vision", "completion"], "details": {"format": "gguf"}} | overrides
    requests = mock_responses(httpx.Response(200, json=info))
    with pytest.raises(AIError):
        answer_local(settings, PNG, QUESTION)
    assert len(requests) == 1 and requests[0].url.path == "/api/show"


def test_cloud_sends_reviewed_image_and_question_once(mock_responses, settings):
    requests = mock_responses(
        httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Cloud answer"}, "finish_reason": "stop"}]},
        )
    )
    assert answer_cloud(settings, PNG, QUESTION) == "Cloud answer"
    (request,) = requests
    assert str(request.url) == "https://api.openai.com/v1/chat/completions"
    body = json.loads(request.content)
    assert body["store"] is False and body["model"] == "cloud-test"
    question, image = body["messages"][-1]["content"]
    assert question == {"type": "text", "text": QUESTION}
    assert image["image_url"]["detail"] == "low"
    assert b64decode(image["image_url"]["url"].removeprefix("data:image/png;base64,")) == PNG


@pytest.mark.parametrize(
    "name,value",
    [
        ("local_only", True),
        ("cloud_enabled", False),
        ("openai_api_key", None),
        ("cloud_daily_cents", 0),
        ("vision_cloud_model", None),
    ],
)
def test_disabled_cloud_never_calls_transport(settings, mock_responses, name, value):
    setattr(settings, name, value)
    requests = mock_responses()
    with pytest.raises(AIError):
        answer_cloud(settings, PNG, QUESTION)
    assert not requests


def test_redirects_and_remote_errors_are_private(settings, mock_responses):
    requests = mock_responses(
        httpx.Response(307, headers={"Location": "https://private.invalid/"}, text="confidential")
    )
    with pytest.raises(AIError) as error:
        answer_cloud(settings, PNG, QUESTION)
    assert len(requests) == 1
    assert "confidential" not in str(error.value) and "private.invalid" not in str(error.value)
