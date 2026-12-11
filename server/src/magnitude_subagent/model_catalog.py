"""Whitelisted model metadata from Magnitude's native CLI and HTTP catalog.

Declared capabilities and hardware assessments are not measured agent benchmarks.
Keep CLI and HTTP provenance separate and omit unsupported or malformed values.
"""
from __future__ import annotations

import math
from copy import deepcopy
from typing import Any, TypedDict


class MagnitudeModelInfo(TypedDict, total=False):
    id: str
    name: str
    status: str
    profile: dict[str, Any]


def _obj(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str | None:
    return value if isinstance(value, str) and value.strip() else None


def _positive_int(value: Any) -> int | None:
    return value if type(value) is int and value > 0 else None


def _string_list(value: Any) -> list[str] | None:
    if isinstance(value, list) and all(_text(item) is not None for item in value):
        return list(value)
    return None


def _known(values: dict[str, Any]) -> dict[str, Any]:
    return {key: value for key, value in values.items() if value is not None}


def _performance(residency: dict[str, Any]) -> list[dict[str, Any]] | None:
    performance = _obj(residency.get("performance"))
    samples = performance.get("samples")
    if performance.get("_tag") != "Estimated" or not isinstance(samples, list):
        return None
    result = []
    for sample in samples:
        item = _obj(sample)
        context = _positive_int(item.get("contextTokens"))
        speed = item.get("estimatedTokensPerSecond")
        if context is not None and type(speed) in (float, int) and 0 < speed <= 1e9 and math.isfinite(speed):
            result.append({"context_tokens": context, "tokens_per_second": speed})
    return result or None


def cli_profile(entry: dict[str, Any]) -> dict[str, Any]:
    serving = _obj(entry.get("servingState"))
    metadata = _obj(serving.get("metadata"))
    caps = _obj(serving.get("capabilities"))
    reasoning = _obj(caps.get("reasoning"))
    assessment = _obj(serving.get("assessment"))
    memory = _obj(assessment.get("memory"))
    residency = _obj(assessment.get("residency"))
    presentation = _obj(entry.get("presentation"))
    acquisition = _obj(entry.get("acquisitionState"))
    raw_caps = {"tools": caps.get("tools"), "vision": caps.get("vision"),
                "structured_output": caps.get("structuredOutput"), "reasoning": reasoning.get("supported")}
    capabilities = {name: value for name, value in raw_caps.items() if type(value) is bool}
    return _known({
        "architecture": _text(metadata.get("architecture")),
        "format": _text(metadata.get("format")),
        "quantization": _text(metadata.get("quantization")),
        "variant": _text(presentation.get("variantLabel")),
        "source": _text(presentation.get("sourceLabel")),
        "acquisition": _text(acquisition.get("_tag")),
        "serving_state": _text(serving.get("_tag")),
        "assessment": _text(assessment.get("_tag")),
        "residency_strategy": _text(residency.get("_tag")),
        "context_selection": _text(_obj(entry.get("contextChoice")).get("_tag")),
        "maximum_context_tokens": _positive_int(metadata.get("maximumContextLength")),
        "served_context_tokens": _positive_int(_obj(assessment.get("served")).get("contextLength")),
        "installed_bytes": _positive_int(_obj(acquisition.get("installation")).get("installedBytes")),
        "estimated_total_memory_bytes": _positive_int(memory.get("totalRequiredBytes")),
        "estimated_system_memory_bytes": _positive_int(memory.get("requiredSystemMemoryBytes")),
        "capabilities": capabilities or None,
        "reasoning_efforts": _string_list(reasoning.get("efforts")),
        "estimated_performance": _performance(residency),
        "failure_code": _text(_obj(serving.get("failure")).get("code")),
    })


def http_profile(entry: dict[str, Any]) -> dict[str, Any]:
    return _known({
        "context_tokens": _positive_int(entry.get("context_length")),
        "max_completion_tokens": _positive_int(_obj(entry.get("top_provider")).get("max_completion_tokens")),
        "supported_parameters": _string_list(entry.get("supported_parameters")),
        "input_modalities": _string_list(_obj(entry.get("architecture")).get("input_modalities")),
        "output_modalities": _string_list(_obj(entry.get("architecture")).get("output_modalities")),
        "reasoning_efforts": _string_list(_obj(entry.get("reasoning")).get("supported_efforts")),
    })


def merge_catalog(cli_models: list[MagnitudeModelInfo] | None,
                  http_models: dict[str, dict[str, Any]]) -> list[MagnitudeModelInfo]:
    """Join by exact ID, never by display name or an inferred alias."""
    result = deepcopy(cli_models or [])
    cli_ids = {item["id"] for item in result}
    for model in result:
        entry = http_models.get(model["id"])
        profile = model.setdefault("profile", {})
        profile["http_listed"] = entry is not None
        if entry is not None:
            profile["http"] = http_profile(entry)
    for model_id, entry in http_models.items():
        if model_id in cli_ids:
            continue
        model = MagnitudeModelInfo(id=model_id, status="Unknown")
        name = _text(entry.get("name"))
        if name is not None:
            model["name"] = name
        details = http_profile(entry)
        if details:
            model["profile"] = {"http_listed": True, "http": details}
        result.append(model)
    return result
