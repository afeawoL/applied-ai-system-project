"""
LLM clients for the music agent (standard library only).

The agent needs one method: generate_json(prompt, schema, system) -> dict.
Two backends implement it:

- GeminiClient:      Google's Gemini API (needs GEMINI_API_KEY).
- OpenAICompatClient: any local server with an OpenAI-style /v1/chat/completions
                      endpoint and JSON-schema output: Ollama, llama.cpp's
                      llama-server, LM Studio, vLLM.

Choose with LLM_PROVIDER=gemini|ollama|llamacpp|offline (or the CLI's --provider).
Schemas are written once in standard JSON Schema; the Gemini client converts
them to Gemini's dialect. Every failure is raised as LLMError, so the agent can
fall back to its offline planner instead of crashing.
"""

import json
import logging
import os
import re
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, Optional

log = logging.getLogger(__name__)

ENV_FILE = Path(__file__).resolve().parent.parent / ".env"
RETRYABLE_STATUS = {429, 500, 502, 503, 504}
MAX_RETRY_DELAY = 60  # seconds

PROVIDERS = {
    # name: (default base URL, default model)
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-flash-latest"),
    "ollama": ("http://localhost:11434/v1", "qwen2.5:7b"),
    "llamacpp": ("http://localhost:8080/v1", "local"),  # llama-server ignores the name
}


class LLMError(RuntimeError):
    """The model could not be reached or returned something unusable."""


def load_env(path: Path = ENV_FILE) -> None:
    """Copies KEY=VALUE lines from .env into os.environ; real environment variables win."""
    if not path.exists():
        return
    for line in path.read_text().splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip("\"'"))


class LLMClient:
    """Shared HTTP, retry and JSON-parsing logic. Subclasses build requests."""

    provider = "base"

    def __init__(self, model: str, base_url: str, timeout: float, max_retries: int = 3):
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.max_retries = max_retries
        self.calls = 0  # successful requests, reported in traces

    @property
    def name(self) -> str:
        return f"{self.provider} ({self.model})"

    def generate_json(self, prompt: str, schema: Dict, system: Optional[str] = None,
                      temperature: float = 0.2) -> Dict:
        """Asks for JSON that follows `schema` and returns it parsed."""
        text = self._complete(prompt, schema, system, temperature)
        # Some local models wrap JSON in ```json fences despite the schema
        text = re.sub(r"^\s*```(?:json)?\s*|\s*```\s*$", "", text)
        try:
            data = json.loads(text)
        except json.JSONDecodeError:
            raise LLMError(f"model returned invalid JSON: {text[:200]!r}") from None
        if not isinstance(data, dict):
            raise LLMError(f"model returned {type(data).__name__}, expected a JSON object")
        return data

    def _complete(self, prompt: str, schema: Dict, system: Optional[str],
                  temperature: float) -> str:
        raise NotImplementedError

    def _post(self, url: str, body: Dict, headers: Dict[str, str]) -> Dict:
        request = urllib.request.Request(
            url, data=json.dumps(body).encode(),
            headers={"Content-Type": "application/json", **headers}, method="POST",
        )
        for attempt in range(self.max_retries + 1):
            try:
                with urllib.request.urlopen(request, timeout=self.timeout) as response:
                    data = json.load(response)
                self.calls += 1
                return data
            except urllib.error.HTTPError as error:
                detail = error.read().decode(errors="replace")
                if error.code in RETRYABLE_STATUS and attempt < self.max_retries:
                    delay = _retry_delay(detail, attempt)
                    log.warning("%s HTTP %s, retrying in %.0fs", self.provider, error.code, delay)
                    time.sleep(delay)
                    continue
                raise LLMError(f"{self.provider} HTTP {error.code}: {_short(detail)}") from None
            except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
                # A timeout already cost `timeout` seconds, so retry it only once
                if attempt < min(self.max_retries, 1):
                    log.warning("Could not reach %s (%s), retrying", self.provider, error)
                    time.sleep(2 ** attempt)
                    continue
                raise LLMError(f"could not reach {self.provider} at {self.base_url}: {error}") from None
        raise LLMError(f"{self.provider} request failed")


class GeminiClient(LLMClient):
    """Google Gemini via the generateContent REST endpoint."""

    provider = "gemini"

    def __init__(self, api_key: str, model: str = PROVIDERS["gemini"][1],
                 base_url: str = PROVIDERS["gemini"][0], timeout: float = 90):
        if not api_key:
            raise ValueError("a Gemini API key is required (set GEMINI_API_KEY)")
        super().__init__(model, base_url, timeout)
        self.api_key = api_key

    def _complete(self, prompt, schema, system, temperature):
        body = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": to_gemini_schema(schema),
                "temperature": temperature,
            },
        }
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        data = self._post(f"{self.base_url}/models/{self.model}:generateContent", body,
                          {"X-goog-api-key": self.api_key})
        candidates = data.get("candidates") or []
        if not candidates:
            reason = data.get("promptFeedback", {}).get("blockReason", "no candidates")
            raise LLMError(f"Gemini returned no answer ({reason})")
        parts = candidates[0].get("content", {}).get("parts", [])
        text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
        if not text.strip():
            raise LLMError(f"Gemini returned an empty answer "
                           f"(finishReason={candidates[0].get('finishReason', 'unknown')})")
        return text


class OpenAICompatClient(LLMClient):
    """A local model behind an OpenAI-style server (Ollama, llama.cpp, LM Studio)."""

    def __init__(self, provider: str, model: str, base_url: str, timeout: float = 300):
        super().__init__(model, base_url, timeout)
        self.provider = provider

    def _complete(self, prompt, schema, system, temperature):
        messages = [{"role": "system", "content": system}] if system else []
        messages.append({"role": "user", "content": prompt})
        body = {
            "model": self.model,
            "messages": messages,
            "temperature": temperature,
            "stream": False,
            # Constrained decoding: the server only lets the model emit schema-valid JSON
            "response_format": {
                "type": "json_schema",
                "json_schema": {"name": "response", "strict": True, "schema": schema},
            },
        }
        data = self._post(f"{self.base_url}/chat/completions", body,
                          {"Authorization": "Bearer local"})
        try:
            text = data["choices"][0]["message"]["content"] or ""
        except (KeyError, IndexError, TypeError):
            raise LLMError(f"{self.provider} returned an unexpected response: {str(data)[:200]}") from None
        if not text.strip():
            raise LLMError(f"{self.provider} returned an empty answer")
        return text


def to_gemini_schema(schema: Dict) -> Dict:
    """Converts standard JSON Schema to Gemini's dialect (uppercase types, `nullable`)."""
    out = {}
    kind = schema.get("type")
    if isinstance(kind, list):  # ["boolean", "null"] -> BOOLEAN + nullable
        if "null" in kind:
            out["nullable"] = True
        kind = next(k for k in kind if k != "null")
    if kind:
        out["type"] = kind.upper()
    for key in ("enum", "description", "required", "minimum", "maximum", "minItems", "maxItems"):
        if key in schema:
            out[key] = schema[key]
    if "properties" in schema:
        out["properties"] = {k: to_gemini_schema(v) for k, v in schema["properties"].items()}
        out["propertyOrdering"] = list(schema["properties"])  # answer fields in this order
    if "items" in schema:
        out["items"] = to_gemini_schema(schema["items"])
    return out


def _retry_delay(detail: str, attempt: int) -> float:
    """Uses the server's suggested retryDelay when given, else exponential backoff."""
    match = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', detail)
    delay = float(match.group(1)) + 1 if match else 2.0 * 2 ** attempt
    return min(delay, MAX_RETRY_DELAY)


def _short(text: str, limit: int = 300) -> str:
    """Pulls the human-readable message out of an error body, if there is one."""
    try:
        return json.loads(text)["error"]["message"][:limit]
    except (ValueError, KeyError, TypeError):
        return text[:limit]


def client_from_env(provider: Optional[str] = None, model: Optional[str] = None) -> Optional[LLMClient]:
    """Builds the configured client, or returns None when no backend is configured.

    Settings (environment or .env): LLM_PROVIDER, LLM_MODEL, LLM_BASE_URL,
    GEMINI_API_KEY (GEMINI_MODEL is also accepted for the Gemini model).
    With no LLM_PROVIDER, Gemini is used if a key is present.
    """
    load_env()
    provider = (provider or os.environ.get("LLM_PROVIDER", "")).strip().lower()
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if provider == "offline":
        return None
    if not provider:
        if not api_key:
            return None
        provider = "gemini"
    if provider not in PROVIDERS:
        raise ValueError(f"unknown LLM provider {provider!r}; choose from {', '.join(PROVIDERS)}")

    default_url, default_model = PROVIDERS[provider]
    # LLM_MODEL and LLM_BASE_URL belong to the configured provider: when --provider
    # picks a different one, ignore them (otherwise "qwen2.5:7b" would be sent to Gemini)
    same_provider = provider == os.environ.get("LLM_PROVIDER", "").strip().lower()
    env_model = os.environ.get("LLM_MODEL", "").strip() if same_provider else ""
    base_url = (os.environ.get("LLM_BASE_URL", "").strip() if same_provider else "") or default_url
    if provider == "gemini":
        model = model or os.environ.get("GEMINI_MODEL", "").strip() or env_model or default_model
        return GeminiClient(api_key, model.strip(), base_url)
    model = model or env_model or default_model
    return OpenAICompatClient(provider, model.strip(), base_url)
