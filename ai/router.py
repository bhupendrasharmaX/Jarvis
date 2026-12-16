from ai.providers import AIError, Ollama, Provider
from config.settings import Settings


class ModelRouter:
    def __init__(self, settings: Settings, local: Ollama, cloud: Provider | None) -> None:
        self.settings = settings
        self.local = local
        self.cloud = cloud

    def select(
        self, *, complex_task: bool, request_cloud: bool, private: bool
    ) -> tuple[Provider, str]:
        s = self.settings
        if request_cloud:
            if private or s.local_only or not s.cloud_enabled:
                raise AIError("Cloud routing is disabled for this request.")
            if not self.cloud or not s.openai_model:
                raise AIError("Configure the cloud provider and model first.")
            if not s.cloud_rate_cents or not s.cloud_daily_cents:
                raise AIError("Configure cloud pricing and a daily budget first.")
            return self.cloud, s.openai_model
        if not s.local_enabled:
            raise AIError("Local AI is disabled.")
        available = self.local.models()
        for model in (s.complex_model if complex_task else None, s.local_model):
            if model and model in available:
                return self.local, model
        raise AIError("Configured local model unavailable. Check installed model tags.")
