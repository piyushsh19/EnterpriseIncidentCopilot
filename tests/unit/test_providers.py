"""Provider selection for local vs cloud deploys (no network calls)."""
import pytest

from app.config import get_settings
from app.services import llm


@pytest.fixture
def settings(monkeypatch):
    s = get_settings()
    for name in ("llm_provider", "embedding_provider", "llm_base_url", "groq_api_key"):
        monkeypatch.setattr(s, name, getattr(s, name))
    llm.get_llm.cache_clear()
    llm.get_grader_llm.cache_clear()
    yield s
    llm.get_llm.cache_clear()
    llm.get_grader_llm.cache_clear()


@pytest.mark.parametrize("provider, expected", [("ollama", "ollama"), ("openai", "openai"),
                                                ("groq", "fastembed")])
def test_embedding_provider_follows_llm_provider(settings, provider, expected):
    settings.llm_provider, settings.embedding_provider = provider, ""
    assert llm.embedding_provider() == expected


def test_embedding_provider_override(settings):
    settings.llm_provider, settings.embedding_provider = "ollama", "fastembed"
    assert llm.embedding_provider() == "fastembed"


def test_groq_uses_openai_compatible_client(settings):
    settings.llm_provider, settings.groq_api_key, settings.llm_base_url = "groq", "test-key", ""
    chat = llm.get_llm()
    assert type(chat).__name__ == "ChatOpenAI"
    assert str(chat.openai_api_base).startswith("https://api.groq.com")
    assert llm.llm_service_name() == "Groq"
