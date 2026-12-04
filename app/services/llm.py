"""Chat + embedding factories.

LLM_PROVIDER picks where answers and graders run:
  ollama  local models on your machine (default, free)
  openai  OpenAI API
  groq    Groq's hosted open models (OpenAI-compatible API, free tier); used for cloud deploys

EMBEDDING_PROVIDER picks where embeddings run (default: ollama for ollama, openai for openai,
fastembed otherwise). fastembed runs nomic-embed-text v1.5 inside the app process, so a cloud
deploy needs no Ollama; its vectors match Ollama's nomic-embed-text, so indexes are compatible.
"""
from functools import lru_cache

from langchain_core.embeddings import Embeddings

from app.config import get_settings

SERVICE_NAMES = {"ollama": "Ollama", "openai": "OpenAI", "groq": "Groq"}
GROQ_BASE_URL = "https://api.groq.com/openai/v1"
FASTEMBED_MODELS = {"nomic-embed-text": "nomic-ai/nomic-embed-text-v1.5"}


def llm_service_name() -> str:
    return SERVICE_NAMES.get(get_settings().llm_provider, get_settings().llm_provider)


def embedding_provider() -> str:
    s = get_settings()
    if s.embedding_provider:
        return s.embedding_provider
    return s.llm_provider if s.llm_provider in ("ollama", "openai") else "fastembed"


def _chat(model: str, timeout: int):
    s = get_settings()
    if s.llm_provider == "ollama":
        from langchain_ollama import ChatOllama
        return ChatOllama(model=model, temperature=0, base_url=s.ollama_base_url,
                          client_kwargs={"timeout": timeout})
    from langchain_openai import ChatOpenAI
    if s.llm_provider == "groq":
        return ChatOpenAI(model=model, temperature=0, api_key=s.groq_api_key,
                          base_url=s.llm_base_url or GROQ_BASE_URL, timeout=timeout, max_retries=1)
    return ChatOpenAI(model=model, temperature=0, api_key=s.openai_api_key,
                      base_url=s.llm_base_url or None, timeout=timeout, max_retries=1)


@lru_cache
def get_llm():
    return _chat(get_settings().llm_model, timeout=180)


@lru_cache
def get_grader_llm():
    return _chat(get_settings().grader_model, timeout=120)


def structured_grader(schema):
    """Grader LLM that returns `schema`. Tool calling is the most widely supported way
    across OpenAI-compatible providers; OpenAI and Ollama keep their defaults."""
    llm = get_grader_llm()
    if get_settings().llm_provider == "groq":
        return llm.with_structured_output(schema, method="function_calling")
    return llm.with_structured_output(schema)


class FastEmbedEmbeddings(Embeddings):
    """Runs the embedding model in-process with ONNX (CPU), no server needed."""

    def __init__(self, model: str, cache_dir: str | None = None):
        from fastembed import TextEmbedding
        self._model = TextEmbedding(FASTEMBED_MODELS.get(model, model), cache_dir=cache_dir or None)

    def embed_documents(self, texts: list[str]) -> list[list[float]]:
        return [v.tolist() for v in self._model.embed(texts)]

    def embed_query(self, text: str) -> list[float]:
        return self.embed_documents([text])[0]


@lru_cache
def get_embeddings():
    s = get_settings()
    provider = embedding_provider()
    if provider == "ollama":
        from langchain_ollama import OllamaEmbeddings
        return OllamaEmbeddings(model=s.embedding_model, base_url=s.ollama_base_url)
    if provider == "fastembed":
        return FastEmbedEmbeddings(s.embedding_model, s.fastembed_cache_dir)
    from langchain_openai import OpenAIEmbeddings
    return OpenAIEmbeddings(model=s.embedding_model, api_key=s.openai_api_key)
