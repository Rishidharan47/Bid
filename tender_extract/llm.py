"""Claude API calls with structured JSON output, on-disk caching and strict failure handling."""

from __future__ import annotations

import hashlib
import json
import logging
import threading
from dataclasses import dataclass, field
from pathlib import Path

import anthropic

from .prompts import CATEGORIES, KINDS, PROMPT_VERSION

log = logging.getLogger(__name__)

DEFAULT_MODEL = "claude-opus-5-5"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


class LLMError(RuntimeError):
    """The model call could not produce a usable result. Never swallowed silently."""


class OutputTruncated(LLMError):
    """The response hit max_tokens: the caller should split the input and retry."""


@dataclass
class Usage:
    calls: int = 0
    cached_calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read_tokens: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    def add(self, u) -> None:
        with self.lock:
            self.calls += 1
            self.input_tokens += getattr(u, "input_tokens", 0) or 0
            self.output_tokens += getattr(u, "output_tokens", 0) or 0
            self.cache_read_tokens += getattr(u, "cache_read_input_tokens", 0) or 0


class ClaudeJSON:
    def __init__(self, model: str = DEFAULT_MODEL, effort: str = "high", cache_dir: Path | None = None,
                 use_fallbacks: bool = True, max_tokens: int = 64000, client: anthropic.Anthropic | None = None):
        self.model = model
        self.effort = effort
        self.cache_dir = Path(cache_dir) if cache_dir else None
        self.use_fallbacks = use_fallbacks
        self.max_tokens = max_tokens
        self._client = client
        self.usage = Usage()

    @property
    def client(self) -> anthropic.Anthropic:
        if self._client is None:
            # Credentials: ANTHROPIC_API_KEY, ANTHROPIC_AUTH_TOKEN, or an `ant auth login` profile.
            self._client = anthropic.Anthropic(max_retries=5)
        return self._client

    def preflight(self) -> None:
        """Fail fast (before minutes of PDF/OCR work) on missing credentials, bad key or unknown model."""
        try:
            self.client.models.retrieve(self.model)
        except TypeError as exc:  # raised by the SDK when no credentials can be resolved
            raise LLMError("No Anthropic credentials found. Set ANTHROPIC_API_KEY, or sign in with "
                           "`ant auth login`.") from exc
        except anthropic.AuthenticationError as exc:
            raise LLMError(f"Anthropic credentials were rejected: {exc}") from exc
        except anthropic.NotFoundError as exc:
            raise LLMError(f"Model {self.model!r} is not available to this account: {exc}") from exc
        except anthropic.APIConnectionError as exc:
            raise LLMError(f"Cannot reach the Anthropic API: {exc}") from exc

    def _key(self, system: str, user: str, schema: dict) -> str:
        blob = json.dumps({"v": PROMPT_VERSION, "m": self.model, "e": self.effort, "s": system, "u": user,
                           "schema": schema}, sort_keys=True)
        return hashlib.sha256(blob.encode()).hexdigest()

    def call(self, system: str, user: str, schema: dict, label: str) -> dict:
        key = self._key(system, user, schema)
        path = self.cache_dir / f"{key}.json" if self.cache_dir else None
        if path and path.exists():
            with self.usage.lock:
                self.usage.cached_calls += 1
            return json.loads(path.read_text())["data"]

        kwargs = dict(
            model=self.model,
            max_tokens=self.max_tokens,
            system=[{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}],
            messages=[{"role": "user", "content": user}],
            output_config={"effort": self.effort, "format": {"type": "json_schema", "schema": schema}},
        )
        try:
            if self.use_fallbacks:
                # On a policy decline the API re-runs the request on a fallback model.
                with self.client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **kwargs) as s:
                    msg = s.get_final_message()
            else:
                with self.client.messages.stream(**kwargs) as s:
                    msg = s.get_final_message()
        except anthropic.APIError as exc:
            raise LLMError(f"{label}: API error: {exc}") from exc

        self.usage.add(msg.usage)
        if msg.stop_reason == "refusal":
            details = getattr(msg, "stop_details", None)
            raise LLMError(f"{label}: model declined (stop_reason=refusal, {details})")
        if msg.stop_reason == "max_tokens":
            raise OutputTruncated(f"{label}: output hit max_tokens")
        text = "".join(b.text for b in msg.content if getattr(b, "type", None) == "text")
        try:
            data = json.loads(text)
        except json.JSONDecodeError as exc:
            raise LLMError(f"{label}: response was not valid JSON ({exc}); stop_reason={msg.stop_reason}") from exc

        if path:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({"label": label, "model": msg.model, "data": data}, indent=1))
        return data


def validate_item(item: dict, need_quote: bool = True) -> list[str]:
    """Return a list of problems with one model item (empty = ok)."""
    problems = []
    for f in ("requirement", "category", "kind", "section", "signal", "basis", "referenced_documents"):
        if f not in item:
            problems.append(f"missing {f}")
    if need_quote and not str(item.get("quote", "")).strip():
        problems.append("empty quote")
    if item.get("category") not in CATEGORIES:
        problems.append(f"bad category {item.get('category')!r}")
    if item.get("kind") not in KINDS:
        problems.append(f"bad kind {item.get('kind')!r}")
    if not str(item.get("requirement", "")).strip():
        problems.append("empty requirement")
    return problems
