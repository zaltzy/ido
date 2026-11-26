"""Local, provider-independent text generation.

The legacy must not depend on any company or model. Generation is an
optional enhancement: with ``backend = "none"`` every feature still works
in *extractive* mode (original material only, no generated interpretation).

Backends (all local and free):
  * ``ollama``            — Ollama HTTP API (http://127.0.0.1:11434)
  * ``openai-compatible`` — any local server speaking the OpenAI chat API
                            (llama.cpp server, LM Studio, vLLM, LocalAI...)
  * ``none``              — no generation
Only the Python standard library is used for HTTP.
"""
from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Protocol

from .core import Vault


class Backend(Protocol):
    name: str
    model: str

    def available(self) -> bool: ...
    def generate(self, system: str, prompt: str) -> str: ...


class NoBackend:
    name = "none"
    model = "none"

    def available(self) -> bool:
        return False

    def generate(self, system: str, prompt: str) -> str:
        return ""


class OllamaBackend:
    name = "ollama"

    def __init__(self, model: str, host: str = "http://127.0.0.1:11434", timeout: float = 120):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout
        self._ok: bool | None = None

    def available(self) -> bool:
        if self._ok is None:
            try:
                with urllib.request.urlopen(f"{self.host}/api/tags", timeout=2) as r:
                    tags = json.load(r)
                self._ok = any(m.get("name", "").split(":")[0] == self.model.split(":")[0]
                               for m in tags.get("models", []))
            except (urllib.error.URLError, OSError, ValueError):
                self._ok = False
        return self._ok

    def generate(self, system: str, prompt: str) -> str:
        body = json.dumps({"model": self.model, "system": system, "prompt": prompt,
                           "stream": False, "options": {"temperature": 0.4}}).encode()
        req = urllib.request.Request(f"{self.host}/api/generate", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r).get("response", "")


class OpenAICompatibleBackend:
    name = "openai-compatible"

    def __init__(self, model: str, host: str = "http://127.0.0.1:8080", timeout: float = 120):
        self.model, self.host, self.timeout = model, host.rstrip("/"), timeout
        self._ok: bool | None = None

    def available(self) -> bool:
        if self._ok is None:
            try:
                with urllib.request.urlopen(f"{self.host}/v1/models", timeout=2):
                    self._ok = True
            except (urllib.error.URLError, OSError):
                self._ok = False
        return self._ok

    def generate(self, system: str, prompt: str) -> str:
        body = json.dumps({"model": self.model, "temperature": 0.4, "messages": [
            {"role": "system", "content": system}, {"role": "user", "content": prompt}]}).encode()
        req = urllib.request.Request(f"{self.host}/v1/chat/completions", data=body,
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=self.timeout) as r:
            return json.load(r)["choices"][0]["message"]["content"]


class ScriptedBackend:
    """Deterministic backend for tests and evaluation fixtures."""
    name = "scripted"

    def __init__(self, reply: str = "", model: str = "scripted"):
        self.reply, self.model = reply, model

    def available(self) -> bool:
        return True

    def generate(self, system: str, prompt: str) -> str:
        return self.reply


def backend_from_config(vault: Vault) -> Backend:
    cfg = vault.config().get("inference", {})
    kind = cfg.get("backend", "none")
    if kind == "ollama" and cfg.get("model"):
        return OllamaBackend(cfg["model"], cfg.get("host", "http://127.0.0.1:11434"))
    if kind == "openai-compatible" and cfg.get("model"):
        return OpenAICompatibleBackend(cfg["model"], cfg.get("host", "http://127.0.0.1:8080"))
    return NoBackend()
