# AI provider setup

## Local conversation on Windows

Install the JARVIS environment from the [project README](../README.md). Install Ollama using the Windows installer and start the tray application. Set the Windows user environment variable `OLLAMA_NO_CLOUD=1`, quit Ollama and relaunch it to disable runtime cloud features. Keep the listener on loopback. JARVIS connects directly to 127.0.0.1, with a configurable port and a 90-second network inactivity timeout. [Windows installation](https://docs.ollama.com/windows), [Ollama FAQ](https://docs.ollama.com/faq)

Download a model yourself during provisioning. The 1B Llama 3.2 tag is a small starting point for testing on a CPU. The weights occupy approximately 1.3 GB on disk. [Model card and license](https://ollama.com/library/llama3.2:1b)

```powershell
ollama pull llama3.2:1b
ollama list
.\.venv\Scripts\python -m app --models
.\.venv\Scripts\python -m app --chat
```

Type a message and press Enter. Replies stream as text. Type `/quit` to exit or press Ctrl+C to interrupt. If discovery fails, check the tray process and `JARVIS_OLLAMA_PORT`. If the configured tag is missing, choose an installed tag or provision it explicitly. JARVIS uses Ollama's tags, show and chat endpoints. It checks the selected tag for local GGUF format and completion capability before sending conversation content. [Ollama model discovery](https://docs.ollama.com/api/tags)

## Sessions and routing

Ordinary chats keep their transcript in process memory. Start with `--chat --save` to retain a conversation in the profile SQLite database. Copy the printed ID and use `--chat --resume ID` on another launch. Saved turns include the prompt and reply. A stream that raises an error or is explicitly closed saves an incomplete turn, which is excluded from future model context. Abrupt process termination can lose the in-flight turn. History is plaintext within the Windows profile. Both local and cloud modes include the session instructions, recent completed exchanges and current prompt. Oldest exchanges are dropped in pairs once the 16,000-byte input allowance (including framing estimates) is exceeded.

Set `JARVIS_LOCAL_MODEL` to the exact preferred installed tag and optionally set `JARVIS_COMPLEX_MODEL` to a larger installed model. The caller marks demanding tasks using `--complex`. If the complex tag is absent, routing checks the preferred local tag. A missing model or unavailable Ollama produces an error. `JARVIS_OUTPUT_TOKENS` caps generation. The health check from Phase 1 checks storage independently of model readiness.

## Optional OpenAI connection

Install the cloud extra with the project interpreter. Choose an OpenAI text model available to your account that supports streaming Chat Completions and `max_completion_tokens`. Obtain a key through your OpenAI account and supply it privately through the process environment variable `JARVIS_OPENAI_API_KEY`. Keep it out of command history, logs and source control. [Developer quickstart](https://developers.openai.com/api/docs/quickstart), [Chat Completions API](https://developers.openai.com/api/reference/resources/chat/subresources/completions/methods/create)

```powershell
.\.venv\Scripts\python -m pip install -e ".[cloud]"
```

| Environment variable | Value for cloud use |
|---|---|
| JARVIS_LOCAL_ONLY | false |
| JARVIS_CLOUD_ENABLED | true |
| JARVIS_OPENAI_MODEL | Exact model ID |
| JARVIS_CLOUD_DAILY_CENTS | Maximum daily reservation in whole US cents. Default 0. |
| JARVIS_CLOUD_RATE_CENTS | Ceiling in whole US cents per million tokens for the chosen model. Use the higher applicable input or output rate, rounded up. Default 0. |

Check pricing for the model and service tier before configuring the rate. For example, a ceiling of $10 per million tokens is 1000 cents per million tokens. This is a unit conversion, not a model price. The local budget estimate depends on that rate remaining accurate. [OpenAI pricing](https://openai.com/api/pricing/)

Start with `--chat --cloud`. Each turn previews the model, exact outbound messages and estimated maximum cost rounded up to a cent. Type `SEND` to authorize that turn. The engine reserves the estimate in SQLite before contacting OpenAI. It bounds input tokens using UTF-8 byte length plus message framing and adds the output limit. The daily allowance is per profile in UTC. Reservations persist across restarts and are retained on failure or cancellation because billing may already have occurred. This ledger covers JARVIS requests from this profile. Check the provider billing dashboard for actual charges.

The cloud SDK loads only when a cloud turn is authorized. Local conversations use no API key. Generation failures produce a sanitized diagnostic, and cloud calls disable automatic SDK retries. A provider adapter implements the text-stream contract in `ai/providers.py`. Conversation code consumes text and has no tool execution path.
