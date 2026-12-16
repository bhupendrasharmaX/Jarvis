import os
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


def default_profile() -> Path:
    base = os.environ.get("LOCALAPPDATA")
    return Path(base) / "JARVIS" if base else Path.home() / ".jarvis"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_prefix="JARVIS_", env_file=".env", env_file_encoding="utf-8", frozen=True
    )

    profile_dir: Path = Field(default_factory=default_profile)
    microphone_enabled: bool = False
    input_device: int | None = Field(default=None, ge=0)
    output_device: int | None = Field(default=None, ge=0)
    voice_language: Literal["auto", "en", "hi"] = "auto"
    whisper_dir: Path | None = None
    piper_en: Path | None = None
    piper_hi: Path | None = None
    wake_model: Path | None = None
    wake_threshold: float = Field(default=0.5, gt=0, le=1)
    utterance_seconds: int = Field(default=15, ge=1, le=60)
    local_enabled: bool = True
    memory_recall: bool = True
    semantic_memory: bool = False
    embedding_model: str = Field(default="nomic-embed-text:latest", min_length=1)
    desktop_provider: Literal["Ollama", "OpenAI"] = "Ollama"
    local_only: bool = True
    github_enabled: bool = False
    browser_enabled: bool = False
    calendar_enabled: bool = False
    email_enabled: bool = False
    mcp_enabled: bool = False
    phone_enabled: bool = False
    speak_command_results: bool = False
    commands_enabled: bool = True
    ai_commands: bool = True
    adb_path: Path | None = None
    phone_serial: str | None = Field(default=None, pattern=r"^[A-Za-z0-9._:-]{1,64}$")
    cloud_enabled: bool = False
    ollama_port: int = Field(default=11434, ge=1, le=65535)
    local_model: str = Field(default="llama3.2:1b", min_length=1)
    vision_local_model: str = Field(default="llava:latest", min_length=1)
    vision_cloud_model: str | None = Field(default=None, min_length=1)
    vision_image_token_allowance: int = Field(default=10000, ge=10000, le=1_000_000)
    complex_model: str | None = Field(default=None, min_length=1)
    openai_model: str | None = Field(default=None, min_length=1)
    openai_api_key: SecretStr | None = Field(default=None, repr=False)
    cloud_daily_cents: int = Field(default=0, ge=0, le=1_000_000)
    # Upper price for either input or output, in US cents per million tokens.
    cloud_rate_cents: int = Field(default=0, ge=0, le=1_000_000)
    output_tokens: int = Field(default=512, ge=1, le=8192)
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"

    @property
    def database_path(self) -> Path:
        return self.profile_dir / "data" / "jarvis.sqlite3"
