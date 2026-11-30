"""Opt-in OpenAI-compatible HTTP client using only the standard library."""

import http.client
import json
import math
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

_RETRYABLE = {408, 429, 500, 502, 503, 504}
_MAX_BODY = 8 * 1024 * 1024


class OpenAIError(RuntimeError):
    """Safe error metadata with no request, response body or credential."""

    def __init__(self, category, status=None):
        self.category = category
        self.status = status
        super().__init__(f"Model request failed ({category}" + (f", HTTP {status})" if status else ")"))


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


@dataclass(frozen=True)
class TokenUsage:
    input_tokens: int
    output_tokens: int
    total_tokens: int


@dataclass(frozen=True)
class FunctionCall:
    id: str
    name: str
    arguments: dict


@dataclass(frozen=True)
class ModelResult:
    text: str
    calls: tuple[FunctionCall, ...]
    usage: TokenUsage | None
    response_id: str | None


def estimate_tokens(text):
    """Rough offline estimate, independent of any model tokenizer."""
    return len(re.findall(r"[A-Za-z0-9_]{1,4}|[^\sA-Za-z0-9_]", text))


def _parse_result(payload, responses):
    if not isinstance(payload, dict):
        raise ValueError
    usage = payload.get("usage")
    counts = None
    if usage is not None:
        names = ("input_tokens", "output_tokens") if responses else ("prompt_tokens", "completion_tokens")
        input_tokens, output_tokens = (usage[name] for name in names)
        total = usage.get("total_tokens", input_tokens + output_tokens)
        if any(type(value) is not int or value < 0 for value in (input_tokens, output_tokens, total)):
            raise ValueError
        counts = TokenUsage(input_tokens, output_tokens, total)
    texts, calls = [], []
    if responses:
        for item in payload["output"]:
            if item["type"] == "message":
                texts.extend(part["text"] for part in item["content"] if part["type"] == "output_text")
            elif item["type"] == "function_call":
                calls.append((item["call_id"], item["name"], item["arguments"]))
    else:
        message = payload["choices"][0]["message"]
        if message.get("content") is not None:
            texts.append(message["content"])
        for call in message.get("tool_calls") or ():
            if call["type"] == "function":
                calls.append((call["id"], call["function"]["name"], call["function"]["arguments"]))
    functions = []
    for identifier, name, arguments in calls:
        arguments = json.loads(arguments)
        if not isinstance(arguments, dict) or not isinstance(identifier, str) or not isinstance(name, str):
            raise ValueError
        functions.append(FunctionCall(identifier, name, arguments))
    response_id = payload.get("id")
    if response_id is not None and not isinstance(response_id, str):
        raise ValueError
    return ModelResult("".join(texts), tuple(functions), counts, response_id)


class OpenAIClient:
    def __init__(self, api_key=None, *, base_url="https://api.openai.com/v1", timeout=30,
                 retries=2, backoff=0.5, opener=None, sleep=time.sleep):
        parsed = urllib.parse.urlsplit(base_url)
        if (parsed.scheme != "https" or not parsed.hostname or parsed.username is not None
                or parsed.password is not None or parsed.query or parsed.fragment):
            raise ValueError("Expected an HTTPS API base URL without credentials, query or fragment")
        if (not math.isfinite(timeout) or timeout <= 0 or type(retries) is not int
                or not 0 <= retries <= 10 or not math.isfinite(backoff) or backoff < 0):
            raise ValueError("Invalid request limits")
        self._api_key = api_key if api_key is not None else os.environ.get("OPENAI_API_KEY")
        self._base = base_url.rstrip("/")
        self._timeout = timeout
        self._retries = retries
        self._backoff = backoff
        self._opener = opener or urllib.request.build_opener(_NoRedirect())
        self._sleep = sleep

    def chat_completions(self, model, messages, *, tools=None, **options):
        return self._request("chat/completions", {"model": model, "messages": messages, **options}, tools)

    def responses(self, model, input, *, tools=None, **options):
        return self._request("responses", {"model": model, "input": input, **options}, tools)

    def _request(self, endpoint, payload, tools):
        key = self._api_key
        if not isinstance(key, str) or not key or any(not 33 <= ord(char) <= 126 for char in key):
            raise OpenAIError("credentials")
        if tools is not None:
            payload["tools"] = tools
        if payload.get("stream"):
            raise OpenAIError("unsupported_stream")
        try:
            body = json.dumps(payload, allow_nan=False).encode("utf-8")
        except (ValueError, TypeError, OverflowError, RecursionError):
            raise OpenAIError("invalid_request") from None
        request = urllib.request.Request(
            f"{self._base}/{endpoint}", data=body, method="POST",
            headers={"Authorization": f"Bearer {key}", "Content-Type": "application/json"},
        )
        for attempt in range(self._retries + 1):
            try:
                with self._opener.open(request, timeout=self._timeout) as response:
                    raw = response.read(_MAX_BODY + 1)
            except urllib.error.HTTPError as exc:
                status = exc.code
                exc.close()
                error = OpenAIError("http", status)
                retryable = status in _RETRYABLE
            except (OSError, http.client.HTTPException):
                error = OpenAIError("transport")
                retryable = True
            else:
                if len(raw) > _MAX_BODY:
                    raise OpenAIError("response_too_large")
                try:
                    return _parse_result(json.loads(raw), endpoint == "responses")
                except (ValueError, KeyError, IndexError, TypeError, AttributeError, RecursionError):
                    raise OpenAIError("invalid_response") from None
            if not retryable or attempt == self._retries:
                raise error
            self._sleep(min(30, self._backoff * 2 ** attempt))
