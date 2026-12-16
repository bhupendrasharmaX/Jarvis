# Voice on Windows 11

The voice CLI runs one local conversation per launch. It keeps audio in memory, prints the transcript and response on the terminal, and sends text to the existing loopback Ollama provider. The microphone defaults to disabled. Starting the CLI or listing devices does not start recording.

## Provision the environment

Use the project's Python 3.12 environment. Set up a working local model using the [AI provider guide](AI_PROVIDER_SETUP.md). Check a typed reply before testing the microphone.

```powershell
.\.venv\Scripts\python -m pip install -e ".[voice,wake]"
.\.venv\Scripts\python -m app --audio-devices
```

1. Download a complete **multilingual** CTranslate2 Whisper model directory, for example `Systran/faster-whisper-small`. Include the tokenizer and preprocessing files along with the weights. Use a multilingual model for Hindi and English. The recognizer loads the local directory on its first turn and runs CPU int8 inference. [faster-whisper](https://github.com/SYSTRAN/faster-whisper)
2. Install local Piper voice files for each language you want to hear. Each voice requires its ONNX file and adjacent matching `.onnx.json` configuration. For example, run `python -m piper.download_voices en_US-lessac-medium` with the virtual environment's Python in your chosen model directory. Select a Hindi voice from the voice catalog and check its model card. [Piper Python API](https://github.com/OHF-Voice/piper1-gpl/blob/main/docs/API_PYTHON.md), [Piper voices](https://huggingface.co/rhasspy/piper-voices/tree/main/hi)
3. For wake mode, provision openWakeWord's feature models and Hey Jarvis model once with `python -c "from openwakeword.utils import download_models; download_models()"` in the virtual environment. Set the wake model path to the installed `openwakeword/resources/models/hey_jarvis_v0.1.onnx`. Check the license of each downloaded model. Push-to-talk only requires the voice extra. [openWakeWord](https://github.com/dscripka/openWakeWord)
4. Enable Windows microphone access for desktop apps. Select a device supporting mono 16 kHz input. The audio device listing shows input and output channel counts and device IDs. Leave the device settings unset to use Windows defaults.

Example private project `.env` entries, using paths to your installed files:

```dotenv
JARVIS_MICROPHONE_ENABLED=true
JARVIS_WHISPER_DIR='D:\models\faster-whisper-small'
JARVIS_PIPER_EN='D:\models\voices\en_US-lessac-medium.onnx'
JARVIS_PIPER_HI='D:\models\voices\hi_IN-pratham-medium.onnx'
JARVIS_VOICE_LANGUAGE=auto
# JARVIS_INPUT_DEVICE=1
# JARVIS_OUTPUT_DEVICE=4
# JARVIS_WAKE_MODEL='D:\models\hey_jarvis_v0.1.onnx'
JARVIS_WAKE_THRESHOLD=0.5
JARVIS_UTTERANCE_SECONDS=15
```

## Speak and interrupt

Run `python -m app --voice` in the virtual environment. Enter each control on its own line.

| Control | Behavior |
|---|---|
| talk / send | Push-to-talk uses two presses in the terminal. Enter `talk`, wait for “Microphone ON: listening”, speak, then enter `send`. Capture also stops at the utterance limit. |
| WAKE ONCE | Consents to wait for one “Hey Jarvis” detection. Wait for the listening indicator after the phrase, then speak. About one second of quiet after speech or the utterance limit ends capture. Re-arm explicitly for another detection. |
| stop | Cancel the current turn or disarm wake listening. Playback checks cancellation between short output blocks. |
| mute | Cancel the turn and revoke microphone access for this process. Set `JARVIS_MICROPHONE_ENABLED=false` for future launches. |
| status / quit | Show the current stage and permission status, or cancel and release session resources. |

The control loop stays responsive while one worker owns capture, transcription, generation and playback. The microphone closes before transcription. Cancellation during a native inference call takes effect when that call returns. Quit waits for worker cleanup. Set `JARVIS_VOICE_LANGUAGE=en` or `hi` for short utterances where automatic language identification struggles. If playback fails, read the printed response and check the language-specific voice and output device. A busy microphone or unsupported sample rate returns the session to idle.

## Real-device acceptance check

With local assets provisioned, disconnect external networking and start voice mode. Run an English turn and a Hindi turn. Confirm that the transcript matches the spoken words, the local reply answers the question and the speaker plays intelligible audio. Ask a follow-up that depends on the first answer. Interrupt playback with `stop`, then verify that the next turn works. Arm and stop wake listening once without speaking, then re-arm, say “Hey Jarvis” and complete a turn. Confirm the microphone indicator is off during playback and that `mute` prevents a subsequent capture. Record device names, model identifiers, languages, and observed results when validating a release.
