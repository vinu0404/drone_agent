"""Thin wrappers around the OpenAI API (and any OpenAI-compatible VLM endpoint such as vLLM
or Ollama). Every call has a timeout and retries only on transient errors."""

import base64
from pathlib import Path
from typing import TypeVar

import openai
from openai import OpenAI
from pydantic import BaseModel
from tenacity import retry, retry_if_exception_type, stop_after_attempt, wait_exponential_jitter

from common.config import Settings
from common.errors import ServiceUnavailableError
from common.logger import logger, tracer

T = TypeVar("T", bound=BaseModel)

_TRANSIENT = (openai.APITimeoutError, openai.APIConnectionError, openai.RateLimitError, openai.InternalServerError)


class LLMUnavailableError(ServiceUnavailableError):
    error_code = "LLM_UNAVAILABLE"


def _retrying(attempts: int):
    return retry(
        retry=retry_if_exception_type(_TRANSIENT),
        stop=stop_after_attempt(attempts),
        wait=wait_exponential_jitter(initial=1, max=20),
        reraise=True,
        before_sleep=lambda rs: logger.warning("LLM call retry %s after %s", rs.attempt_number, rs.outcome.exception()),
    )


class LLMClient:
    def __init__(self, settings: Settings):
        self.settings = settings
        key = settings.openai_api_key.get_secret_value() if settings.openai_api_key else None
        self._client = OpenAI(api_key=key, timeout=settings.llm_timeout_s, max_retries=0) if key else None
        self.chat_model = settings.openai_llm_model
        self.embedding_model = settings.openai_embedding_model
        if settings.vlm_base_url:
            vlm_key = settings.vlm_api_key.get_secret_value() if settings.vlm_api_key else "not-needed"
            self._vlm = OpenAI(base_url=settings.vlm_base_url, api_key=vlm_key, timeout=settings.vlm_timeout_s, max_retries=0)
            self.vlm_model = settings.vlm_model
        else:
            self._vlm, self.vlm_model = self._client, settings.openai_llm_model

    @property
    def available(self) -> bool:
        return self._client is not None

    def _require(self, client: OpenAI | None) -> OpenAI:
        if client is None:
            raise LLMUnavailableError("LLM is not configured (OPENAI_API_KEY missing)")
        return client

    def embed(self, texts: list[str]) -> list[list[float]]:
        client = self._require(self._client)

        @_retrying(self.settings.llm_max_retries)
        def _call():
            return client.embeddings.create(model=self.embedding_model, input=texts, timeout=self.settings.embedding_timeout_s)

        with tracer.start_as_current_span("LLMClient.embed"):
            try:
                resp = _call()
            except openai.OpenAIError as e:
                raise LLMUnavailableError("Embedding service unavailable") from e
            return [d.embedding for d in sorted(resp.data, key=lambda d: d.index)]

    def structured(self, system: str, user: str, schema: type[T], reasoning_effort: str = "low") -> tuple[T, dict]:
        """One structured-output call. Returns (parsed object, usage dict)."""
        client = self._require(self._client)

        @_retrying(self.settings.llm_max_retries)
        def _call():
            return client.responses.parse(
                model=self.chat_model,
                instructions=system,
                input=user,
                text_format=schema,
                reasoning={"effort": reasoning_effort},
            )

        with tracer.start_as_current_span("LLMClient.structured"):
            try:
                resp = _call()
            except openai.OpenAIError as e:
                raise LLMUnavailableError("LLM service unavailable") from e
            parsed = resp.output_parsed
            if parsed is None:
                raise LLMUnavailableError("LLM returned no parsable output")
            usage = {
                "input_tokens": getattr(resp.usage, "input_tokens", None),
                "output_tokens": getattr(resp.usage, "output_tokens", None),
            }
            return parsed, usage

    def ask_about_image(self, image_path: Path, question: str) -> str:
        """Ask a VLM a question about one stored frame."""
        client = self._require(self._vlm)
        data = base64.b64encode(Path(image_path).read_bytes()).decode()

        @_retrying(2)
        def _call():
            return client.chat.completions.create(
                model=self.vlm_model,
                messages=[
                    {"role": "system", "content": "You are a security analyst looking at one aerial drone frame. "
                     "Answer only from what is visible. If it can't be seen, say so."},
                    {"role": "user", "content": [
                        {"type": "text", "text": question},
                        {"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{data}"}},
                    ]},
                ],
                max_completion_tokens=400,
            )

        with tracer.start_as_current_span("LLMClient.ask_about_image"):
            try:
                resp = _call()
            except openai.OpenAIError as e:
                raise LLMUnavailableError("Visual lookup unavailable") from e
            return (resp.choices[0].message.content or "").strip()
