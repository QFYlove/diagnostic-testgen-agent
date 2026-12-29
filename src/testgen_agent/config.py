"""Configuration loading, merging and validation.

Precedence (lowest to highest): ``DEFAULT_CONFIG`` -> ``<project_root>/configs/
default.toml`` (when present) -> explicit ``config_path`` TOML -> ``overrides``
(``None`` values are ignored).

API credentials are read ONLY from environment variables
(``LLM_BASE_URL`` / ``LLM_API_KEY`` / ``LLM_MODEL``); they are never stored in
config files. ``llm_env_summary`` never includes the key itself.
"""

from __future__ import annotations

import copy
import math
import os
import tomllib
from pathlib import Path
from typing import Any, Mapping
from urllib.parse import urlparse

from .errors import ConfigError

DEFAULT_CONFIG: dict[str, Any] = {
    "llm": {
        "mode": "api",  # api | fake | none
        "temperature": 0.0,
        "max_tokens": 2048,
        "timeout_seconds": 120,
        "max_retries": 3,
    },
    "agent": {
        "max_iters": 2,
        "max_model_calls_per_iter": 8,
        "max_model_calls_total": 40,
        "max_tool_calls_per_iter": 30,
        "token_budget": 200000,
        "timeout_seconds": 1800,
        "no_improve_limit": 2,
    },
    "execution": {
        "test_timeout_s": 300,
        "coverage_timeout_s": 300,
        "mutation_timeout_s": 900,
    },
    "limits": {
        "max_file_bytes": 200000,
        "max_read_lines": 400,
        "max_read_chars": 8000,
        "max_search_results": 50,
        "max_tool_output_chars": 8000,
        "raw_tail_chars": 2000,
    },
    "evaluation": {
        "hidden_test_globs": [],
        "holdout_fraction": 0.0,
        "split_seed": 0,
    },
}

LLM_ENV_KEYS = ("LLM_BASE_URL", "LLM_API_KEY", "LLM_MODEL")
LLM_MODES = ("api", "fake", "none")


def deep_merge(base: Mapping[str, Any], override: Mapping[str, Any] | None) -> dict[str, Any]:
    """Recursively merge ``override`` into a deep copy of ``base``.

    Mappings are merged key by key; every other value (including lists) is
    replaced by a deep copy of the override value. Inputs are never mutated.
    """
    result: dict[str, Any] = copy.deepcopy(dict(base))
    if override is None:
        return result
    if not isinstance(override, Mapping):
        raise ConfigError(f"override must be a mapping, got {type(override).__name__}")
    for key, value in override.items():
        if isinstance(value, Mapping) and isinstance(result.get(key), dict):
            result[key] = deep_merge(result[key], value)
        else:
            result[key] = copy.deepcopy(value)
    return result


def _strip_none(value: Any) -> Any:
    """Recursively drop mapping entries whose value is None."""
    if isinstance(value, Mapping):
        return {k: _strip_none(v) for k, v in value.items() if v is not None}
    if isinstance(value, list):
        return [_strip_none(v) for v in value]
    return value


def _load_toml(path: Path) -> dict[str, Any]:
    try:
        text = path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise ConfigError(f"cannot read config file {path}: {exc}") from exc
    try:
        data = tomllib.loads(text)
    except tomllib.TOMLDecodeError as exc:
        raise ConfigError(f"invalid TOML in {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise ConfigError(f"config file {path} must contain a TOML table")
    return data


def load_config(
    config_path: "str | Path | None" = None,
    overrides: Mapping[str, Any] | None = None,
    project_root: "str | Path | None" = None,
) -> dict[str, Any]:
    """Load the effective configuration dict (see module docstring for order)."""
    cfg: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)
    if project_root is not None:
        default_path = Path(project_root) / "configs" / "default.toml"
        if default_path.is_file():
            cfg = deep_merge(cfg, _load_toml(default_path))
    if config_path is not None:
        path = Path(config_path)
        if not path.is_file():
            raise ConfigError(f"config file not found: {path}")
        cfg = deep_merge(cfg, _load_toml(path))
    if overrides is not None:
        if not isinstance(overrides, Mapping):
            raise ConfigError("overrides must be a mapping")
        cleaned = _strip_none(overrides)
        cfg = deep_merge(cfg, cleaned)
    return cfg


def _is_int(value: Any) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_number(value: Any) -> bool:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    return math.isfinite(float(value))


def _check_int(
    cfg: dict[str, Any], section: str, key: str, *, min_value: int | None = None
) -> None:
    value = cfg[section][key]
    if not _is_int(value):
        raise ConfigError(f"{section}.{key} must be an integer, got {value!r}")
    if min_value is not None and value < min_value:
        raise ConfigError(f"{section}.{key} must be >= {min_value}, got {value!r}")


def _check_number(
    cfg: dict[str, Any],
    section: str,
    key: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
    exclusive_min: bool = False,
) -> None:
    value = cfg[section][key]
    if not _is_number(value):
        raise ConfigError(f"{section}.{key} must be a number, got {value!r}")
    if min_value is not None:
        if exclusive_min and not value > min_value:
            raise ConfigError(f"{section}.{key} must be > {min_value}, got {value!r}")
        if not exclusive_min and value < min_value:
            raise ConfigError(f"{section}.{key} must be >= {min_value}, got {value!r}")
    if max_value is not None and value > max_value:
        raise ConfigError(f"{section}.{key} must be <= {max_value}, got {value!r}")


def validate_config(cfg: Mapping[str, Any]) -> None:
    """Validate a full configuration dict, raising :class:`ConfigError`."""
    if not isinstance(cfg, Mapping):
        raise ConfigError(f"config must be a mapping, got {type(cfg).__name__}")

    unknown_sections = sorted(str(key) for key in set(cfg) - set(DEFAULT_CONFIG))
    if unknown_sections:
        raise ConfigError(f"unknown config section(s): {', '.join(unknown_sections)}")
    for section, defaults in DEFAULT_CONFIG.items():
        if section not in cfg:
            raise ConfigError(f"missing config section: {section}")
        sec = cfg[section]
        if not isinstance(sec, Mapping):
            raise ConfigError(f"config section {section!r} must be a mapping")
        unknown_keys = sorted(str(key) for key in set(sec) - set(defaults))
        if unknown_keys:
            raise ConfigError(f"unknown key(s) in [{section}]: {', '.join(unknown_keys)}")
        missing_keys = sorted(set(defaults) - set(sec))
        if missing_keys:
            raise ConfigError(f"missing key(s) in [{section}]: {', '.join(missing_keys)}")

    # llm
    mode = cfg["llm"]["mode"]
    if mode not in LLM_MODES:
        raise ConfigError(
            f"llm.mode must be one of {', '.join(repr(m) for m in LLM_MODES)}; got {mode!r}"
        )
    _check_number(cfg, "llm", "temperature", min_value=0.0, max_value=2.0)
    _check_int(cfg, "llm", "max_tokens", min_value=1)
    _check_number(cfg, "llm", "timeout_seconds", min_value=0, exclusive_min=True)
    _check_int(cfg, "llm", "max_retries", min_value=0)

    # agent (budgets must be non-negative)
    _check_int(cfg, "agent", "max_iters", min_value=0)
    _check_int(cfg, "agent", "max_model_calls_per_iter", min_value=0)
    _check_int(cfg, "agent", "max_model_calls_total", min_value=0)
    _check_int(cfg, "agent", "max_tool_calls_per_iter", min_value=0)
    _check_int(cfg, "agent", "token_budget", min_value=0)
    _check_number(cfg, "agent", "timeout_seconds", min_value=0, exclusive_min=True)
    _check_int(cfg, "agent", "no_improve_limit", min_value=0)

    # execution
    _check_number(cfg, "execution", "test_timeout_s", min_value=0, exclusive_min=True)
    _check_number(cfg, "execution", "coverage_timeout_s", min_value=0, exclusive_min=True)
    _check_number(cfg, "execution", "mutation_timeout_s", min_value=0, exclusive_min=True)

    # limits (every limit must be a positive integer; ToolExecutor treats a
    # non-positive value as invalid and falls back to its default)
    for key in (
        "max_file_bytes",
        "max_read_lines",
        "max_read_chars",
        "max_search_results",
        "max_tool_output_chars",
        "raw_tail_chars",
    ):
        _check_int(cfg, "limits", key, min_value=1)

    # evaluation
    globs = cfg["evaluation"]["hidden_test_globs"]
    if not isinstance(globs, list) or not all(isinstance(g, str) for g in globs):
        raise ConfigError("evaluation.hidden_test_globs must be a list of strings")
    fraction = cfg["evaluation"]["holdout_fraction"]
    if not _is_number(fraction) or not (0.0 <= float(fraction) <= 1.0):
        raise ConfigError(
            f"evaluation.holdout_fraction must be a number in [0, 1], got {fraction!r}"
        )
    seed = cfg["evaluation"]["split_seed"]
    if not _is_int(seed):
        raise ConfigError(f"evaluation.split_seed must be an integer, got {seed!r}")


def llm_env(env: Mapping[str, str] | None = None) -> dict[str, str]:
    """Return ``{"base_url", "api_key", "model"}`` from the environment."""
    source: Mapping[str, Any] = os.environ if env is None else env
    return {
        "base_url": str(source.get("LLM_BASE_URL", "") or "").strip(),
        "api_key": str(source.get("LLM_API_KEY", "") or "").strip(),
        "model": str(source.get("LLM_MODEL", "") or "").strip(),
    }


def llm_env_summary(env: Mapping[str, str] | None = None) -> dict[str, Any]:
    """Summarize LLM env configuration WITHOUT ever exposing the API key."""
    values = llm_env(env)
    base_url = values["base_url"]
    host = ""
    if base_url:
        try:
            host = urlparse(base_url).hostname or ""
        except ValueError:
            host = ""
        if not host and "://" not in base_url:
            host = base_url.split("/", 1)[0]
    return {
        "base_url_set": bool(base_url),
        "base_url_host": host,
        "api_key_set": bool(values["api_key"]),
        "model_set": bool(values["model"]),
        "model": values["model"],
    }


__all__ = [
    "DEFAULT_CONFIG",
    "LLM_ENV_KEYS",
    "deep_merge",
    "load_config",
    "validate_config",
    "llm_env",
    "llm_env_summary",
]
