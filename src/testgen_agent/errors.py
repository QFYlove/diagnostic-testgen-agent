"""Exception hierarchy for testgen-agent.

All package-specific errors derive from :class:`TestgenError` so callers can
catch a single base type at the CLI boundary.
"""

from __future__ import annotations


class TestgenError(Exception):
    """Base class for all testgen-agent errors."""


class ConfigError(TestgenError):
    """Invalid or missing configuration."""


class PathSecurityError(TestgenError):
    """A path violated the workspace path policy."""


class SandboxError(TestgenError):
    """A sandboxed command or filesystem operation failed."""


class BackendError(TestgenError):
    """A language backend could not be loaded or failed unexpectedly."""


class UnsupportedTargetError(BackendError):
    """The requested target is not supported by the backend."""


class LLMError(TestgenError):
    """An LLM request failed or returned an unusable response."""


class LLMConfigError(LLMError):
    """The LLM is not configured correctly (for example, missing env vars)."""


class BudgetError(TestgenError):
    """A run budget (iterations, calls, tokens, time) was exceeded."""


__all__ = [
    "TestgenError",
    "ConfigError",
    "PathSecurityError",
    "SandboxError",
    "BackendError",
    "UnsupportedTargetError",
    "LLMError",
    "LLMConfigError",
    "BudgetError",
]
