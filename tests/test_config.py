"""Tests for yaml_lite.py and config.py (stdlib unittest, hermetic)."""

from __future__ import annotations

import copy
import json
import os
import sys
import tomllib
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from helpers import DEFAULT_CONFIG_TOML, temp_dir, write_text  # noqa: E402

from testgen_agent import yaml_lite  # noqa: E402
from testgen_agent.config import (  # noqa: E402
    DEFAULT_CONFIG,
    LLM_MODES,
    deep_merge,
    llm_env,
    llm_env_summary,
    load_config,
    validate_config,
)
from testgen_agent.errors import ConfigError  # noqa: E402


class YamlLiteStructureTests(unittest.TestCase):
    def test_nested_mappings(self) -> None:
        data = yaml_lite.loads(
            "name: demo\n"
            "agent:\n"
            "  max_iters: 3\n"
            "  nested:\n"
            "    deep: value\n"
            "  flag: true\n"
            "other: 1\n"
        )
        self.assertEqual(
            data,
            {
                "name": "demo",
                "agent": {"max_iters": 3, "nested": {"deep": "value"}, "flag": True},
                "other": 1,
            },
        )

    def test_list_of_mappings(self) -> None:
        data = yaml_lite.loads(
            "name: pilot\n"
            "runs:\n"
            "  - id: toy-b0\n"
            "    repo: examples/toy-java\n"
            "    condition: B0\n"
            "    repeats: 1\n"
            "  - id: toy-b1\n"
            "    repo: examples/toy-java\n"
            "    condition: B1\n"
            "    nested:\n"
            "      key: value\n"
        )
        self.assertEqual(data["name"], "pilot")
        self.assertEqual(len(data["runs"]), 2)
        self.assertEqual(
            data["runs"][0],
            {"id": "toy-b0", "repo": "examples/toy-java", "condition": "B0", "repeats": 1},
        )
        self.assertEqual(data["runs"][1]["nested"], {"key": "value"})

    def test_top_level_list_of_mappings(self) -> None:
        data = yaml_lite.loads("- id: a\n  repo: r1\n- id: b\n  repo: r2\n")
        self.assertEqual(data, [{"id": "a", "repo": "r1"}, {"id": "b", "repo": "r2"}])

    def test_block_lists_at_same_and_deeper_indent(self) -> None:
        same = yaml_lite.loads("key:\n- a\n- b\n")
        deeper = yaml_lite.loads("key:\n  - a\n  - b\n")
        self.assertEqual(same, {"key": ["a", "b"]})
        self.assertEqual(deeper, {"key": ["a", "b"]})
        inline_items = yaml_lite.loads("items:\n  - [1, 2]\n  - [3]\n")
        self.assertEqual(inline_items, {"items": [[1, 2], [3]]})
        nested_lists = yaml_lite.loads("- - a\n- - b\n")
        self.assertEqual(nested_lists, [["a"], ["b"]])
        list_of_lists_in_mapping = yaml_lite.loads("pairs:\n  - - 1\n    - 2\n")
        self.assertEqual(list_of_lists_in_mapping, {"pairs": [[1, 2]]})

    def test_comments_and_blank_lines(self) -> None:
        data = yaml_lite.loads(
            "# leading comment\n"
            "\n"
            "name: demo  # trailing comment\n"
            "quoted: \"keep # this\"  # but not this\n"
            "single: 'also # kept'\n"
            "hash: a#b\n"
            "   # indented comment only\n"
            "after: 2\n"
        )
        self.assertEqual(
            data,
            {
                "name": "demo",
                "quoted": "keep # this",
                "single": "also # kept",
                "hash": "a#b",
                "after": 2,
            },
        )

    def test_scalars(self) -> None:
        data = yaml_lite.loads(
            "int: 42\n"
            "negative: -7\n"
            "plus: +3\n"
            "float: 1.5\n"
            "sci: 2e3\n"
            "dotfloat: .5\n"
            "t1: true\n"
            "t2: True\n"
            "f1: false\n"
            "n1: null\n"
            "n2: ~\n"
            "n3:\n"
            "plain: hello world\n"
            "dq: \"line\\nbreak \\u0041\"\n"
            "sq: 'it''s'\n"
            "version: 1.0.0\n"
        )
        self.assertEqual(data["int"], 42)
        self.assertEqual(data["negative"], -7)
        self.assertEqual(data["plus"], 3)
        self.assertEqual(data["float"], 1.5)
        self.assertEqual(data["sci"], 2000.0)
        self.assertEqual(data["dotfloat"], 0.5)
        self.assertIs(data["t1"], True)
        self.assertIs(data["t2"], True)
        self.assertIs(data["f1"], False)
        self.assertIsNone(data["n1"])
        self.assertIsNone(data["n2"])
        self.assertIsNone(data["n3"])
        self.assertEqual(data["plain"], "hello world")
        self.assertEqual(data["dq"], "line\nbreak A")
        self.assertEqual(data["sq"], "it's")
        self.assertEqual(data["version"], "1.0.0")

    def test_inline_lists(self) -> None:
        data = yaml_lite.loads(
            "a: [1, 2, three]\n"
            "b: []\n"
            "c: [\"x, y\", 'z, w']\n"
            "d: [1, [2, 3], true]\n"
            "e: [a, b]  # trailing comment\n"
        )
        self.assertEqual(data["a"], [1, 2, "three"])
        self.assertEqual(data["b"], [])
        self.assertEqual(data["c"], ["x, y", "z, w"])
        self.assertEqual(data["d"], [1, [2, 3], True])
        self.assertEqual(data["e"], ["a", "b"])

    def test_quoted_keys(self) -> None:
        data = yaml_lite.loads('"a: b": c\n\'x\'\'y\': 1\nplain: 2\n')
        self.assertEqual(data, {"a: b": "c", "x'y": 1, "plain": 2})

    def test_top_level_scalar_and_block_scalar(self) -> None:
        self.assertEqual(yaml_lite.loads("hello\n"), "hello")
        self.assertEqual(yaml_lite.loads("42\n"), 42)
        self.assertEqual(yaml_lite.loads("key:\n  value\n"), {"key": "value"})
        self.assertEqual(yaml_lite.loads(""), None)
        self.assertEqual(yaml_lite.loads("# only comments\n\n"), None)

    def test_list_item_scalars_with_colons_are_not_mappings(self) -> None:
        data = yaml_lite.loads("- http://example.com\n- \"a: b\"\n- 12:30\n")
        self.assertEqual(data, ["http://example.com", "a: b", "12:30"])

    def test_list_of_mappings_with_nested_block_list(self) -> None:
        data = yaml_lite.loads(
            "runs:\n"
            "  - id: a\n"
            "    tags:\n"
            "      - x\n"
            "      - y\n"
            "  - id: b\n"
            "    tags: []\n"
        )
        self.assertEqual(data["runs"][0], {"id": "a", "tags": ["x", "y"]})
        self.assertEqual(data["runs"][1], {"id": "b", "tags": []})

    def test_load_file_and_input_types(self) -> None:
        tmp = temp_dir(self)
        path = write_text(tmp / "doc.yaml", "a: 1\nb:\n  - x\n")
        self.assertEqual(yaml_lite.load_file(path), {"a": 1, "b": ["x"]})
        self.assertEqual(yaml_lite.loads(b"a: 2\n"), {"a": 2})
        with self.assertRaises(TypeError):
            yaml_lite.loads(123)  # type: ignore[arg-type]
        with self.assertRaises(OSError):
            yaml_lite.load_file(tmp / "missing.yaml")

    def test_nested_structures_edge_cases(self) -> None:
        # A list at the same indent as its key inside a list item mapping.
        data = yaml_lite.loads("- id: a\n  tags:\n  - x\n  - y\n- id: b\n  tags: []\n")
        self.assertEqual(data, [{"id": "a", "tags": ["x", "y"]}, {"id": "b", "tags": []}])
        # Nested mapping value inside a list item mapping.
        self.assertEqual(yaml_lite.loads("- a:\n    b: 1\n  c: 2\n"), [{"a": {"b": 1}, "c": 2}])
        # Empty dash items followed by a nested block.
        self.assertEqual(yaml_lite.loads("-\n  a: 1\n-\n  - x\n"), [{"a": 1}, ["x"]])
        # Deeply nested list of mappings.
        deep = yaml_lite.loads("runs:\n  - id: a\n    nested:\n      - k: v\n        m: n\n")
        self.assertEqual(deep, {"runs": [{"id": "a", "nested": [{"k": "v", "m": "n"}]}]})
        # Colons in values and inline list items are not mapping separators.
        self.assertEqual(yaml_lite.loads("url: http://x:80/a\n"), {"url": "http://x:80/a"})
        self.assertEqual(yaml_lite.loads("a: [http://x:1, b]\n"), {"a": ["http://x:1", "b"]})
        # Comment after an empty mapping value still starts a nested block.
        self.assertEqual(yaml_lite.loads("a: # comment\n  b: 1\n"), {"a": {"b": 1}})
        # CRLF line endings are accepted.
        self.assertEqual(yaml_lite.loads("a: 1\r\nb:\r\n  - x\r\n"), {"a": 1, "b": ["x"]})


class YamlLiteErrorTests(unittest.TestCase):
    def assert_yaml_error(self, text: str, line: int, fragment: str = "") -> None:
        with self.assertRaises(ValueError) as ctx:
            yaml_lite.loads(text)
        message = str(ctx.exception)
        self.assertIn(f"line {line}", message, f"{message!r} for input {text!r}")
        if fragment:
            self.assertIn(fragment, message)

    def test_tab_indentation(self) -> None:
        self.assert_yaml_error("a:\n\tb: 1\n", 2, "tab")
        self.assert_yaml_error("\n\n# comment\na:\n\tb: 1\n", 5, "tab")

    def test_unterminated_quotes(self) -> None:
        self.assert_yaml_error('a: "oops\n', 1, "unterminated double-quoted")
        self.assert_yaml_error("a: 'oops\n", 1, "unterminated single-quoted")
        self.assert_yaml_error('a: "bad\\\n', 1, "unterminated escape")
        self.assert_yaml_error('a: "\\u12"\n', 1, "invalid \\u")
        self.assert_yaml_error('a: "x" trailing\n', 1, "unexpected text after quoted string")
        self.assert_yaml_error("a: 'x' trailing\n", 1, "unexpected text after quoted string")

    def test_inline_list_errors(self) -> None:
        self.assert_yaml_error("a: [1, 2\n", 1, "unterminated inline list")
        self.assert_yaml_error("a: [1, [2]\n", 1, "unterminated '['")
        self.assert_yaml_error("a: [1,,2]\n", 1, "empty item")
        self.assert_yaml_error("a: [1,]\n", 1, "empty item")
        self.assert_yaml_error("a: [1]]\n", 1, "unexpected ']'")
        self.assert_yaml_error('a: ["x]\n', 1, "unterminated quoted string")

    def test_indentation_errors(self) -> None:
        self.assert_yaml_error("  a: 1\n", 1, "unexpected indentation at start")
        self.assert_yaml_error("a: 1\n  b: 2\n", 2, "unexpected indentation")
        self.assert_yaml_error("a:\n  b: 1\n c: 2\n", 3, "unexpected indentation")
        self.assert_yaml_error("- a\n  - b\n", 2, "unexpected indentation")
        self.assert_yaml_error("a:\n  scalar\n  more\n", 3, "unexpected indentation")

    def test_structural_errors(self) -> None:
        self.assert_yaml_error("a: 1\na: 2\n", 2, "duplicate key")
        self.assert_yaml_error("- a: 1\n  a: 2\n", 2, "duplicate key")
        self.assert_yaml_error("a: 1\n- b\n", 2, "unexpected list item inside mapping")
        self.assert_yaml_error("hello\nworld\n", 2, "unexpected content")
        self.assert_yaml_error(": value\n", 1, "empty mapping key")
        self.assert_yaml_error("- a\nb: c\n", 2, "unexpected content")


class LoadConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = temp_dir(self)

    def test_defaults_equal_default_config(self) -> None:
        cfg = load_config()
        self.assertEqual(cfg, DEFAULT_CONFIG)
        # The returned dict is a deep copy.
        cfg["agent"]["max_iters"] = 999
        self.assertEqual(DEFAULT_CONFIG["agent"]["max_iters"], 2)

    def test_default_toml_matches_default_config(self) -> None:
        with open(DEFAULT_CONFIG_TOML, "rb") as handle:
            on_disk = tomllib.load(handle)
        self.assertEqual(on_disk, DEFAULT_CONFIG)
        self.assertEqual(
            sorted(on_disk), ["agent", "evaluation", "execution", "limits", "llm"]
        )
        validate_config(on_disk)

    def test_project_default_toml_is_loaded(self) -> None:
        project = self.tmp / "project"
        write_text(project / "configs/default.toml", "[agent]\nmax_iters = 4\n[llm]\ntemperature = 0.5\n")
        cfg = load_config(project_root=project)
        self.assertEqual(cfg["agent"]["max_iters"], 4)
        self.assertEqual(cfg["agent"]["token_budget"], DEFAULT_CONFIG["agent"]["token_budget"])
        self.assertEqual(cfg["llm"]["temperature"], 0.5)
        self.assertEqual(cfg["llm"]["mode"], DEFAULT_CONFIG["llm"]["mode"])
        # A project root without configs/default.toml falls back to DEFAULT_CONFIG.
        empty = self.tmp / "empty-project"
        empty.mkdir()
        self.assertEqual(load_config(project_root=empty), DEFAULT_CONFIG)

    def test_precedence_defaults_lt_file_lt_overrides(self) -> None:
        project = self.tmp / "project"
        write_text(
            project / "configs/default.toml",
            "[agent]\nmax_iters = 3\ntoken_budget = 111\n[llm]\nmax_retries = 1\n",
        )
        explicit = write_text(
            self.tmp / "cfg.toml",
            "[agent]\nmax_iters = 5\ntoken_budget = 222\n",
        )
        cfg_file_only = load_config(config_path=explicit, project_root=project)
        self.assertEqual(cfg_file_only["agent"]["max_iters"], 5)  # file beats project default
        self.assertEqual(cfg_file_only["agent"]["token_budget"], 222)
        self.assertEqual(cfg_file_only["llm"]["max_retries"], 1)  # untouched project default
        self.assertEqual(cfg_file_only["agent"]["timeout_seconds"], 1800)  # untouched DEFAULT_CONFIG

        cfg = load_config(
            config_path=explicit,
            overrides={"agent": {"max_iters": 7}},
            project_root=project,
        )
        self.assertEqual(cfg["agent"]["max_iters"], 7)  # overrides win
        self.assertEqual(cfg["agent"]["token_budget"], 222)
        self.assertEqual(cfg["llm"]["max_retries"], 1)

    def test_overrides_none_values_are_ignored_and_nested_merge(self) -> None:
        explicit = write_text(self.tmp / "cfg.toml", "[agent]\nmax_iters = 5\n")
        cfg = load_config(
            config_path=explicit,
            overrides={
                "agent": {"max_iters": None, "token_budget": 999},
                "evaluation": {"holdout_fraction": 0.25},
                "llm": None,
            },
        )
        self.assertEqual(cfg["agent"]["max_iters"], 5)
        self.assertEqual(cfg["agent"]["token_budget"], 999)
        self.assertEqual(cfg["evaluation"]["holdout_fraction"], 0.25)
        self.assertEqual(cfg["evaluation"]["split_seed"], 0)
        self.assertEqual(cfg["evaluation"]["hidden_test_globs"], [])
        self.assertEqual(cfg["llm"]["mode"], "api")
        validate_config(cfg)

    def test_lists_are_replaced_not_merged(self) -> None:
        project = self.tmp / "project"
        write_text(
            project / "configs/default.toml",
            '[evaluation]\nhidden_test_globs = ["a", "b"]\n',
        )
        explicit = write_text(
            self.tmp / "cfg.toml",
            '[evaluation]\nhidden_test_globs = ["c"]\n',
        )
        cfg = load_config(config_path=explicit, project_root=project)
        self.assertEqual(cfg["evaluation"]["hidden_test_globs"], ["c"])
        cfg2 = load_config(
            config_path=explicit,
            overrides={"evaluation": {"hidden_test_globs": ["d", "e"]}},
            project_root=project,
        )
        self.assertEqual(cfg2["evaluation"]["hidden_test_globs"], ["d", "e"])

    def test_deep_merge_does_not_mutate_inputs(self) -> None:
        base = {"a": {"x": 1, "y": 2}, "l": [1, 2]}
        override = {"a": {"y": 3, "z": 4}, "l": [9]}
        base_copy = copy.deepcopy(base)
        override_copy = copy.deepcopy(override)
        merged = deep_merge(base, override)
        self.assertEqual(merged, {"a": {"x": 1, "y": 3, "z": 4}, "l": [9]})
        self.assertEqual(base, base_copy)
        self.assertEqual(override, override_copy)
        merged["a"]["x"] = 100
        merged["l"].append(5)
        self.assertEqual(base, base_copy)
        self.assertEqual(override, override_copy)
        self.assertEqual(deep_merge(base, None), base)
        with self.assertRaises(ConfigError):
            deep_merge(base, "not-a-mapping")  # type: ignore[arg-type]

    def test_config_errors(self) -> None:
        with self.assertRaises(ConfigError):
            load_config(config_path=self.tmp / "missing.toml")
        bad = write_text(self.tmp / "bad.toml", "[agent\nmax_iters = 1\n")
        with self.assertRaises(ConfigError):
            load_config(config_path=bad)
        binary = self.tmp / "binary.toml"
        binary.write_bytes(b"\xff\xfe not utf-8")
        with self.assertRaises(ConfigError):
            load_config(config_path=binary)
        with self.assertRaises(ConfigError):
            load_config(overrides="nope")  # type: ignore[arg-type]
        bad_default = self.tmp / "project-bad"
        write_text(bad_default / "configs/default.toml", "not = [valid\n")
        with self.assertRaises(ConfigError):
            load_config(project_root=bad_default)


class ValidateConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self.cfg = copy.deepcopy(DEFAULT_CONFIG)

    def assert_invalid(self, cfg, fragment: str = "") -> None:
        with self.assertRaises(ConfigError) as ctx:
            validate_config(cfg)
        if fragment:
            self.assertIn(fragment, str(ctx.exception))

    def test_default_config_is_valid(self) -> None:
        validate_config(self.cfg)
        self.assertEqual(LLM_MODES, ("api", "fake", "none"))

    def test_rejects_bad_llm_mode(self) -> None:
        for mode in ("weird", "", None, 1, "API"):
            cfg = copy.deepcopy(self.cfg)
            cfg["llm"]["mode"] = mode
            with self.subTest(mode=mode):
                self.assert_invalid(cfg, "llm.mode")

    def test_rejects_bad_holdout_fraction(self) -> None:
        for value in (-0.1, 1.01, 2, -1, "0.5", True, None, float("nan"), float("inf")):
            cfg = copy.deepcopy(self.cfg)
            cfg["evaluation"]["holdout_fraction"] = value
            with self.subTest(value=value):
                self.assert_invalid(cfg, "holdout_fraction")
        for value in (0, 0.0, 0.25, 1, 1.0):
            cfg = copy.deepcopy(self.cfg)
            cfg["evaluation"]["holdout_fraction"] = value
            with self.subTest(valid=value):
                validate_config(cfg)

    def test_rejects_negative_budgets(self) -> None:
        for key in (
            "max_iters",
            "max_model_calls_per_iter",
            "max_model_calls_total",
            "max_tool_calls_per_iter",
            "token_budget",
            "no_improve_limit",
        ):
            cfg = copy.deepcopy(self.cfg)
            cfg["agent"][key] = -1
            with self.subTest(key=key):
                self.assert_invalid(cfg, f"agent.{key}")
        cfg = copy.deepcopy(self.cfg)
        cfg["llm"]["max_retries"] = -1
        self.assert_invalid(cfg, "llm.max_retries")
        cfg = copy.deepcopy(self.cfg)
        cfg["limits"]["max_file_bytes"] = -5
        self.assert_invalid(cfg, "limits.max_file_bytes")

    def test_rejects_non_positive_limits(self) -> None:
        for key in (
            "max_file_bytes",
            "max_read_lines",
            "max_read_chars",
            "max_search_results",
            "max_tool_output_chars",
            "raw_tail_chars",
        ):
            for value in (0, -1):
                cfg = copy.deepcopy(self.cfg)
                cfg["limits"][key] = value
                with self.subTest(key=key, value=value):
                    self.assert_invalid(cfg, f"limits.{key}")

    def test_zero_budgets_are_allowed(self) -> None:
        for key in (
            "max_iters",
            "max_model_calls_per_iter",
            "max_model_calls_total",
            "max_tool_calls_per_iter",
            "token_budget",
            "no_improve_limit",
        ):
            cfg = copy.deepcopy(self.cfg)
            cfg["agent"][key] = 0
            with self.subTest(key=key):
                validate_config(cfg)
        cfg = copy.deepcopy(self.cfg)
        cfg["llm"]["max_retries"] = 0
        validate_config(cfg)

    def test_rejects_bool_ints(self) -> None:
        for section, key in (
            ("agent", "max_iters"),
            ("agent", "token_budget"),
            ("agent", "max_model_calls_total"),
            ("llm", "max_tokens"),
            ("llm", "max_retries"),
            ("evaluation", "split_seed"),
            ("limits", "raw_tail_chars"),
        ):
            for value in (True, False):
                cfg = copy.deepcopy(self.cfg)
                cfg[section][key] = value
                with self.subTest(section=section, key=key, value=value):
                    self.assert_invalid(cfg, f"{section}.{key}")
        cfg = copy.deepcopy(self.cfg)
        cfg["llm"]["temperature"] = True
        self.assert_invalid(cfg, "llm.temperature")

    def test_rejects_bad_types(self) -> None:
        cases = [
            ("agent", "max_iters", "2"),
            ("agent", "max_iters", 2.0),
            ("agent", "max_iters", None),
            ("agent", "token_budget", "lots"),
            ("agent", "timeout_seconds", 0),
            ("agent", "timeout_seconds", -5),
            ("agent", "timeout_seconds", "60"),
            ("llm", "temperature", 2.5),
            ("llm", "temperature", -0.1),
            ("llm", "temperature", "hot"),
            ("llm", "max_tokens", 0),
            ("llm", "timeout_seconds", 0),
            ("execution", "test_timeout_s", 0),
            ("execution", "coverage_timeout_s", -1),
            ("execution", "mutation_timeout_s", "x"),
            ("limits", "max_read_lines", 1.5),
            ("limits", "max_tool_output_chars", None),
            ("evaluation", "split_seed", 1.5),
            ("evaluation", "hidden_test_globs", "*.java"),
            ("evaluation", "hidden_test_globs", [1]),
        ]
        for section, key, value in cases:
            cfg = copy.deepcopy(self.cfg)
            cfg[section][key] = value
            with self.subTest(section=section, key=key, value=value):
                self.assert_invalid(cfg, f"{section}.{key}")

    def test_rejects_non_string_keys_with_config_error(self) -> None:
        # Regression: non-string keys must raise ConfigError, not TypeError.
        cfg = copy.deepcopy(self.cfg)
        cfg[1] = {}
        self.assert_invalid(cfg, "unknown config section")
        cfg = copy.deepcopy(self.cfg)
        cfg["extra"] = {}
        cfg[3] = {}
        self.assert_invalid(cfg, "unknown config section")
        cfg = copy.deepcopy(self.cfg)
        cfg["agent"][2] = 1
        self.assert_invalid(cfg, "unknown key")

    def test_accepts_floats_where_numbers_are_expected(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        cfg["llm"]["temperature"] = 1.5
        cfg["agent"]["timeout_seconds"] = 10.5
        cfg["execution"]["test_timeout_s"] = 0.5
        validate_config(cfg)

    def test_rejects_missing_and_unknown_sections_or_keys(self) -> None:
        cfg = copy.deepcopy(self.cfg)
        del cfg["limits"]
        self.assert_invalid(cfg, "missing config section")
        cfg = copy.deepcopy(self.cfg)
        cfg["extra"] = {}
        self.assert_invalid(cfg, "unknown config section")
        cfg = copy.deepcopy(self.cfg)
        del cfg["agent"]["token_budget"]
        self.assert_invalid(cfg, "missing key")
        cfg = copy.deepcopy(self.cfg)
        cfg["agent"]["bogus"] = 1
        self.assert_invalid(cfg, "unknown key")
        cfg = copy.deepcopy(self.cfg)
        cfg["llm"] = "not-a-table"
        self.assert_invalid(cfg, "must be a mapping")
        self.assert_invalid("not-a-mapping", "must be a mapping")
        self.assert_invalid(None, "must be a mapping")


class LlmEnvTests(unittest.TestCase):
    def test_llm_env_reads_mapping(self) -> None:
        env = {
            "LLM_BASE_URL": " https://api.deepseek.com/v1 ",
            "LLM_API_KEY": " sk-test-key-1234567890 ",
            "LLM_MODEL": "deepseek-flash",
        }
        values = llm_env(env)
        self.assertEqual(
            values,
            {
                "base_url": "https://api.deepseek.com/v1",
                "api_key": "sk-test-key-1234567890",
                "model": "deepseek-flash",
            },
        )
        self.assertEqual(llm_env({}), {"base_url": "", "api_key": "", "model": ""})

    def test_llm_env_summary_never_exposes_the_key(self) -> None:
        secret = "sk-supersecret-abcdefgh12345678"
        env = {
            "LLM_BASE_URL": "https://api.deepseek.com/v1",
            "LLM_API_KEY": secret,
            "LLM_MODEL": "deepseek-flash",
        }
        summary = llm_env_summary(env)
        self.assertEqual(
            set(summary), {"base_url_set", "base_url_host", "api_key_set", "model_set", "model"}
        )
        self.assertTrue(summary["base_url_set"])
        self.assertEqual(summary["base_url_host"], "api.deepseek.com")
        self.assertTrue(summary["api_key_set"])
        self.assertTrue(summary["model_set"])
        self.assertEqual(summary["model"], "deepseek-flash")
        blob = json.dumps(summary) + repr(summary)
        self.assertNotIn(secret, blob)
        self.assertNotIn("supersecret", blob)
        for value in summary.values():
            self.assertNotIn(secret, str(value))

    def test_llm_env_summary_empty_and_schemeless(self) -> None:
        empty = llm_env_summary({})
        self.assertEqual(
            empty,
            {
                "base_url_set": False,
                "base_url_host": "",
                "api_key_set": False,
                "model_set": False,
                "model": "",
            },
        )
        schemeless = llm_env_summary({"LLM_BASE_URL": "api.example.com/v1"})
        self.assertEqual(schemeless["base_url_host"], "api.example.com")
        self.assertFalse(schemeless["api_key_set"])

    def test_llm_env_summary_reads_os_environ_when_env_is_none(self) -> None:
        secret = "sk-environ-secret-987654321"
        with mock.patch.dict(
            os.environ,
            {"LLM_API_KEY": secret, "LLM_BASE_URL": "https://example.org", "LLM_MODEL": "m1"},
            clear=False,
        ):
            summary = llm_env_summary()
        self.assertTrue(summary["api_key_set"])
        self.assertEqual(summary["base_url_host"], "example.org")
        self.assertNotIn(secret, json.dumps(summary))


if __name__ == "__main__":
    unittest.main()
