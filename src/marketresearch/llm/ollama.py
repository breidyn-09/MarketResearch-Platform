"""Loopback-only Ollama chat adapter using its documented JSON-schema mode."""

from __future__ import annotations

import json
from email.message import Message
from typing import IO
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class _NoRedirectHandler(HTTPRedirectHandler):
    """Keep the local-only request from forwarding prompt contents elsewhere."""

    def redirect_request(
        self,
        request: Request,
        response: IO[bytes],
        code: int,
        message: str,
        headers: Message,
        new_url: str,
    ) -> None:
        return None


class OllamaChatClient:
    """Call a local Ollama server without sending context to a remote host."""

    def __init__(
        self,
        model_name: str,
        *,
        base_url: str = "http://127.0.0.1:11434",
        timeout_seconds: float = 90.0,
        max_response_bytes: int = 1_000_000,
    ) -> None:
        normalized_model = model_name.strip()
        if not normalized_model:
            raise ValueError("an Ollama model name is required")
        if timeout_seconds <= 0:
            raise ValueError("timeout_seconds must be positive")
        if max_response_bytes < 1:
            raise ValueError("max_response_bytes must be positive")
        parsed = urlsplit(base_url)
        if (
            parsed.scheme != "http"
            or parsed.hostname not in {"127.0.0.1", "localhost", "::1"}
            or parsed.username is not None
            or parsed.password is not None
            or parsed.query
            or parsed.fragment
        ):
            raise ValueError("Ollama base_url must use local loopback HTTP")
        self.model_name = normalized_model
        self.base_url = base_url.rstrip("/")
        self.timeout_seconds = timeout_seconds
        self.max_response_bytes = max_response_bytes

    def generate(self, prompt: str, *, response_schema: dict[str, object]) -> str:
        """Request one non-streaming JSON-schema-constrained chat completion."""
        payload = json.dumps(
            {
                "model": self.model_name,
                "messages": [{"role": "user", "content": prompt}],
                "format": response_schema,
                "stream": False,
                "options": {"temperature": 0},
            },
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8")
        request = Request(
            f"{self.base_url}/api/chat",
            data=payload,
            headers={"Content-Type": "application/json", "Accept": "application/json"},
            method="POST",
        )
        try:
            with build_opener(_NoRedirectHandler()).open(
                request, timeout=self.timeout_seconds
            ) as response:
                body = response.read(self.max_response_bytes + 1)
        except HTTPError as exc:
            raise RuntimeError(f"Ollama returned HTTP {exc.code}") from exc
        except (OSError, URLError, TimeoutError) as exc:
            raise RuntimeError("Ollama local server did not return a response") from exc
        if len(body) > self.max_response_bytes:
            raise RuntimeError("Ollama response exceeded the configured size limit")
        try:
            envelope = json.loads(body.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise RuntimeError("Ollama returned invalid response JSON") from exc
        if not isinstance(envelope, dict):
            raise RuntimeError("Ollama returned an invalid chat envelope")
        message = envelope.get("message")
        if not isinstance(message, dict):
            raise RuntimeError("Ollama response has no assistant message")
        content = message.get("content")
        if not isinstance(content, str) or not content.strip():
            raise RuntimeError("Ollama returned empty assistant content")
        return content
