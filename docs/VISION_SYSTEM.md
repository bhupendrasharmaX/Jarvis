# Visual intelligence

Open **Visual Intelligence** in JARVIS Desktop. Choose **Capture screen once**, select a PNG or JPEG with **Open image**, or select a device index and capture one camera frame. The preview is the image used for subsequent questions. **Clear image and result** discards the current preview and answer.

## Explain a screen error

1. In AI Conversation, enter “Jarvis, explain the error on my screen.” JARVIS opens the vision page and asks to capture the display containing its window.
2. Approve the one-shot capture and switch to the error window during the three-second delay. The capture indicator shows when the screen grab is armed. To use an existing preview instead, select **Explain an error (local OCR)** on the vision page.
3. JARVIS extracts visible text locally, identifies recognizable messages, and suggests a check based on the evidence. For example, an access-denied message prompts a check of the account and its access to the resource. Use **Extract screen text** to inspect the OCR result, or ask a local vision model for help interpreting surrounding details.

## Local setup

Install the desktop and vision extras in the project environment:

```powershell
.\.venv\Scripts\python -m pip install -e ".[desktop,vision]"
```

Pillow validates and normalizes images. The desktop also supports opening images, screenshot preview and OCR using its existing Qt image decoder when Pillow is unavailable. OpenCV opens the selected camera only after approval, reads one frame and releases the device. Camera indices range from 0 to 31 and depend on the Windows device configuration. Windows camera privacy settings must allow desktop apps to use the device. No device probing is required to select an index.

OCR uses an installed Tesseract executable with English language data. On Windows, when Tesseract is absent, JARVIS uses Windows Runtime OCR with an installed user language pack. Both paths receive pixels in memory through a pipe and have a 20-second timeout. For Tesseract, use its standard Program Files installation or put its installation directory on PATH. If an installed Tesseract fails, JARVIS reports the error so you can check its language data.

For open-ended image questions, provision a vision-capable local Ollama model and set its installed tag under **Settings → Local Ollama vision model** or `JARVIS_VISION_LOCAL_MODEL`. The initial tag is `llava:latest`. The adapter verifies local GGUF metadata and vision and chat capabilities before sending the image to the configured loopback Ollama port. OCR and rule-based explanations work independently of Ollama.

## What leaves the machine

Opening, previewing or capturing an image does not send it to a provider. Local-only mode is enabled by default. Screenshots, images, OCR text, questions and answers are not automatically written to files, conversations, task history or persistent memory. The orchestrator keeps a single current frame in memory. The normalized PNG contains visible pixels, with orientation applied, transparent areas composited on white and source metadata removed. Image limits are 16 MiB, 8,192 pixels per edge and 16,777,216 pixels total.

Cloud analysis requires cloud access enabled, local-only mode disabled, OpenAI credentials, an image-capable **OpenAI vision model**, and a configured daily budget and rate. Choose **Ask OpenAI** and review the image, question, model and budget reservation. Approval covers that single submission. Declining, clearing or replacing the reviewed frame prevents a new dispatch with that approval. Stopping an already dispatched request cannot retract the image.

The adapter sends one normalized PNG with low image detail, the question, and fixed instructions to OpenAI with `store=false`. There is no automatic cloud fallback. The estimate uses the configured upper rate, the output limit, question bytes and an image allowance of 10,000 tokens. Increase `JARVIS_VISION_IMAGE_TOKEN_ALLOWANCE` if your model requires a larger allowance. A reservation uses the existing daily conversation budget and represents an estimate rather than a provider receipt.

## Verification

The test suite uses generated PNG/JPEG images, simulated camera frames, mocked provider transports and offscreen Qt. To exercise the installed Windows OCR engine with a generated error message, run:

```powershell
$env:JARVIS_TEST_WINDOWS_OCR = "1"
python -m pytest -q tests/test_vision_session.py
```
