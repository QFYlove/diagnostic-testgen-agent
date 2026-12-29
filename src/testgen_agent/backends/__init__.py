"""Language backend registry (lazy imports)."""

from __future__ import annotations

from ..errors import BackendError
from .base import LanguageBackend, RepoProbe

SUPPORTED_LANGUAGES = ("java",)


def get_backend(language: str = "java") -> LanguageBackend:
    """Return a language backend instance for ``language``.

    Currently only ``java`` is supported. The Java backend module is imported
    lazily so this package remains importable without it.
    """
    key = (language or "").strip().lower() if isinstance(language, str) else ""
    if key == "java":
        try:
            from .java import JavaBackend
        except ImportError as exc:  # pragma: no cover - depends on sibling module
            raise BackendError(f"Java backend is not available: {exc}") from exc
        return JavaBackend()
    raise BackendError(
        f"unsupported language: {language!r} (supported: {', '.join(SUPPORTED_LANGUAGES)})"
    )


__all__ = ["LanguageBackend", "RepoProbe", "get_backend", "SUPPORTED_LANGUAGES"]
