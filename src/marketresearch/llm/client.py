"""Interchangeable interface for local language-model adapters."""

from __future__ import annotations

from typing import Protocol


class LlmClient(Protocol):
    """Generate one structured response from a prompt and a JSON schema."""

    model_name: str

    def generate(self, prompt: str, *, response_schema: dict[str, object]) -> str:
        """Return the assistant's response content as text."""
