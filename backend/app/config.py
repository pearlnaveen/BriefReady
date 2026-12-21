
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:1.7b"
    ollama_timeout: float = 180.0

    frontend_origins: str = "http://localhost:5173"
    max_request_chars: int = 12000

    model_config = SettingsConfigDict(
        env_file=".env",
        extra="ignore",
        case_sensitive=False
    )

    @property
    def cors_origins(self) -> list[str]:
        return [
            x.strip()
            for x in self.frontend_origins.split(",")
            if x.strip()
        ]


settings = Settings()
