"""Local language-model client adapters."""

from marketresearch.llm.client import LlmClient
from marketresearch.llm.ollama import OllamaChatClient

__all__ = ["LlmClient", "OllamaChatClient"]
