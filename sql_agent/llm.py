"""LLM providers behind one interface: local Ollama or Azure OpenAI.

Both are constrained to a Pydantic schema and report token usage, so the
evaluation can compare models on accuracy, speed and cost.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Generic, Protocol, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)


@dataclass
class Reply(Generic[T]):
    data: T
    input_tokens: int = 0
    output_tokens: int = 0


class LLMClient(Protocol):
    name: str

    def structured(self, system: str, user: str, schema: type[T]) -> Reply[T]: ...


class OllamaClient:
    # Prompts here are 1,000-1,500 tokens. A bigger window only costs memory.
    CONTEXT_TOKENS = 4096
    MAX_OUTPUT_TOKENS = 700

    def __init__(self, model: str | None = None):
        import ollama

        self.model = model or os.getenv("OLLAMA_MODEL", "gemma2:9b")
        self.name = f"ollama/{self.model}"
        self._client = ollama.Client(host=os.getenv("OLLAMA_HOST"))

    def structured(self, system: str, user: str, schema: type[T]) -> Reply[T]:
        response = self._client.chat(
            model=self.model,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            format=schema.model_json_schema(),
            options={"temperature": 0, "num_ctx": self.CONTEXT_TOKENS, "num_predict": self.MAX_OUTPUT_TOKENS},
        )
        # Ollama silently cuts prompts that do not fit. Fail loudly instead.
        if (response.prompt_eval_count or 0) > self.CONTEXT_TOKENS - self.MAX_OUTPUT_TOKENS:
            raise RuntimeError("The prompt is too long for CONTEXT_TOKENS and may have been cut.")
        return Reply(
            schema.model_validate_json(response.message.content),
            response.prompt_eval_count or 0,
            response.eval_count or 0,
        )


class AzureOpenAIClient:
    def __init__(self, deployment: str | None = None):
        from openai import AzureOpenAI

        self.deployment = deployment or os.environ["AZURE_OPENAI_DEPLOYMENT"]
        self.name = f"azure_openai/{self.deployment}"
        self._client = AzureOpenAI(
            azure_endpoint=os.environ["AZURE_OPENAI_ENDPOINT"],
            api_key=os.environ["AZURE_OPENAI_API_KEY"],
            api_version=os.getenv("AZURE_OPENAI_API_VERSION", "2024-10-21"),
        )

    def structured(self, system: str, user: str, schema: type[T]) -> Reply[T]:
        completion = self._client.chat.completions.parse(
            model=self.deployment,
            messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            response_format=schema,
            temperature=0,
        )
        message = completion.choices[0].message
        if message.parsed is None:
            raise ValueError(f"The model returned no data: {message.refusal}")
        return Reply(message.parsed, completion.usage.prompt_tokens, completion.usage.completion_tokens)


def get_llm(model: str | None = None) -> LLMClient:
    provider = os.getenv("LLM_PROVIDER", "ollama").lower()
    if provider == "ollama":
        return OllamaClient(model)
    if provider == "azure_openai":
        return AzureOpenAIClient(model)
    raise ValueError(f"Unknown LLM_PROVIDER '{provider}'. Use 'ollama' or 'azure_openai'.")
