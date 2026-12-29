"""A tiny, dependency-free YAML-subset loader.

Supported subset:

* comments (``#`` at line start or preceded by whitespace, outside quotes)
* blank lines
* nested mappings by indentation (spaces only; tabs are rejected)
* block lists with ``- `` (including lists of mappings such as ``- id: x``
  followed by indented keys)
* scalars: strings, ints, floats, ``true``/``false``, ``null``/``~``,
  single- and double-quoted strings
* inline lists: ``[a, b]`` (may be nested and may contain quoted items)

Malformed input raises ``ValueError`` with the offending line number.
This is intentionally not a full YAML implementation.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any, NamedTuple

_INT_RE = re.compile(r"^[+-]?\d+$")
_FLOAT_RE = re.compile(r"^[+-]?(?:\d+\.\d*|\.\d+|\d+)(?:[eE][+-]?\d+)?$")

_DOUBLE_ESCAPES = {
    "n": "\n",
    "t": "\t",
    "r": "\r",
    '"': '"',
    "\\": "\\",
    "/": "/",
    "0": "\x00",
    "b": "\b",
    "f": "\f",
}


class _Line(NamedTuple):
    indent: int
    text: str
    lineno: int


def _strip_comment(raw: str) -> str:
    """Remove a trailing YAML comment while respecting quoted strings."""
    quote: str | None = None
    i = 0
    n = len(raw)
    while i < n:
        ch = raw[i]
        if quote == "'":
            if ch == "'":
                if i + 1 < n and raw[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == "#" and (i == 0 or raw[i - 1] in " \t"):
            return raw[:i]
        i += 1
    return raw


def _preprocess(text: str) -> list[_Line]:
    lines: list[_Line] = []
    for lineno, raw in enumerate(text.splitlines(), 1):
        cleaned = _strip_comment(raw)
        if cleaned.strip() == "":
            continue
        leading = cleaned[: len(cleaned) - len(cleaned.lstrip(" \t"))]
        if "\t" in leading:
            raise ValueError(f"line {lineno}: tab indentation is not supported")
        indent = len(leading)
        content = cleaned[indent:].rstrip()
        lines.append(_Line(indent, content, lineno))
    return lines


def _is_list_item(text: str) -> bool:
    return text == "-" or text.startswith("- ")


def _find_key_colon(text: str) -> int:
    """Return the index of the mapping colon (followed by space/EOL), or -1."""
    quote: str | None = None
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if quote == "'":
            if ch == "'":
                if i + 1 < n and text[i + 1] == "'":
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if quote == '"':
            if ch == "\\" and i + 1 < n:
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            i += 1
            continue
        if ch == ":" and (i + 1 == n or text[i + 1] in " \t"):
            return i
        i += 1
    return -1


def _looks_like_mapping_entry(text: str) -> bool:
    return _find_key_colon(text) >= 0


def _parse_double_quoted(s: str, lineno: int) -> str:
    out: list[str] = []
    i = 1
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "\\":
            if i + 1 >= n:
                raise ValueError(f"line {lineno}: unterminated escape in double-quoted string")
            esc = s[i + 1]
            if esc == "u":
                hexpart = s[i + 2 : i + 6]
                if len(hexpart) != 4:
                    raise ValueError(f"line {lineno}: invalid \\u escape in double-quoted string")
                try:
                    out.append(chr(int(hexpart, 16)))
                except ValueError:
                    raise ValueError(
                        f"line {lineno}: invalid \\u escape in double-quoted string"
                    ) from None
                i += 6
                continue
            out.append(_DOUBLE_ESCAPES.get(esc, esc))
            i += 2
            continue
        if ch == '"':
            rest = s[i + 1 :].strip()
            if rest:
                raise ValueError(
                    f"line {lineno}: unexpected text after quoted string: {rest!r}"
                )
            return "".join(out)
        out.append(ch)
        i += 1
    raise ValueError(f"line {lineno}: unterminated double-quoted string")


def _parse_single_quoted(s: str, lineno: int) -> str:
    out: list[str] = []
    i = 1
    n = len(s)
    while i < n:
        ch = s[i]
        if ch == "'":
            if i + 1 < n and s[i + 1] == "'":
                out.append("'")
                i += 2
                continue
            rest = s[i + 1 :].strip()
            if rest:
                raise ValueError(
                    f"line {lineno}: unexpected text after quoted string: {rest!r}"
                )
            return "".join(out)
        out.append(ch)
        i += 1
    raise ValueError(f"line {lineno}: unterminated single-quoted string")


def _split_inline(inner: str, lineno: int) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    depth = 0
    quote: str | None = None
    i = 0
    n = len(inner)
    while i < n:
        ch = inner[i]
        if quote == "'":
            buf.append(ch)
            if ch == "'":
                if i + 1 < n and inner[i + 1] == "'":
                    buf.append(inner[i + 1])
                    i += 2
                    continue
                quote = None
            i += 1
            continue
        if quote == '"':
            buf.append(ch)
            if ch == "\\" and i + 1 < n:
                buf.append(inner[i + 1])
                i += 2
                continue
            if ch == '"':
                quote = None
            i += 1
            continue
        if ch in ("'", '"'):
            quote = ch
            buf.append(ch)
            i += 1
            continue
        if ch == "[":
            depth += 1
            buf.append(ch)
            i += 1
            continue
        if ch == "]":
            depth -= 1
            if depth < 0:
                raise ValueError(f"line {lineno}: unexpected ']' in inline list")
            buf.append(ch)
            i += 1
            continue
        if ch == "," and depth == 0:
            part = "".join(buf).strip()
            if part == "":
                raise ValueError(f"line {lineno}: empty item in inline list")
            parts.append(part)
            buf = []
            i += 1
            continue
        buf.append(ch)
        i += 1
    if quote is not None:
        raise ValueError(f"line {lineno}: unterminated quoted string in inline list")
    if depth != 0:
        raise ValueError(f"line {lineno}: unterminated '[' in inline list")
    part = "".join(buf).strip()
    if part == "":
        raise ValueError(f"line {lineno}: empty item in inline list")
    parts.append(part)
    return parts


def _parse_inline_list(s: str, lineno: int) -> list[Any]:
    if not s.endswith("]"):
        raise ValueError(f"line {lineno}: unterminated inline list")
    inner = s[1:-1].strip()
    if inner == "":
        return []
    parts = _split_inline(inner, lineno)
    return [_parse_value(p.strip(), lineno) for p in parts]


def _parse_value(text: str, lineno: int) -> Any:
    s = text.strip()
    if s == "":
        return None
    if s[0] == '"':
        return _parse_double_quoted(s, lineno)
    if s[0] == "'":
        return _parse_single_quoted(s, lineno)
    if s[0] == "[":
        return _parse_inline_list(s, lineno)
    low = s.lower()
    if low == "true":
        return True
    if low == "false":
        return False
    if low in ("null", "~"):
        return None
    if _INT_RE.match(s):
        return int(s)
    if ("." in s or "e" in low) and _FLOAT_RE.match(s):
        return float(s)
    return s


def _split_key(text: str, lineno: int) -> tuple[str, str]:
    idx = _find_key_colon(text)
    if idx < 0:
        raise ValueError(f"line {lineno}: expected a 'key: value' mapping entry, got {text!r}")
    key_raw = text[:idx].strip()
    rest = text[idx + 1 :].strip()
    if not key_raw:
        raise ValueError(f"line {lineno}: empty mapping key")
    if key_raw[0] in ('"', "'"):
        key = _parse_value(key_raw, lineno)
        if not isinstance(key, str):
            raise ValueError(f"line {lineno}: mapping key must be a string")
    else:
        key = key_raw
    return key, rest


class _Parser:
    def __init__(self, lines: list[_Line]) -> None:
        self.lines = lines
        self.pos = 0

    def parse(self) -> Any:
        if not self.lines:
            return None
        first = self.lines[0]
        if first.indent != 0:
            raise ValueError(f"line {first.lineno}: unexpected indentation at start of document")
        value = self._parse_block(0)
        if self.pos < len(self.lines):
            ln = self.lines[self.pos]
            raise ValueError(f"line {ln.lineno}: unexpected content: {ln.text!r}")
        return value

    def _parse_block(self, indent: int) -> Any:
        line = self.lines[self.pos]
        if _is_list_item(line.text):
            return self._parse_list(indent)
        if _find_key_colon(line.text) < 0:
            # A bare scalar block (e.g. a top-level scalar or "key:\n  value").
            self.pos += 1
            value = _parse_value(line.text, line.lineno)
            if self.pos < len(self.lines) and self.lines[self.pos].indent > indent:
                nxt = self.lines[self.pos]
                raise ValueError(f"line {nxt.lineno}: unexpected indentation")
            return value
        return self._parse_mapping(indent)

    def _parse_mapping(self, indent: int) -> dict[str, Any]:
        result: dict[str, Any] = {}
        while self.pos < len(self.lines):
            line = self.lines[self.pos]
            if line.indent < indent:
                break
            if line.indent > indent:
                raise ValueError(f"line {line.lineno}: unexpected indentation")
            if _is_list_item(line.text):
                raise ValueError(f"line {line.lineno}: unexpected list item inside mapping")
            key, rest = _split_key(line.text, line.lineno)
            self.pos += 1
            if rest == "":
                value: Any = None
                if self.pos < len(self.lines):
                    nxt = self.lines[self.pos]
                    if nxt.indent > indent:
                        value = self._parse_block(nxt.indent)
                    elif nxt.indent == indent and _is_list_item(nxt.text):
                        # YAML allows a block list at the same indent as its key.
                        value = self._parse_list(indent)
            else:
                value = _parse_value(rest, line.lineno)
                if self.pos < len(self.lines) and self.lines[self.pos].indent > indent:
                    nxt = self.lines[self.pos]
                    raise ValueError(f"line {nxt.lineno}: unexpected indentation")
            if key in result:
                raise ValueError(f"line {line.lineno}: duplicate key {key!r}")
            result[key] = value
        return result

    def _parse_list(self, indent: int) -> list[Any]:
        items: list[Any] = []
        while self.pos < len(self.lines):
            line = self.lines[self.pos]
            if line.indent < indent:
                break
            if line.indent > indent:
                raise ValueError(f"line {line.lineno}: unexpected indentation in list")
            if not _is_list_item(line.text):
                break
            raw_rest = line.text[1:]
            if raw_rest.strip() == "":
                self.pos += 1
                if self.pos < len(self.lines) and self.lines[self.pos].indent > indent:
                    items.append(self._parse_block(self.lines[self.pos].indent))
                else:
                    items.append(None)
                continue
            spaces_after_dash = len(raw_rest) - len(raw_rest.lstrip(" "))
            content = raw_rest.strip()
            virtual_indent = indent + 1 + spaces_after_dash
            if _is_list_item(content) or _looks_like_mapping_entry(content):
                # Re-read this line as the first line of a nested block whose
                # indentation is the column where the item content starts.
                self.lines[self.pos] = _Line(virtual_indent, content, line.lineno)
                if _is_list_item(content):
                    items.append(self._parse_list(virtual_indent))
                else:
                    items.append(self._parse_mapping(virtual_indent))
                continue
            self.pos += 1
            items.append(_parse_value(content, line.lineno))
            if self.pos < len(self.lines) and self.lines[self.pos].indent > indent:
                nxt = self.lines[self.pos]
                raise ValueError(f"line {nxt.lineno}: unexpected indentation")
        return items


def loads(text: str) -> Any:
    """Parse a YAML-subset document from ``text``."""
    if isinstance(text, (bytes, bytearray)):
        text = text.decode("utf-8")
    if not isinstance(text, str):
        raise TypeError("yaml_lite.loads() expects a str")
    lines = _preprocess(text)
    return _Parser(lines).parse()


def load_file(path: "str | Path") -> Any:
    """Parse a YAML-subset document from a UTF-8 file."""
    return loads(Path(path).read_text(encoding="utf-8"))


__all__ = ["loads", "load_file"]
