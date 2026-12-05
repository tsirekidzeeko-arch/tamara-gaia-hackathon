"""LLM adapter for Tamara's function-calling loop.

`GeminiLLM` talks to Gemini (google-genai) with function declarations. Tests use a fake with
the same interface, so the agent loop and all code guardrails are tested without the network.
"""
from __future__ import annotations

import time
from dataclasses import dataclass, field
from typing import Any, Protocol

from shared import config


@dataclass
class ModelTurn:
    calls: list[tuple[str, dict]] = field(default_factory=list)   # (tool name, args)
    text: str = ""


class LLM(Protocol):
    def step(self, history: list[dict], system: str, tools: list[dict]) -> tuple[ModelTurn, dict]:
        """Given the serialized history, return the model's turn and its serialized content."""

    def user_content(self, text: str) -> dict: ...

    def tool_content(self, results: list[tuple[str, dict]]) -> dict: ...


class GeminiLLM:
    def __init__(self, model: str | None = None, thinking_budget: int = 512, timeout_ms: int = 90_000):
        from google import genai
        from google.genai import types
        self.types = types
        self.model = model or config.AGENT_MODEL
        self.thinking_budget = thinking_budget
        self.client = genai.Client(api_key=config.get("GEMINI_API_KEY"),
                                   http_options=types.HttpOptions(timeout=timeout_ms))

    # history is stored as JSON-able dicts so sessions survive restarts
    def _to_contents(self, history: list[dict]):
        return [self.types.Content.model_validate(h) for h in history]

    @staticmethod
    def _dump(content) -> dict:
        return content.model_dump(mode="json", exclude_none=True)

    def user_content(self, text: str) -> dict:
        return self._dump(self.types.Content(role="user", parts=[self.types.Part(text=text)]))

    def tool_content(self, results: list[tuple[str, dict]]) -> dict:
        parts = [self.types.Part.from_function_response(name=n, response=r) for n, r in results]
        return self._dump(self.types.Content(role="user", parts=parts))

    def step(self, history: list[dict], system: str, tools: list[dict]) -> tuple[ModelTurn, dict]:
        t = self.types
        decls = [t.FunctionDeclaration(name=x["name"], description=x["description"],
                                       parameters_json_schema=x["parameters"]) for x in tools]
        cfg = t.GenerateContentConfig(
            system_instruction=system, temperature=0.2,
            tools=[t.Tool(function_declarations=decls)],
            thinking_config=t.ThinkingConfig(thinking_budget=self.thinking_budget),
            automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True))
        delay, last = 2.0, None
        for attempt in range(3):
            try:
                r = self.client.models.generate_content(model=self.model, contents=self._to_contents(history),
                                                        config=cfg)
                break
            except Exception as e:  # rate limits / transient errors: retry with backoff
                last = e
                if attempt == 2:
                    raise
                time.sleep(delay)
                delay *= 2
        else:
            raise last  # pragma: no cover
        content = r.candidates[0].content if r.candidates and r.candidates[0].content else \
            t.Content(role="model", parts=[t.Part(text="")])
        calls, text = [], []
        for p in content.parts or []:
            if p.function_call:
                calls.append((p.function_call.name, dict(p.function_call.args or {})))
            elif p.text and not getattr(p, "thought", False):
                text.append(p.text)
        return ModelTurn(calls=calls, text="".join(text).strip()), self._dump(content)


def small_json(prompt: str, model: str | None = None) -> Any:
    """One cheap JSON call (light model) — used for variant filtering."""
    from google import genai
    from google.genai import types
    import json
    client = genai.Client(api_key=config.get("GEMINI_API_KEY"), http_options=types.HttpOptions(timeout=60_000))
    cfg = types.GenerateContentConfig(response_mime_type="application/json", temperature=0)
    for attempt in range(3):
        try:
            r = client.models.generate_content(model=model or config.FIREWALL_MODEL, contents=prompt, config=cfg)
            return json.loads(r.text or "null")
        except Exception:
            if attempt == 2:
                return None
            time.sleep(2 * (attempt + 1))
