"""Shared helpers for the testgen-agent test suite.

Stdlib only, no pytest fixtures. Every test module adds this directory to
``sys.path`` and imports this module as ``helpers`` so it works both under
``python -m unittest discover -s tests`` and under pytest.
"""

from __future__ import annotations

import functools
import json
import os
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

# ---------------------------------------------------------------------------
# Paths
# ---------------------------------------------------------------------------

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
TESTS_DIR = Path(__file__).resolve().parent
FIXTURES_DIR = TESTS_DIR / "fixtures"
TOY_REPO = ROOT / "examples" / "toy-java"
TOY_TARGET = "src/main/java/com/example/toy/PriceCalculator.java"
TOY_GENERATED_ROOT = "src/test/java/com/example/toy/generated"
TOY_REFERENCE_TEST = "src/test/java/com/example/toy/reference/PriceCalculatorReferenceTest.java"
FAKE_SCRIPT = ROOT / "examples" / "fake_llm_script.json"
FAKE_SCRIPT_M1 = ROOT / "examples" / "fake_llm_script_m1.json"
DEFAULT_CONFIG_TOML = ROOT / "configs" / "default.toml"
PILOT_MANIFEST = ROOT / "configs" / "pilot.yaml"

if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))

#: Words that must never reach a B1 agent (case-insensitive).
MUTATION_WORD_RE = re.compile(r"mutant|mutation|survivor", re.IGNORECASE)

#: Environment variables that hold LLM credentials and must not leak to CLI
#: subprocesses or sandboxes unless a test sets them explicitly.
LLM_ENV_KEYS = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "OPENAI_API_KEY")


def repo_root() -> Path:
    """Absolute path of the project root (the directory containing ``src/``)."""
    return ROOT


def toy_repo_path() -> Path:
    """Absolute path of the toy Java 17 repository."""
    return TOY_REPO


# ---------------------------------------------------------------------------
# Temporary directory helpers
# ---------------------------------------------------------------------------


def temp_dir(testcase: Any, prefix: str = "testgen-test-") -> Path:
    """Create a resolved temporary directory and register cleanup on ``testcase``.

    ``testcase`` is a ``unittest.TestCase`` (anything with ``addCleanup``).
    """
    holder = tempfile.TemporaryDirectory(prefix=prefix)
    testcase.addCleanup(holder.cleanup)
    # Resolve /var -> /private/var on macOS so path comparisons are stable.
    return Path(holder.name).resolve()


def write_text(path: "str | Path", text: str) -> Path:
    """Write ``text`` to ``path`` (creating parents) and return the Path."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
    return target


def write_json(path: "str | Path", data: Any) -> Path:
    return write_text(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def read_json(path: "str | Path") -> Any:
    return json.loads(Path(path).read_text(encoding="utf-8"))


def read_jsonl(path: "str | Path") -> list[dict[str, Any]]:
    text = Path(path).read_text(encoding="utf-8")
    return [json.loads(line) for line in text.splitlines() if line.strip()]


def make_tiny_repo(tmp: "str | Path", *, with_hidden: bool = False) -> Path:
    """Create a tiny Java-like repository for hermetic agent-loop tests.

    Returns the repository root. Layout::

        src/main/java/demo/Calc.java
        src/test/java/demo/CalcTest.java
        src/test/java/demo/ReferenceTest.java   (only when with_hidden)
        LICENSE
    """
    repo = Path(tmp) / "repo"
    write_text(
        repo / "src/main/java/demo/Calc.java",
        "package demo;\n\nclass Calc {\n    int add(int a, int b) {\n        return a + b;\n    }\n}\n",
    )
    write_text(
        repo / "src/test/java/demo/CalcTest.java",
        "package demo;\nclass CalcTest {}\n",
    )
    if with_hidden:
        write_text(
            repo / "src/test/java/demo/ReferenceTest.java",
            "package demo;\nclass ReferenceTest {}\n",
        )
    write_text(repo / "LICENSE", "MIT\n")
    return repo


# ---------------------------------------------------------------------------
# FakeLLM script / callable helpers
# ---------------------------------------------------------------------------


def tool_call(name: str, arguments: Mapping[str, Any] | None = None, call_id: str | None = None) -> dict[str, Any]:
    """Build one entry for a fake script item's ``tool_calls`` list."""
    call: dict[str, Any] = {"name": name, "arguments": dict(arguments or {})}
    if call_id is not None:
        call["id"] = call_id
    return call


def script_item(
    tool_calls: Sequence[Mapping[str, Any]] | None = None,
    content: str = "",
    *,
    usage: Mapping[str, int] | None = None,
    finish_reason: str | None = None,
) -> dict[str, Any]:
    """Build one FakeLLM script item (a dict as accepted by ``FakeLLM``)."""
    item: dict[str, Any] = {"content": content}
    if tool_calls:
        item["tool_calls"] = [dict(tc) for tc in tool_calls]
    if usage is not None:
        item["usage"] = dict(usage)
    if finish_reason is not None:
        item["finish_reason"] = finish_reason
    return item


def tool_item(
    name: str,
    arguments: Mapping[str, Any] | None = None,
    content: str = "",
    **kwargs: Any,
) -> dict[str, Any]:
    """Build a single-tool-call FakeLLM script item."""
    return script_item([tool_call(name, arguments)], content=content or f"Calling {name}", **kwargs)


def write_test_item(path: str, content: str, content_text: str | None = None) -> dict[str, Any]:
    return tool_item(
        "write_test",
        {"path": path, "content": content},
        content=content_text or f"Writing {path}",
    )


def run_tests_item() -> dict[str, Any]:
    return tool_item("run_tests", {}, content="Running tests")


def get_coverage_item() -> dict[str, Any]:
    return tool_item("get_coverage", {}, content="Checking coverage")


def finish_item(summary: str = "done", stop: bool = False) -> dict[str, Any]:
    return tool_item("finish", {"summary": summary, "stop": stop}, content=summary)


class FakeScriptBuilder:
    """Small fluent builder for FakeLLM script lists.

    Example::

        script = (
            FakeScriptBuilder()
            .write_test("src/test/java/demo/generated/ATest.java", "class ATest {}")
            .run_tests()
            .finish()
            .items
        )
        llm = make_fake_llm(script)
    """

    def __init__(self) -> None:
        self.items: list[dict[str, Any]] = []

    def add(self, item: Mapping[str, Any]) -> "FakeScriptBuilder":
        self.items.append(dict(item))
        return self

    def tool(self, name: str, arguments: Mapping[str, Any] | None = None, **kwargs: Any) -> "FakeScriptBuilder":
        return self.add(tool_item(name, arguments, **kwargs))

    def write_test(self, path: str, content: str) -> "FakeScriptBuilder":
        return self.add(write_test_item(path, content))

    def run_tests(self) -> "FakeScriptBuilder":
        return self.add(run_tests_item())

    def finish(self, summary: str = "done", stop: bool = False) -> "FakeScriptBuilder":
        return self.add(finish_item(summary=summary, stop=stop))

    def build(self) -> Any:
        return make_fake_llm(self.items)


def make_fake_llm(
    script: Sequence[Mapping[str, Any]] | None = None,
    *,
    handler: Callable[[list[dict[str, Any]], list[dict[str, Any]] | None], Any] | None = None,
) -> Any:
    """Build a ``FakeLLM`` from a list script or a callable handler.

    The handler receives ``(messages, tools)`` (already deep-copied by
    ``FakeLLM``) and returns one script item dict.
    """
    from testgen_agent.llm import FakeLLM

    if handler is not None:
        return FakeLLM(handler)
    if script is None:
        raise ValueError("make_fake_llm requires a script list or handler=...")
    return FakeLLM([dict(item) for item in script])


def make_callable_fake_llm(
    handler: Callable[[list[dict[str, Any]], list[dict[str, Any]] | None], Any],
) -> Any:
    """Build a callable ``FakeLLM`` (``handler(messages, tools) -> script item``)."""
    return make_fake_llm(handler=handler)


def all_messages_text(llm: Any) -> str:
    """JSON dump of every request a FakeLLM recorded (messages + tool schemas)."""
    return json.dumps(getattr(llm, "requests", []), ensure_ascii=False, default=str)


# ---------------------------------------------------------------------------
# CLI subprocess helper
# ---------------------------------------------------------------------------


def cli_env(
    extra: Mapping[str, str] | None = None,
    *,
    strip_llm: bool = True,
    pythonpath: "str | Path | None" = None,
) -> dict[str, str]:
    """Build the environment for a CLI subprocess.

    ``PYTHONPATH`` starts with ``src`` so ``python -m testgen_agent`` resolves
    the package from this checkout; LLM credential variables are removed
    unless supplied in ``extra``.
    """
    env = dict(os.environ)
    if strip_llm:
        for key in LLM_ENV_KEYS:
            env.pop(key, None)
    src_path = str(pythonpath if pythonpath is not None else SRC)
    existing = env.get("PYTHONPATH", "")
    env["PYTHONPATH"] = src_path + (os.pathsep + existing if existing else "")
    if extra:
        env.update({str(k): str(v) for k, v in extra.items()})
    return env


def run_cli(
    args: Sequence[Any],
    *,
    env: Mapping[str, str] | None = None,
    cwd: "str | Path | None" = None,
    timeout: float = 600.0,
) -> subprocess.CompletedProcess:
    """Run ``<python> -m testgen_agent <args>`` in a subprocess.

    Uses the interpreter running the tests (``sys.executable``, which is
    python3.13 on the development machine) and ``PYTHONPATH=src``.
    """
    argv = [sys.executable, "-m", "testgen_agent", *[str(a) for a in args]]
    return subprocess.run(
        argv,
        cwd=str(cwd if cwd is not None else ROOT),
        env=cli_env(env),
        capture_output=True,
        text=True,
        timeout=timeout,
    )


def python_exe() -> str:
    return sys.executable


# ---------------------------------------------------------------------------
# Java / Maven availability (for skipUnless on slow integration tests)
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=1)
def toolchain_status() -> tuple[bool, str]:
    """Return ``(available, detail)`` for a Java 17+ / Maven toolchain."""
    try:
        from testgen_agent.backends.java import discover_toolchain

        toolchain = discover_toolchain(TOY_REPO)
    except Exception as exc:  # noqa: BLE001 - any failure means "not available"
        return False, str(exc)
    return True, f"java {toolchain.java_version} at {toolchain.java_path}; mvn {toolchain.mvn_path}"


def java_mvn_available() -> bool:
    """True when a Java 17+ runtime and Maven executable can be discovered."""
    return toolchain_status()[0]


def java_mvn_skip_reason() -> str:
    available, detail = toolchain_status()
    if available:
        return detail
    return f"Java 17+ and Maven are required ({detail})"


__all__ = [
    "ROOT",
    "SRC",
    "TESTS_DIR",
    "FIXTURES_DIR",
    "TOY_REPO",
    "TOY_TARGET",
    "TOY_GENERATED_ROOT",
    "TOY_REFERENCE_TEST",
    "FAKE_SCRIPT",
    "FAKE_SCRIPT_M1",
    "DEFAULT_CONFIG_TOML",
    "PILOT_MANIFEST",
    "MUTATION_WORD_RE",
    "LLM_ENV_KEYS",
    "repo_root",
    "toy_repo_path",
    "temp_dir",
    "write_text",
    "write_json",
    "read_json",
    "read_jsonl",
    "make_tiny_repo",
    "tool_call",
    "script_item",
    "tool_item",
    "write_test_item",
    "run_tests_item",
    "get_coverage_item",
    "finish_item",
    "FakeScriptBuilder",
    "make_fake_llm",
    "make_callable_fake_llm",
    "all_messages_text",
    "cli_env",
    "run_cli",
    "python_exe",
    "toolchain_status",
    "java_mvn_available",
    "java_mvn_skip_reason",
]
