
from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    llm_provider: str = "ollama"

    # Local Ollama settings
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:1.7b"
    ollama_timeout: float = 120.0
    ollama_num_ctx: int = 4096

    # Hosted Groq settings (OpenAI-compatible API)
    groq_api_key: str = ""
    groq_base_url: str = "https://api.groq.com/openai/v1"
    groq_model: str = "openai/gpt-oss-20b"
    groq_timeout: float = 60.0
    groq_max_completion_tokens: int = 4096
    groq_reasoning_effort: str = "low"
    groq_seed: int | None = 42

    frontend_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_request_chars: int = 12000
    # Shared total deadline across pass-1 retries and pass-2 review (kept below frontend 260s timeout).
    analysis_timeout_seconds: float = 240.0
    # Lightweight per-process rate limit for POST /api/analyze (see deployment docs for limitations).
    rate_limit_enabled: bool = True
    rate_limit_max_requests: int = 15
    rate_limit_window_seconds: int = 60

    @field_validator("llm_provider")
    @classmethod
    def normalize_provider(cls, value: str) -> str:
        return value.strip().lower()

    @field_validator("groq_seed", mode="before")
    @classmethod
    def parse_optional_seed(cls, value):
        if value is None:
            return None
        if isinstance(value, str) and not value.strip():
            return None
        return value

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False
    )

    @property
    def cors_origins(self) -> list[str]:
        origins: list[str] = []
        for raw in self.frontend_origins.split(","):
            origin = raw.strip().rstrip("/")
            if not origin:
                continue
            if origin not in origins:
                origins.append(origin)
            # Treat localhost and 127.0.0.1 as matching local dev origins.
            if "://localhost:" in origin or origin.endswith("://localhost"):
                alias = origin.replace("://localhost", "://127.0.0.1", 1)
                if alias not in origins:
                    origins.append(alias)
            elif "://127.0.0.1:" in origin or origin.endswith("://127.0.0.1"):
                alias = origin.replace("://127.0.0.1", "://localhost", 1)
                if alias not in origins:
                    origins.append(alias)
        return origins


settings = Settings()
