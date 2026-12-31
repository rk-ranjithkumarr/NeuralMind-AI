import json
import re
import threading
import time
from typing import Any, Generator
from openai import OpenAI
from ..config import settings
from ..db import get_setting


class ProviderUnavailable(RuntimeError):
    """Raised when no LLM provider key or endpoint is configured."""


def _sanitize_error(err: Exception) -> str:
    msg = str(err)
    if settings.openai_api_key:
        msg = msg.replace(settings.openai_api_key, "[REDACTED]")
    msg = re.sub(r"sk-[A-Za-z0-9_\-]{8,}", "[REDACTED_KEY]", msg)
    msg = re.sub(r"Bearer\s+[A-Za-z0-9_\-\.]+", "Bearer [REDACTED]", msg, flags=re.IGNORECASE)
    return msg[:400]


def resolve_provider_config() -> dict[str, Any]:
    saved = get_setting("app_settings", {}) or {}
    base_url = (saved.get("api_base_url") or settings.openai_base_url or "").strip()
    model = (saved.get("model") or settings.openai_model or "gpt-4o-mini").strip()
    timeout_s = float(saved.get("agent_timeout_s") or settings.agent_timeout_s)
    return {
        "api_key": settings.openai_api_key,
        "base_url": base_url or None,
        "model": model,
        "timeout_s": max(5.0, min(timeout_s, 180.0)),
    }


def client(timeout_s: float | None = None) -> OpenAI:
    cfg = resolve_provider_config()
    if not cfg["api_key"] and not cfg["base_url"]:
        raise ProviderUnavailable(
            "No LLM provider is configured. Add OPENAI_API_KEY to your .env file "
            "(or configure a local OpenAI-compatible base URL in Settings). "
            "Local document indexing, RAG search, data profiling, and static code analysis remain available."
        )
    api_key = cfg["api_key"] or "local-no-key"
    kwargs: dict[str, Any] = {
        "api_key": api_key,
        "timeout": timeout_s or cfg["timeout_s"],
        "max_retries": settings.max_retries,
    }
    if cfg["base_url"]:
        kwargs["base_url"] = cfg["base_url"]
    return OpenAI(**kwargs)


def is_provider_ready() -> bool:
    cfg = resolve_provider_config()
    return bool(cfg["api_key"] or cfg["base_url"])


def answer(
    messages: list[dict[str, str]],
    model: str | None = None,
    temperature: float = 0.4,
    max_tokens: int = 1200,
    timeout_s: float | None = None,
) -> dict[str, Any]:
    cfg = resolve_provider_config()
    started = time.perf_counter()
    try:
        response = client(timeout_s=timeout_s).chat.completions.create(
            model=(model or cfg["model"]).strip(),
            messages=messages,
            temperature=max(0.0, min(float(temperature), 2.0)),
            max_tokens=max(64, min(int(max_tokens), 4096)),
        )
    except ProviderUnavailable:
        raise
    except Exception as exc:
        raise RuntimeError(f"LLM provider error: {_sanitize_error(exc)}") from exc

    text = response.choices[0].message.content or ""
    usage = response.usage
    return {
        "content": text,
        "model": getattr(response, "model", model or cfg["model"]),
        "latency_ms": round((time.perf_counter() - started) * 1000),
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
        "total_tokens": usage.total_tokens if usage else 0,
    }


def structured_json(
    messages: list[dict[str, str]],
    model: str | None = None,
    temperature: float = 0.1,
    max_tokens: int = 800,
    timeout_s: float | None = None,
) -> tuple[dict[str, Any], dict[str, int]]:
    """Request JSON output from the LLM and parse it safely, returning (parsed, usage)."""
    cfg = resolve_provider_config()
    try:
        response = client(timeout_s=timeout_s).chat.completions.create(
            model=(model or cfg["model"]).strip(),
            messages=messages,
            temperature=max(0.0, min(float(temperature), 1.0)),
            max_tokens=max(128, min(int(max_tokens), 2048)),
            response_format={"type": "json_object"},
        )
    except ProviderUnavailable:
        raise
    except Exception as exc:
        raise RuntimeError(f"LLM JSON error: {_sanitize_error(exc)}") from exc

    raw = (response.choices[0].message.content or "").strip()
    usage = response.usage
    usage_dict = {
        "prompt_tokens": usage.prompt_tokens if usage else 0,
        "completion_tokens": usage.completion_tokens if usage else 0,
        "total_tokens": usage.total_tokens if usage else 0,
    }
    try:
        return json.loads(raw), usage_dict
    except json.JSONDecodeError:
        match = re.search(r"\{.*\}", raw, re.DOTALL)
        if match:
            try:
                return json.loads(match.group(0)), usage_dict
            except json.JSONDecodeError:
                pass
    return {}, usage_dict


def stream_answer(
    messages: list[dict[str, str]],
    model: str | None = None,
    temperature: float = 0.4,
    max_tokens: int = 1200,
    cancel_event: threading.Event | None = None,
    timeout_s: float | None = None,
) -> Generator[dict[str, Any], None, None]:
    """Yield token deltas and a final usage event if supported by the provider."""
    cfg = resolve_provider_config()
    started = time.perf_counter()
    try:
        stream = client(timeout_s=timeout_s).chat.completions.create(
            model=(model or cfg["model"]).strip(),
            messages=messages,
            temperature=max(0.0, min(float(temperature), 2.0)),
            max_tokens=max(64, min(int(max_tokens), 4096)),
            stream=True,
            stream_options={"include_usage": True},
        )
    except ProviderUnavailable:
        raise
    except Exception:
        # Fallback for OpenAI-compatible servers that reject stream_options
        try:
            stream = client(timeout_s=timeout_s).chat.completions.create(
                model=(model or cfg["model"]).strip(),
                messages=messages,
                temperature=max(0.0, min(float(temperature), 2.0)),
                max_tokens=max(64, min(int(max_tokens), 4096)),
                stream=True,
            )
        except Exception as exc:
            raise RuntimeError(f"LLM streaming error: {_sanitize_error(exc)}") from exc

    usage_dict = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
    try:
        for event in stream:
            if cancel_event and cancel_event.is_set():
                break
            if getattr(event, "usage", None):
                usage_dict = {
                    "prompt_tokens": event.usage.prompt_tokens or 0,
                    "completion_tokens": event.usage.completion_tokens or 0,
                    "total_tokens": event.usage.total_tokens or 0,
                }
            if event.choices:
                delta = event.choices[0].delta.content
                if delta:
                    yield {"type": "token", "delta": delta}
    except Exception as exc:
        raise RuntimeError(f"LLM stream interrupted: {_sanitize_error(exc)}") from exc

    yield {
        "type": "usage",
        "latency_ms": round((time.perf_counter() - started) * 1000),
        **usage_dict,
    }


def check_health() -> dict[str, Any]:
    """Verify live provider connectivity without exposing secret credentials."""
    cfg = resolve_provider_config()
    if not is_provider_ready():
        return {
            "healthy": False,
            "mode": "demo",
            "message": "No API key or compatible base URL configured.",
            "latency_ms": 0,
        }
    started = time.perf_counter()
    try:
        kwargs: dict[str, Any] = {
            "api_key": cfg["api_key"] or "local-no-key",
            "timeout": 6.0,
            "max_retries": 0,
        }
        if cfg["base_url"]:
            kwargs["base_url"] = cfg["base_url"]
        cli = OpenAI(**kwargs)
        models_page = cli.models.list()
        available = [m.id for m in list(models_page)[:8]]
        return {
            "healthy": True,
            "mode": "connected",
            "model": cfg["model"],
            "available_models_sample": available,
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "message": "Provider connection verified.",
        }
    except Exception as exc:
        return {
            "healthy": False,
            "mode": "error",
            "model": cfg["model"],
            "latency_ms": round((time.perf_counter() - started) * 1000),
            "message": _sanitize_error(exc),
        }
