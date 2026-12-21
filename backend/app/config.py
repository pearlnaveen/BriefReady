
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    llm_provider: str = "ollama"
    ollama_base_url: str = "http://localhost:11434"
    ollama_model: str = "qwen3:1.7b"
    ollama_timeout: float = 120.0
    ollama_num_ctx: int = 4096

    frontend_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    max_request_chars: int = 12000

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
