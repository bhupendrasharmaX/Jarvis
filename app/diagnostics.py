"""Status checks with fixed endpoints and sanitized output."""

from contextlib import redirect_stderr, redirect_stdout
from importlib import import_module
from os import devnull
from sys import platform
from time import monotonic

import httpx

from ai.providers import AIError, Ollama
from app.version import __version__
from automation.android import find_adb
from config.settings import Settings

DEPENDENCIES = {
    "desktop": ("PySide6.QtWidgets", "psutil"),
    "windows_tools": ("win32api", "win32file", "win32cred"),
    "pdf": ("PySide6.QtPdf",),
    "image_files": ("PIL.Image",),
    "camera": ("cv2",),
    "cloud_chat": ("openai",),
    "voice": ("sounddevice", "faster_whisper", "piper"),
    "wake": ("openwakeword",),
    "semantic_memory": ("chromadb",),
}


def probe_local(settings: Settings) -> str:
    if not settings.local_enabled:
        return "disabled"
    try:
        with httpx.Client(
            base_url=f"http://127.0.0.1:{settings.ollama_port}",
            trust_env=False,
            follow_redirects=False,
            timeout=3,
        ) as client:
            return "ready" if settings.local_model in Ollama(client).models() else "model missing"
    except AIError:
        return "unavailable"


def probe_cloud(settings: Settings, *, requested: bool = False) -> str:
    if settings.local_only or not settings.cloud_enabled:
        return "disabled"
    if not settings.openai_model or not settings.openai_api_key:
        return "configuration needed"
    if not requested:
        return "configured, untested"
    key = settings.openai_api_key.get_secret_value()
    try:
        with httpx.Client(trust_env=False, follow_redirects=False, timeout=5) as client:
            response = client.get(
                "https://api.openai.com/v1/models",
                headers={"Authorization": f"Bearer {key}"},
            )
            if response.status_code != 200:
                return f"request failed (HTTP {response.status_code})"
            return (
                "ready"
                if any(item["id"] == settings.openai_model for item in response.json()["data"])
                else "model unavailable"
            )
    except (httpx.HTTPError, ValueError, TypeError, KeyError):
        return "unavailable"


def probe_phone(settings: Settings) -> str:
    if not settings.phone_enabled:
        return "disabled"
    return "adb ready" if find_adb(settings.adb_path) else "adb missing"


def _dependency_status(modules: tuple[str, ...]) -> dict[str, str]:
    status = {}
    with open(devnull, "w", encoding="utf-8") as sink, redirect_stdout(sink), redirect_stderr(sink):
        for module in modules:
            try:
                import_module(module)
            except Exception:
                status[module] = "unavailable"
            else:
                status[module] = "ready"
    return status


def report(settings: Settings, *, cloud: bool = False, local: bool = True) -> dict:
    started = monotonic()
    dependencies = {
        name: _dependency_status(modules)
        for name, modules in DEPENDENCIES.items()
        if name != "windows_tools" or platform == "win32"
    }
    return {
        "version": __version__,
        "configuration": "valid",
        "offline": settings.local_only,
        "dependencies": dependencies,
        "ollama": probe_local(settings) if local else "untested",
        "openai": probe_cloud(settings, requested=cloud),
        "phone": probe_phone(settings),
        "elapsed_ms": round((monotonic() - started) * 1000),
    }
