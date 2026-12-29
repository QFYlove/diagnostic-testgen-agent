"""Workspace sandboxing helpers: safe copies, hashing, path guards, commands.

Nothing here mutates the source repository: :func:`copy_repo` only reads from
``src``. Subprocesses run without a shell in their own session so that a
timeout can kill the entire process group.
"""

from __future__ import annotations

import hashlib
import os
import shutil
import signal
import subprocess
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Iterable, Sequence

from .errors import PathSecurityError, SandboxError

EXCLUDED_DIRS = frozenset(
    {
        ".git",
        "target",
        "build",
        ".gradle",
        "__pycache__",
        ".idea",
        ".pytest_cache",
        "node_modules",
        ".mvn",
    }
)

DEFAULT_REMOVE_ENV = ("LLM_API_KEY", "LLM_BASE_URL", "LLM_MODEL", "OPENAI_API_KEY")


@dataclass
class CommandResult:
    """Result of a sandboxed subprocess invocation."""

    exit_code: int
    stdout: str
    stderr: str
    duration_s: float
    timed_out: bool
    command: list[str]

    def to_dict(self) -> dict[str, Any]:
        return {
            "exit_code": self.exit_code,
            "stdout": self.stdout,
            "stderr": self.stderr,
            "duration_s": self.duration_s,
            "timed_out": self.timed_out,
            "command": list(self.command),
        }


def _is_within(child: Path, parent: Path) -> bool:
    """Return True when resolved ``child`` is ``parent`` or below it."""
    try:
        child.relative_to(parent)
        return True
    except ValueError:
        return False


def copy_repo(
    src: "str | Path",
    dst: "str | Path",
    exclude_dirs: Iterable[str] = EXCLUDED_DIRS,
) -> dict[str, Any]:
    """Copy ``src`` into ``dst`` skipping excluded dirs and unsafe symlinks.

    Returns ``{"copied_files": int, "skipped_symlinks": [rel...]}``.
    Symlinks whose target escapes ``src`` (or that are broken) are skipped and
    reported; symlinks that stay inside ``src`` are recreated as symlinks.
    ``src`` is never modified.
    """
    src_path = Path(src)
    if not src_path.is_dir():
        raise SandboxError(f"source repository does not exist or is not a directory: {src_path}")
    src_real = src_path.resolve()
    dst_path = Path(dst)
    if dst_path.exists():
        if not dst_path.is_dir():
            raise SandboxError(f"destination exists and is not a directory: {dst_path}")
        if any(dst_path.iterdir()):
            raise SandboxError(f"destination already exists and is not empty: {dst_path}")
    dst_resolved = dst_path.resolve()
    if _is_within(dst_resolved, src_real):
        raise SandboxError(f"destination must not be inside the source repository: {dst_path}")
    excluded = set(exclude_dirs)
    copied_count = 0
    skipped_symlinks: list[str] = []

    def _walk(cur_src: Path, cur_dst: Path, rel_prefix: str) -> None:
        nonlocal copied_count
        cur_dst.mkdir(parents=True, exist_ok=True)
        try:
            entries = sorted(os.scandir(cur_src), key=lambda e: e.name)
        except OSError as exc:
            raise SandboxError(f"cannot list directory {cur_src}: {exc}") from exc
        for entry in entries:
            rel = f"{rel_prefix}{entry.name}"
            src_entry = Path(entry.path)
            dst_entry = cur_dst / entry.name
            try:
                is_link = entry.is_symlink()
            except OSError:
                is_link = False
            if is_link:
                try:
                    link_target = os.readlink(src_entry)
                except OSError:
                    skipped_symlinks.append(rel)
                    continue
                try:
                    resolved = src_entry.resolve(strict=True)
                except (OSError, RuntimeError):
                    # Broken link or symlink loop.
                    skipped_symlinks.append(rel)
                    continue
                if not _is_within(resolved, src_real):
                    skipped_symlinks.append(rel)
                    continue
                try:
                    resolved_rel = resolved.relative_to(src_real)
                except ValueError:
                    skipped_symlinks.append(rel)
                    continue
                if resolved_rel.parts and resolved_rel.parts[0] in excluded:
                    skipped_symlinks.append(rel)
                    continue
                try:
                    os.symlink(link_target, dst_entry)
                except OSError as exc:
                    raise SandboxError(f"cannot recreate symlink {rel}: {exc}") from exc
                continue
            try:
                if entry.is_dir(follow_symlinks=False):
                    if entry.name in excluded:
                        continue
                    _walk(src_entry, dst_entry, rel + "/")
                elif entry.is_file(follow_symlinks=False):
                    shutil.copy2(src_entry, dst_entry)
                    copied_count += 1
            except OSError as exc:
                raise SandboxError(f"cannot copy {rel}: {exc}") from exc

    _walk(src_real, dst_path, "")
    skipped_symlinks.sort()
    return {"copied_files": copied_count, "skipped_symlinks": skipped_symlinks}


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def hash_tree(
    root: "str | Path", exclude_dirs: Iterable[str] = EXCLUDED_DIRS
) -> dict[str, str]:
    """Return ``{relative_posix_path: sha256_hex}`` for regular files under root.

    Excluded directory names are pruned at any depth; symlinks are skipped.
    """
    root_path = Path(root)
    if not root_path.is_dir():
        raise SandboxError(f"hash_tree root is not a directory: {root_path}")
    excluded = set(exclude_dirs)
    hashes: dict[str, str] = {}
    for dirpath, dirnames, filenames in os.walk(root_path, followlinks=False):
        dirnames[:] = sorted(
            d for d in dirnames if d not in excluded and not os.path.islink(os.path.join(dirpath, d))
        )
        for name in sorted(filenames):
            full = Path(dirpath) / name
            if full.is_symlink() or not full.is_file():
                continue
            rel = full.relative_to(root_path).as_posix()
            hashes[rel] = _sha256_file(full)
    return dict(sorted(hashes.items()))


def tree_digest(hashes: dict[str, str]) -> str:
    """Return a single sha256 hex digest over ``{relpath: sha256}``."""
    digest = hashlib.sha256()
    for rel in sorted(hashes):
        digest.update(f"{rel}\0{hashes[rel]}\n".encode("utf-8"))
    return digest.hexdigest()


def changed_paths(before: dict[str, str], after: dict[str, str]) -> list[str]:
    """Return sorted relative paths added, removed, or changed between trees."""
    keys = set(before) | set(after)
    return sorted(k for k in keys if before.get(k) != after.get(k))


class PathGuard:
    """Enforce read/write path policy for a workspace rooted at ``root``."""

    def __init__(
        self,
        root: "str | Path",
        allowed_write_dirs: Sequence[str],
        allowed_write_suffixes: Sequence[str],
    ) -> None:
        self.root = Path(root).resolve()
        if not self.root.is_dir():
            raise PathSecurityError(f"workspace root is not a directory: {root}")
        self.allowed_write_dirs: tuple[Path, ...] = tuple(self._resolve_allowed_dir(d) for d in allowed_write_dirs)
        suffixes: list[str] = []
        for suffix in allowed_write_suffixes:
            if not isinstance(suffix, str) or not suffix:
                raise PathSecurityError(f"invalid allowed write suffix: {suffix!r}")
            suffixes.append(suffix if suffix.startswith(".") else "." + suffix)
        self.allowed_write_suffixes: tuple[str, ...] = tuple(s.lower() for s in suffixes)

    def _resolve_allowed_dir(self, rel_dir: str) -> Path:
        if not isinstance(rel_dir, str) or not rel_dir.strip():
            raise PathSecurityError(f"invalid allowed write dir: {rel_dir!r}")
        candidate = Path(rel_dir)
        if not candidate.is_absolute():
            candidate = self.root / candidate
        resolved = candidate.resolve()
        if not _is_within(resolved, self.root):
            raise PathSecurityError(
                f"allowed write dir {rel_dir!r} escapes workspace root {self.root}"
            )
        return resolved

    def _check_common(self, rel_path: Any, action: str) -> tuple[Path, Path]:
        if not isinstance(rel_path, str):
            raise PathSecurityError(
                f"{action} path must be a string, got {type(rel_path).__name__}"
            )
        if "\x00" in rel_path:
            raise PathSecurityError(f"{action} path contains a NUL byte")
        if not rel_path.strip():
            raise PathSecurityError(f"{action} path must not be empty")
        if rel_path.startswith("~"):
            raise PathSecurityError(f"{action} path must not start with '~': {rel_path!r}")
        if os.path.isabs(rel_path) or rel_path.startswith("/") or rel_path.startswith("\\"):
            raise PathSecurityError(f"{action} path must be relative: {rel_path!r}")
        parts = Path(rel_path).parts
        if ".." in parts or any(p == ".." for p in rel_path.replace("\\", "/").split("/")):
            raise PathSecurityError(f"{action} path must not contain '..': {rel_path!r}")
        candidate = self.root / rel_path
        try:
            resolved = candidate.resolve()
        except (OSError, RuntimeError) as exc:
            raise PathSecurityError(f"cannot resolve {action} path {rel_path!r}: {exc}") from exc
        if not _is_within(resolved, self.root):
            raise PathSecurityError(
                f"{action} path escapes workspace root: {rel_path!r} -> {resolved}"
            )
        return candidate, resolved

    def resolve_read(self, rel_path: str) -> Path:
        """Resolve a readable path inside the workspace or raise."""
        _, resolved = self._check_common(rel_path, "read")
        return resolved

    def resolve_write(self, rel_path: str) -> Path:
        """Resolve a writable path inside an allowed write dir or raise."""
        candidate, resolved = self._check_common(rel_path, "write")
        if resolved == self.root or candidate.resolve() == self.root:
            raise PathSecurityError("write path must not be the workspace root")
        if os.path.islink(candidate) or candidate.is_symlink():
            raise PathSecurityError(f"write path is an existing symlink: {rel_path!r}")
        if resolved.exists() and resolved.is_dir():
            raise PathSecurityError(f"write path is an existing directory: {rel_path!r}")
        suffix = Path(rel_path).suffix.lower()
        if not suffix or suffix not in self.allowed_write_suffixes:
            raise PathSecurityError(
                f"write path suffix {suffix or '(none)'!r} is not allowed for {rel_path!r}"
            )
        if not any(resolved != d and _is_within(resolved, d) for d in self.allowed_write_dirs):
            raise PathSecurityError(
                f"write path is outside the allowed write dirs: {rel_path!r}"
            )
        return resolved

    def to_rel(self, path: "str | Path") -> str:
        """Return ``path`` (absolute or relative to root) as a POSIX relpath."""
        p = Path(path)
        if not p.is_absolute():
            p = self.root / p
        try:
            resolved = p.resolve()
        except (OSError, RuntimeError) as exc:
            raise PathSecurityError(f"cannot resolve path {path!r}: {exc}") from exc
        if not _is_within(resolved, self.root):
            raise PathSecurityError(f"path escapes workspace root: {path!r}")
        rel = resolved.relative_to(self.root).as_posix()
        return rel if rel != "." else ""


def clean_env(remove: Sequence[str] = DEFAULT_REMOVE_ENV) -> dict[str, str]:
    """Return a copy of ``os.environ`` without secret/LLM-related variables."""
    removed = set(remove)
    return {k: v for k, v in os.environ.items() if k not in removed}


def truncate_tail(text: str, max_chars: int) -> str:
    """Keep only the last ``max_chars`` characters of ``text``."""
    if text is None:
        return ""
    if max_chars is None or max_chars <= 0:
        return ""
    if len(text) <= max_chars:
        return text
    return text[-max_chars:]


def _kill_process_group(proc: subprocess.Popen) -> None:
    try:
        os.killpg(proc.pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    except OSError:
        try:
            proc.kill()
        except OSError:
            pass


def run_command(
    cmd: Sequence[str],
    cwd: "str | Path",
    timeout_s: float,
    env: dict[str, str] | None = None,
    max_output_chars: int = 20000,
) -> CommandResult:
    """Run ``cmd`` (list args, no shell) in its own session with a timeout.

    On timeout the whole process group is SIGKILLed and ``timed_out`` is set.
    stdout/stderr are truncated to their tails of ``max_output_chars``.
    """
    if isinstance(cmd, (str, bytes)) or not cmd:
        raise SandboxError("cmd must be a non-empty list of arguments (no shell string)")
    argv = [str(a) for a in cmd]
    cwd_path = Path(cwd)
    if not cwd_path.is_dir():
        raise SandboxError(f"working directory does not exist: {cwd_path}")
    start = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            cwd=str(cwd_path),
            env=env,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            errors="replace",
            start_new_session=True,
            shell=False,
        )
    except OSError as exc:
        raise SandboxError(f"failed to start command {argv[0]!r}: {exc}") from exc
    timed_out = False
    try:
        stdout, stderr = proc.communicate(timeout=timeout_s)
    except subprocess.TimeoutExpired:
        timed_out = True
        _kill_process_group(proc)
        try:
            stdout, stderr = proc.communicate(timeout=10)
        except subprocess.TimeoutExpired:
            proc.kill()
            stdout, stderr = proc.communicate()
    duration_s = time.monotonic() - start
    return CommandResult(
        exit_code=proc.returncode if proc.returncode is not None else -1,
        stdout=truncate_tail(stdout or "", max_output_chars),
        stderr=truncate_tail(stderr or "", max_output_chars),
        duration_s=duration_s,
        timed_out=timed_out,
        command=argv,
    )


__all__ = [
    "EXCLUDED_DIRS",
    "DEFAULT_REMOVE_ENV",
    "CommandResult",
    "copy_repo",
    "hash_tree",
    "tree_digest",
    "changed_paths",
    "PathGuard",
    "clean_env",
    "run_command",
    "truncate_tail",
]
