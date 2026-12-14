"""Optional LLM API call for the reasoned report experiment.

Env:
  AI_LEGAL_LLM_API_KEY   (required to call)
  AI_LEGAL_LLM_PROVIDER  anthropic | openai  (default: anthropic)
  AI_LEGAL_LLM_MODEL     model id (default depends on provider)
  AI_LEGAL_LLM_BASE_URL  optional OpenAI-compatible base URL
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Dict, Optional, Tuple

from .validate_llm_reasoned_report import validate_llm_reasoned_report

DEFAULT_ANTHROPIC_MODEL = "claude-sonnet-4-20250514"
DEFAULT_OPENAI_MODEL = "gpt-4.1"


def _env(name: str, default: str = "") -> str:
    return (os.environ.get(name) or default).strip()


def extract_json_object(text: str) -> Dict[str, Any]:
    """Parse a JSON object from model text (tolerates accidental fences)."""
    raw = (text or "").strip()
    if not raw:
        raise ValueError("empty model response")
    fence = re.search(r"```(?:json)?\s*([\s\S]*?)\s*```", raw)
    if fence:
        raw = fence.group(1).strip()
    try:
        obj = json.loads(raw)
    except json.JSONDecodeError:
        start = raw.find("{")
        end = raw.rfind("}")
        if start < 0 or end <= start:
            raise
        obj = json.loads(raw[start : end + 1])
    if not isinstance(obj, dict):
        raise ValueError("model response JSON root must be an object")
    return obj


def _http_json(url: str, headers: Dict[str, str], payload: Dict[str, Any], timeout: int = 180) -> Dict[str, Any]:
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers=headers, method="POST")
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"LLM HTTP {e.code}: {detail[:800]}") from e
    return json.loads(body)


def call_anthropic(system: str, user: str, *, api_key: str, model: str) -> str:
    payload = {
        "model": model,
        "max_tokens": 8192,
        "temperature": 0,
        "system": system,
        "messages": [{"role": "user", "content": user}],
    }
    headers = {
        "content-type": "application/json",
        "x-api-key": api_key,
        "anthropic-version": "2023-06-01",
    }
    resp = _http_json("https://api.anthropic.com/v1/messages", headers, payload)
    parts = []
    for block in resp.get("content") or []:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(block.get("text") or "")
    return "\n".join(parts).strip()


def call_openai(system: str, user: str, *, api_key: str, model: str, base_url: str = "") -> str:
    base = (base_url or "https://api.openai.com/v1").rstrip("/")
    payload = {
        "model": model,
        "temperature": 0,
        "response_format": {"type": "json_object"},
        "messages": [
            {"role": "system", "content": system},
            {"role": "user", "content": user},
        ],
    }
    headers = {
        "content-type": "application/json",
        "authorization": f"Bearer {api_key}",
    }
    resp = _http_json(f"{base}/chat/completions", headers, payload)
    choices = resp.get("choices") or []
    if not choices:
        raise RuntimeError("OpenAI response missing choices")
    return str((choices[0].get("message") or {}).get("content") or "").strip()


def _call_provider(
    *,
    system_prompt: str,
    user: str,
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
) -> str:
    key = (api_key if api_key is not None else _env("AI_LEGAL_LLM_API_KEY")).strip()
    if not key:
        raise RuntimeError(
            "AI_LEGAL_LLM_API_KEY is not set. Build the pack and paste manually, "
            "or set the key to auto-call."
        )
    prov = (provider or _env("AI_LEGAL_LLM_PROVIDER", "anthropic")).lower()
    if prov in ("anthropic", "claude"):
        mdl = model or _env("AI_LEGAL_LLM_MODEL", DEFAULT_ANTHROPIC_MODEL)
        return call_anthropic(system_prompt, user, api_key=key, model=mdl)
    if prov in ("openai", "openai-compatible"):
        mdl = model or _env("AI_LEGAL_LLM_MODEL", DEFAULT_OPENAI_MODEL)
        base = _env("AI_LEGAL_LLM_BASE_URL")
        return call_openai(system_prompt, user, api_key=key, model=mdl, base_url=base)
    raise RuntimeError(f"Unsupported AI_LEGAL_LLM_PROVIDER: {prov}")


def call_llm_reasoned_report(
    *,
    system_prompt: str,
    review_input: Dict[str, Any],
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Call the configured LLM and return (validated_obj, raw_text).

    Raises RuntimeError if the key is missing or validation fails.
    """
    user = (
        "Return ONLY JSON matching schema llm_reasoned_report_v1.\n"
        "<evidence>\n"
        + json.dumps(review_input, ensure_ascii=False)
        + "\n</evidence>"
    )
    raw = _call_provider(
        system_prompt=system_prompt,
        user=user,
        api_key=api_key,
        provider=provider,
        model=model,
    )
    parsed = extract_json_object(raw)
    obj, errors = validate_llm_reasoned_report(parsed, pack_input=review_input)
    if errors:
        raise RuntimeError("LLM output failed validation: " + "; ".join(errors))
    return obj, raw


def call_llm_advocate_opinion(
    *,
    system_prompt: str,
    review_input: Dict[str, Any],
    api_key: Optional[str] = None,
    provider: Optional[str] = None,
    model: Optional[str] = None,
) -> Tuple[Dict[str, Any], str]:
    """Call the configured LLM for advocate_opinion_v2; return (validated_obj, raw_text)."""
    from .validate_advocate_opinion import validate_advocate_opinion

    user = (
        "Return ONLY JSON matching schema advocate_opinion_v2.\n"
        "<evidence>\n"
        + json.dumps(review_input, ensure_ascii=False)
        + "\n</evidence>"
    )
    raw = _call_provider(
        system_prompt=system_prompt,
        user=user,
        api_key=api_key,
        provider=provider,
        model=model,
    )
    parsed = extract_json_object(raw)
    obj, errors = validate_advocate_opinion(parsed, pack_input=review_input)
    if errors:
        raise RuntimeError("LLM output failed validation: " + "; ".join(errors))
    return obj, raw
