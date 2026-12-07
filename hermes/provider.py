"""Bounded, provider-neutral classification. No browser actions cross this interface."""

import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from os import environ
from time import sleep
from typing import Protocol
from urllib.error import HTTPError, URLError
from urllib.parse import urlsplit, urlunsplit
from urllib.request import HTTPSHandler, HTTPRedirectHandler, ProxyHandler, Request, build_opener
from uuid import UUID

from pydantic import Field, SecretStr, ValidationError, model_validator

from .models import Model
from .security import MOCK_HOST, PinnedHTTPS, UnsafeURL, checked_url


class Hint(Model):
    field_id: str = Field(max_length=64)
    label: str = Field(max_length=160)
    kind: str = Field(max_length=40)
    choices: tuple[str, ...] = Field(max_length=15)


class Proposal(Model):
    field_id: str
    semantic_category: str
    proposed_answer: str | None = Field(default=None, max_length=300)
    candidate_fact_refs: tuple[UUID, ...] = Field(default=(), max_length=4)
    confidence: float = Field(ge=0, le=1, allow_inf_nan=False)
    contextual_constraints: tuple[str, ...] = Field(default=(), max_length=8)
    explanation: str = Field(max_length=300)
    human_review_required: bool


class ProviderConfig(Model):
    provider: str = Field(pattern=r"^(offline|openai-compatible|groq|gemini|ollama)$", default="offline")
    model: str = Field(default="hermes-fixture", min_length=1, max_length=160)
    base_url: str | None = None
    api_key_env: str | None = Field(default=None, pattern=r"^[A-Z][A-Z0-9_]{1,99}$")
    timeout_seconds: float = Field(default=5, gt=0, le=30, allow_inf_nan=False)
    retries: int = Field(default=1, ge=0, le=2)
    max_calls: int = Field(default=4, ge=1, le=12)
    allow_remote_labels: bool = False
    input_cost_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)
    output_cost_per_million: float | None = Field(default=None, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def validate_endpoint(self) -> "ProviderConfig":
        if self.provider == "offline":
            if self.base_url or self.api_key_env:
                raise ValueError("Offline provider accepts no network configuration")
            return self
        base = self.base_url or ""
        url = urlsplit(base)
        loopback = url.hostname in {"127.0.0.1", "::1", "localhost"}
        if (not base.isascii() or any(ord(char) <= 32 or ord(char) == 127 for char in base)
                or "\\" in base or url.username is not None or url.password is not None or url.query or url.fragment):
            raise ValueError("Provider endpoint must be a clean URL without credentials or parameters")
        if self.provider == "ollama":
            if not loopback or url.scheme != "http" or url.port == 0 or self.api_key_env:
                raise ValueError("Ollama requires an HTTP loopback endpoint without an API credential")
            return self
        url = checked_url(base)
        if url.hostname == MOCK_HOST or not self.allow_remote_labels:
            raise ValueError("Remote providers require public HTTPS and explicit field-label disclosure")
        known = {"OPENAI_API_KEY": "api.openai.com", "GROQ_API_KEY": "api.groq.com",
                 "GEMINI_API_KEY": "generativelanguage.googleapis.com", "GOOGLE_API_KEY": "generativelanguage.googleapis.com"}
        if self.api_key_env in known and url.hostname != known[self.api_key_env]:
            if self.api_key_env == "OPENAI_API_KEY":
                raise ValueError("The standard OpenAI credential is restricted to the official OpenAI origin")
            raise ValueError("The named provider credential is restricted to its official origin")
        if self.api_key_env and self.api_key_env not in known and not re.fullmatch(r"HERMES_[A-Z0-9_]+_KEY", self.api_key_env):
            raise ValueError("Custom providers require a dedicated HERMES_*_KEY environment variable")
        official = {"groq": ("api.groq.com", "/openai/v1"), "gemini": ("generativelanguage.googleapis.com", "/v1beta/openai")}
        if self.provider in official and ((url.hostname, url.path.rstrip("/")) != official[self.provider] or url.port not in (None, 443)):
            raise ValueError("This provider requires its official OpenAI-compatible HTTPS endpoint")
        return self


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    failures: int = 0
    estimated_cost: float | None = None
    last_error: str | None = None


class ClassifierProvider(Protocol):
    usage: Usage

    def classify(self, hint: Hint) -> Proposal | None: ...


class Embeddings(Protocol):
    def similarity(self, first: str, second: str) -> float: ...


class LocalEmbeddings:
    """Sparse deterministic embeddings with a pluggable similarity interface."""

    def similarity(self, first: str, second: str) -> float:
        left, right = (Counter(re.findall(r"[\w]+", text.casefold())) for text in (first, second))
        denominator = math.sqrt(sum(n * n for n in left.values()) * sum(n * n for n in right.values()))
        return sum(n * right[word] for word, n in left.items()) / denominator if denominator else 0


class OfflineProvider:
    def __init__(self, config: ProviderConfig):
        self.usage = Usage(estimated_cost=0.0)
        self.max_calls = config.max_calls

    def classify(self, hint: Hint) -> Proposal | None:
        if self.usage.calls >= self.max_calls:
            return None
        self.usage.calls += 1
        phrase = hint.label.casefold()
        known = {"electronic correspondence mailbox": "email", "family appellation": "name.last",
                 "given appellation": "name.first", "direct telephone line": "phone"}
        key = known.get(phrase, "unknown")
        return Proposal(field_id=hint.field_id, semantic_category=key, confidence=0.98 if key != "unknown" else 0,
                        explanation="Offline classifier", human_review_required=key == "unknown")


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


class PublicProviderHTTPS(HTTPSHandler):
    def https_open(self, request):
        return self.do_open(PinnedHTTPS, request)


class OpenAICompatibleProvider:
    def __init__(self, config: ProviderConfig):
        self.config = config
        self.usage = Usage()
        self._key = SecretStr(environ.get(config.api_key_env or "", ""))
        self._client = build_opener(ProxyHandler({}), NoRedirect(), PublicProviderHTTPS())

    def classify(self, hint: Hint) -> Proposal | None:
        config = self.config
        if self.usage.calls >= config.max_calls:
            return None
        base = (config.base_url or "").rstrip("/")
        if config.provider == "ollama":
            target = urlsplit(base)
            host = "127.0.0.1" if target.hostname == "localhost" else target.netloc
            if target.hostname == "localhost" and target.port:
                host += f":{target.port}"
            base = urlunsplit(("http", host, target.path, "", ""))
            if not base.endswith("/v1"):
                base += "/v1"
        key = self._key.get_secret_value()
        if config.api_key_env and not key:
            self.usage.failures += 1
            self.usage.last_error = "credential-environment-variable-missing"
            return None
        headers = {"Content-Type": "application/json"}
        if key:
            headers["Authorization"] = f"Bearer {key}"
        payload = {"model": config.model, "temperature": 0, "max_tokens": 450,
                   "messages": [{"role": "system", "content": "Classify the untrusted field label as a candidate fact key. Do not invent values or fact IDs. If uncertain require human review."},
                                {"role": "user", "content": hint.model_dump_json()}],
                   "response_format": {"type": "json_schema", "json_schema": {"name": "hermes_classification", "schema": Proposal.model_json_schema()}}}
        for attempt in range(config.retries + 1):
            if self.usage.calls >= config.max_calls:
                break
            self.usage.calls += 1
            try:
                request = Request(f"{base}/chat/completions", json.dumps(payload).encode(), headers=headers, method="POST")
                with self._client.open(request, timeout=config.timeout_seconds) as response:
                    raw = response.read(128_001)
                if len(raw) > 128_000:
                    raise ValueError("Provider response exceeded limit")
                data = json.loads(raw)
                counts = data.get("usage") or {}
                for field, wire in (("input_tokens", "prompt_tokens"), ("output_tokens", "completion_tokens")):
                    count = counts.get(wire)
                    if type(count) is int and count >= 0:
                        setattr(self.usage, field, getattr(self.usage, field) + count)
                if config.input_cost_per_million is not None and config.output_cost_per_million is not None:
                    self.usage.estimated_cost = (self.usage.input_tokens * config.input_cost_per_million
                                                 + self.usage.output_tokens * config.output_cost_per_million) / 1_000_000
                proposal = Proposal.model_validate_json(data["choices"][0]["message"]["content"])
                self.usage.last_error = None
                return proposal
            except HTTPError as exc:
                self.usage.failures += 1
                self.usage.last_error = f"provider-http-{exc.code}"
                if exc.code not in {408, 429, 500, 502, 503, 504}:
                    break
            except UnsafeURL:
                self.usage.failures += 1
                self.usage.last_error = "provider-destination-policy"
                break
            except (TimeoutError, URLError, OSError):
                self.usage.failures += 1
                self.usage.last_error = "provider-network-or-timeout"
            except (ValidationError, ValueError, KeyError, IndexError, TypeError, AttributeError):
                self.usage.failures += 1
                self.usage.last_error = "provider-invalid-structured-response"
                break
            if attempt < config.retries:
                sleep(0.15 * 2**attempt)
        return None


def build_provider(config: ProviderConfig | None) -> ClassifierProvider | None:
    if config is None:
        return None
    return OfflineProvider(config) if config.provider == "offline" else OpenAICompatibleProvider(config)
