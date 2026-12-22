import httpx
import pytest

from app.config import settings
from app.rate_limit import analyze_rate_limiter


@pytest.fixture(autouse=True)
def isolate_settings_and_block_real_http(monkeypatch: pytest.MonkeyPatch):
    """
    Keep every automated test independent of the developer's local `.env` file
    and guarantee no real outbound HTTP calls reach Groq or Ollama during pytest.

    Individual tests may still override `settings.llm_provider` or
    `settings.groq_api_key` using `patch.object` / `monkeypatch` and mock
    `httpx.Client` or provider methods as needed.
    """
    monkeypatch.setattr(settings, "llm_provider", "ollama")
    monkeypatch.setattr(settings, "groq_api_key", "")
    monkeypatch.setattr(settings, "groq_model", "openai/gpt-oss-20b")
    monkeypatch.setattr(settings, "groq_seed", 42)
    monkeypatch.setattr(settings, "groq_reasoning_effort", "low")
    monkeypatch.setattr(settings, "ollama_model", "qwen3:1.7b")
    monkeypatch.setattr(settings, "max_request_chars", 12000)
    monkeypatch.setattr(settings, "rate_limit_enabled", True)
    monkeypatch.setattr(settings, "rate_limit_max_requests", 15)
    monkeypatch.setattr(settings, "rate_limit_window_seconds", 60)
    analyze_rate_limiter.reset()

    # Keep unit tests that mock only `call_ollama` isolated from real pass-2 HTTP calls.
    monkeypatch.setattr(
        "app.analyzer.call_ollama_decision_review",
        lambda *args, **kwargs: {"unresolved_decisions": []},
    )

    real_send = httpx.Client.send

    def _guarded_send(self: httpx.Client, request: httpx.Request, *args, **kwargs):
        if request.url.host not in ("testserver",):
            raise AssertionError(
                f"Blocked real outbound HTTP request during pytest: "
                f"{request.method} {request.url}"
            )
        return real_send(self, request, *args, **kwargs)

    monkeypatch.setattr(httpx.Client, "send", _guarded_send)
