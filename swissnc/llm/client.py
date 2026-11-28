"""Thin, replaceable model adapter.

* Key: ANTHROPIC_API_KEY (or an `ant auth login` profile) - never stored in the repo.
* Model: SWISSNC_MODEL env var, default claude-fable-5-1. Swap the model by changing
  the env var; nothing else in the pipeline depends on the model id.
* Every call returns validated Pydantic output via structured outputs
  (output_config.format = json_schema), so downstream code never parses prose.
* Refusal fallbacks are enabled by default (server-side, category routed) so a
  safety-classifier decline on the primary model does not kill a job.
"""
from __future__ import annotations

import base64
import copy
import json
import mimetypes
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, TypeVar

from pydantic import BaseModel

T = TypeVar("T", bound=BaseModel)

DEFAULT_MODEL = "claude-fable-5-1"
FALLBACK_BETA = "server-side-fallback-2026-07-01"


@dataclass
class Usage:
    calls: int = 0
    input_tokens: int = 0
    output_tokens: int = 0
    cache_read: int = 0
    cache_write: int = 0
    seconds: float = 0.0
    log: list[dict] = field(default_factory=list)

    def add(self, name: str, resp: Any, dt: float):
        u = getattr(resp, "usage", None)
        self.calls += 1
        self.seconds += dt
        if u:
            self.input_tokens += getattr(u, "input_tokens", 0) or 0
            self.output_tokens += getattr(u, "output_tokens", 0) or 0
            self.cache_read += getattr(u, "cache_read_input_tokens", 0) or 0
            self.cache_write += getattr(u, "cache_creation_input_tokens", 0) or 0
        self.log.append({"call": name, "model": getattr(resp, "model", None), "seconds": round(dt, 1),
                         "input": getattr(u, "input_tokens", None), "output": getattr(u, "output_tokens", None),
                         "stop": getattr(resp, "stop_reason", None)})


class ModelRefused(RuntimeError):
    pass


def _strict_schema(schema: dict) -> dict:
    """Make a pydantic JSON schema acceptable to structured outputs: every object gets
    additionalProperties=false and all properties required; unsupported keywords removed."""
    schema = copy.deepcopy(schema)
    drop = {"minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum", "format", "default", "title",
            "minLength", "maxLength", "pattern", "minItems", "maxItems"}

    def walk(node):
        if isinstance(node, dict):
            for k in list(node.keys()):
                if k in drop:
                    node.pop(k)
            if node.get("type") == "object" and "properties" in node:
                node["additionalProperties"] = False
                node["required"] = list(node["properties"].keys())
            for v in node.values():
                walk(v)
        elif isinstance(node, list):
            for v in node:
                walk(v)

    walk(schema)
    return schema


def file_block(path: Path) -> dict:
    """Content block for a drawing file: PDF as document, images as image."""
    data = base64.standard_b64encode(path.read_bytes()).decode("ascii")
    mt, _ = mimetypes.guess_type(str(path))
    if path.suffix.lower() == ".pdf":
        return {"type": "document", "source": {"type": "base64", "media_type": "application/pdf", "data": data},
                "title": path.name}
    if mt and mt.startswith("image/"):
        return {"type": "image", "source": {"type": "base64", "media_type": mt, "data": data}}
    return {"type": "text", "text": f"--- file {path.name} ---\n{path.read_text(errors='replace')[:200000]}"}


class LLM:
    def __init__(self, model: str | None = None, api_key: str | None = None, effort: str = "high",
                 log: Callable[[str], None] | None = None, timeout: float = 1800.0):
        import anthropic
        self.model = model or os.environ.get("SWISSNC_MODEL", DEFAULT_MODEL)
        self.effort = effort
        self.usage = Usage()
        self.log = log or (lambda s: None)
        kw = {"timeout": timeout, "max_retries": 3}
        if api_key:
            kw["api_key"] = api_key
        self.client = anthropic.Anthropic(**kw)
        self._fallbacks_ok = True

    @staticmethod
    def configured() -> bool:
        return bool(os.environ.get("ANTHROPIC_API_KEY") or os.environ.get("ANTHROPIC_AUTH_TOKEN"))

    def _create(self, name: str, **params):
        """One request with structured output, streaming for headroom, fallbacks on."""
        import anthropic
        t0 = time.time()
        params.setdefault("max_tokens", 64000)
        base = dict(params, model=self.model)
        try:
            if self._fallbacks_ok:
                with self.client.beta.messages.stream(betas=[FALLBACK_BETA], fallbacks="default", **base) as s:
                    resp = s.get_final_message()
            else:
                with self.client.beta.messages.stream(**base) as s:
                    resp = s.get_final_message()
        except anthropic.BadRequestError as e:
            msg = str(e)
            if self._fallbacks_ok and "fallback" in msg.lower():
                self.log(f"[llm] fallbacks not accepted for {self.model}; retrying without: {msg[:120]}")
                self._fallbacks_ok = False
                return self._create(name, **params)
            raise
        dt = time.time() - t0
        self.usage.add(name, resp, dt)
        self.log(f"[llm] {name}: {resp.model} {dt:.0f}s in={resp.usage.input_tokens} out={resp.usage.output_tokens} stop={resp.stop_reason}")
        if resp.stop_reason == "refusal":
            det = getattr(resp, "stop_details", None)
            raise ModelRefused(f"model declined ({getattr(det, 'category', '?')}): {getattr(det, 'explanation', '')}")
        if resp.stop_reason == "max_tokens":
            raise RuntimeError(f"{name}: output truncated at max_tokens")
        return resp

    def structured(self, name: str, schema: type[T], system: str, content: list[dict], effort: str | None = None) -> T:
        js = _strict_schema(schema.model_json_schema())
        resp = self._create(
            name, system=system, messages=[{"role": "user", "content": content}],
            output_config={"effort": effort or self.effort, "format": {"type": "json_schema", "schema": js}},
        )
        text = next(b.text for b in resp.content if b.type == "text")
        return schema.model_validate(json.loads(text))

    def text(self, name: str, system: str, content: list[dict], effort: str | None = None) -> str:
        resp = self._create(name, system=system, messages=[{"role": "user", "content": content}],
                            output_config={"effort": effort or self.effort})
        return "".join(b.text for b in resp.content if b.type == "text")
