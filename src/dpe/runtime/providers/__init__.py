"""Offline and HTTP generation adapters for the grounded runtime."""

import ipaddress
import json
import os
import time
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import HTTPRedirectHandler, Request, build_opener

from dpe.errors import DPEError


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def provider_external(name):
    if name == "mock":
        return False
    if name != "openai_compatible":
        return True
    host = urlparse(os.getenv("DPE_API_BASE") or "https://api.openai.com/v1").hostname
    if host == "localhost":
        return False
    try:
        return not ipaddress.ip_address(host).is_loopback
    except ValueError:
        return True


class ExternalProvider:
    def __init__(self, name, model=None):
        self.name = name
        self.external = provider_external(name)
        self.model = model or os.getenv("DPE_MODEL")
        if not self.model:
            raise DPEError("DPE_MODEL is required")
        if name == "anthropic":
            self.key = os.getenv("ANTHROPIC_API_KEY")
            self.url = "https://api.anthropic.com/v1/messages"
        else:
            self.key = os.getenv("DPE_API_KEY") or os.getenv("OPENAI_API_KEY")
            base = os.getenv("DPE_API_BASE") or "https://api.openai.com/v1"
            self.url = base.rstrip("/") + "/chat/completions"
        if not self.key:
            raise DPEError(f"{name}: missing API key")

    def generate(self, system, messages, max_tokens, temperature):
        self.usage = None
        body = dict(model=self.model, messages=messages, max_tokens=max_tokens,
                    temperature=temperature)
        headers = {"Content-Type": "application/json"}
        if self.name == "anthropic":
            body["system"] = system
            headers.update({"x-api-key": self.key, "anthropic-version": "2023-06-01"})
        else:
            body["messages"] = [{"role": "system", "content": system}, *messages]
            headers["Authorization"] = f"Bearer {self.key}"
        request = Request(self.url, json.dumps(body).encode(), headers=headers)
        for attempt in range(3):
            try:
                with build_opener(NoRedirect()).open(request, timeout=60) as response:
                    payload = json.load(response)
                if self.name == "anthropic":
                    answer = "".join(block["text"] for block in payload["content"]
                                     if block["type"] == "text")
                else:
                    answer = payload["choices"][0]["message"]["content"]
                if not isinstance(answer, str) or not answer.strip():
                    raise ValueError
                self.usage = payload.get("usage")
                return answer
            except HTTPError as exc:
                with exc:
                    if attempt < 2 and (exc.code == 429 or 500 <= exc.code < 600):
                        time.sleep(2 ** attempt)
                        continue
                    message = str(exc.reason)
                    try:
                        detail = json.load(exc)["error"]["message"]
                        if isinstance(detail, str):
                            message = detail
                    except (KeyError, TypeError, ValueError):
                        pass
                    raise DPEError(f"{self.name} HTTP {exc.code}: "
                                   + message.replace(self.key, "[redacted]")) from None
            except (URLError, TimeoutError, OSError):
                raise DPEError(f"{self.name}: connection failed") from None
            except (ValueError, TypeError, IndexError, KeyError):
                raise DPEError(f"{self.name}: invalid response") from None


class MockProvider:
    name = model = "mock"
    external = False
    plain_text = False

    def __init__(self):
        self.calls = 0
        self.positions = {}
        script = os.getenv("MOCK_SCRIPT")
        try:
            self.script = json.loads(Path(script).read_text()) if script else {}
            if not isinstance(self.script, dict):
                raise ValueError
        except (OSError, ValueError):
            raise DPEError("MOCK_SCRIPT: invalid script file") from None

    def generate(self, system, messages, max_tokens, temperature):
        """Use plain questions for eval baselines and JSON for grounded turns."""
        self.calls += 1
        if self.plain_text:
            question = next(m["content"] for m in reversed(messages) if m["role"] == "user")
        else:
            turn = next(json.loads(m["content"]) for m in reversed(messages)
                        if m["role"] == "user" and m["content"].startswith('{"question"'))
            question = turn["question"]
        for key, output in self.script.items():
            if key.casefold() in question.casefold():
                if isinstance(output, list) and output:
                    index = self.positions.get(key, 0)
                    self.positions[key] = index + 1
                    output = output[min(index, len(output) - 1)]
                return output if isinstance(output, str) else json.dumps(output)
        if self.plain_text:
            return "No scripted answer is available."
        evidence = turn["evidence"][:3]
        answer = " ".join(item["text"] for item in evidence)
        return json.dumps(dict(answer=answer or "There is too little evidence to draw on.",
                               evidence_ids=[item["id"] for item in evidence],
                               quotes=[], inferred=False))


def select_provider(name=None, *, model=None):
    name = name or os.getenv("DPE_PROVIDER") or "mock"
    if name == "mock":
        return MockProvider()
    if name in {"openai_compatible", "anthropic"}:
        return ExternalProvider(name, model)
    raise DPEError(f"provider: unknown provider {name}")
