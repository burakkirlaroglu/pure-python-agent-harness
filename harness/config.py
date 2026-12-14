"""Provider configuration (only Python standard library)."""
import os
from dataclasses import dataclass


@dataclass(frozen=True)
class Provider:
    name: str
    model: str
    endpoint: str
    api_key: str


def get_provider(name: str, model_override: str | None = None) -> Provider:
    name = name.lower().strip()
    if name == "openai":
        return Provider(
            name="openai",
            model=model_override or os.getenv("OPENAI_MODEL", "gpt-4.1-mini"),
            endpoint=os.getenv("OPENAI_BASE_URL", "https://api.openai.com/v1").rstrip("/"),
            api_key=os.getenv("OPENAI_API_KEY", ""),
        )
    if name == "ollama":
        return Provider(
            name="ollama",
            model=model_override or os.getenv("OLLAMA_MODEL", "llama3.2"),
            endpoint=os.getenv("OLLAMA_BASE_URL", "http://127.0.0.1:11434/v1").rstrip("/"),
            api_key="ollama",
        )
    raise ValueError("Desteklenen sağlayıcılar: openai, ollama")
