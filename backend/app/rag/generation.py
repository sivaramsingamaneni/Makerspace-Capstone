"""Local-only Ollama text generation client for grounded RAG Q&A (Phase 9.3)."""

import json
from dataclasses import dataclass

import httpx

from app.core.ollama_guard import OllamaBusyError, get_ollama_guard
from app.rag.embeddings import _validate_local_ollama_url


class GenerationServiceError(Exception):
    """Raised when local Ollama generation is unavailable, timed out, or malformed."""


@dataclass(frozen=True)
class RawGenerationOutput:
    abstained: bool
    answer: str
    cited_sources: list[str]


class OllamaGenerationClient:
    """HTTP client calling local Ollama ``/api/tags`` and ``/api/chat`` via ``httpx``.

    Never falls back to an external service and never auto-downloads models.
    """

    def __init__(
        self,
        *,
        base_url: str = "http://127.0.0.1:11434",
        model: str = "qwen2.5:3b",
        timeout_seconds: float = 120.0,
        client: httpx.Client | None = None,
    ) -> None:
        self.base_url = _validate_local_ollama_url(base_url)
        self.model = model.strip()
        self.timeout_seconds = timeout_seconds
        self._external_client = client

    def _get_client(self) -> tuple[httpx.Client, bool]:
        if self._external_client is not None:
            return self._external_client, False
        return httpx.Client(timeout=self.timeout_seconds), True

    def check_model_available(self) -> bool:
        """Return True if local Ollama responds and lists ``self.model``."""
        client, owns = self._get_client()
        try:
            resp = client.get(f"{self.base_url}/api/tags")
            if resp.status_code != 200:
                return False
            data = resp.json()
            models = data.get("models", [])
            if not isinstance(models, list):
                return False
            target = self.model
            for entry in models:
                if isinstance(entry, dict):
                    name = str(entry.get("name", ""))
                    if name == target or name.startswith(f"{target}:"):
                        return True
            return False
        except (httpx.HTTPError, ValueError):
            return False
        finally:
            if owns:
                client.close()

    def generate_json(
        self,
        *,
        system_prompt: str,
        user_prompt: str,
        num_ctx: int = 4096,
    ) -> RawGenerationOutput:
        """Request a structured JSON answer from local Ollama ``/api/chat``."""
        client, owns = self._get_client()
        try:
            try:
                with get_ollama_guard().acquire():
                    resp = client.post(
                        f"{self.base_url}/api/chat",
                        json={
                            "model": self.model,
                            "stream": False,
                            "format": "json",
                            "options": {
                                "temperature": 0.0,
                                "num_ctx": num_ctx,
                            },
                            "messages": [
                                {"role": "system", "content": system_prompt},
                                {"role": "user", "content": user_prompt},
                            ],
                        },
                    )
            except OllamaBusyError as exc:
                raise GenerationServiceError(str(exc)) from exc
            except httpx.TimeoutException as exc:
                raise GenerationServiceError("Local generation service timed out.") from exc
            except httpx.HTTPError as exc:
                raise GenerationServiceError("Local generation service is unavailable.") from exc

            if resp.status_code == 404:
                raise GenerationServiceError(
                    f"Generation model '{self.model}' is not available in Ollama."
                )
            if resp.status_code != 200:
                raise GenerationServiceError(
                    f"Generation service returned HTTP {resp.status_code}."
                )

            try:
                payload = resp.json()
            except ValueError as exc:
                raise GenerationServiceError("Generation service returned invalid JSON.") from exc

            message = payload.get("message") if isinstance(payload, dict) else None
            content = message.get("content") if isinstance(message, dict) else None
            if not isinstance(content, str) or not content.strip():
                raise GenerationServiceError("Generation service returned an empty response.")

            try:
                parsed = json.loads(content)
            except ValueError as exc:
                raise GenerationServiceError(
                    "Generation model output was not valid structured JSON."
                ) from exc

            if not isinstance(parsed, dict):
                raise GenerationServiceError("Generation model output must be a JSON object.")

            abstained = parsed.get("abstained")
            answer = parsed.get("answer")
            cited = parsed.get("cited_sources")

            if not isinstance(abstained, bool):
                raise GenerationServiceError(
                    "Generation model output is missing boolean 'abstained'."
                )
            if not isinstance(answer, str):
                raise GenerationServiceError(
                    "Generation model output is missing string 'answer'."
                )
            if not isinstance(cited, list) or not all(isinstance(x, str) for x in cited):
                raise GenerationServiceError(
                    "Generation model output is missing string list 'cited_sources'."
                )

            return RawGenerationOutput(
                abstained=abstained,
                answer=answer.strip(),
                cited_sources=[c.strip() for c in cited if c.strip()],
            )
        finally:
            if owns:
                client.close()
