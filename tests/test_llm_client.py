"""Tests for ChatCompletionsClient against a local stdlib HTTP server.

Uses ``http.server.ThreadingHTTPServer`` bound to 127.0.0.1 on an ephemeral
port; no external network is contacted. Retry backoff is patched so the tests
stay fast.
"""

from __future__ import annotations

import json
import os
import sys
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from testgen_agent.errors import LLMError  # noqa: E402
from testgen_agent.llm import ChatCompletionsClient  # noqa: E402
from testgen_agent.models import LLMUsage, ToolCall  # noqa: E402

API_KEY = "sk-test-key-1234567890"
MODEL = "test-model"

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "finish",
            "description": "Finish the round.",
            "parameters": {"type": "object", "properties": {}, "required": []},
        },
    }
]


def success_payload(
    *,
    content: str = "hello",
    tool_calls: list[dict] | None = None,
    usage: dict | None = None,
    finish_reason: str = "tool_calls",
) -> dict:
    message: dict = {"role": "assistant", "content": content}
    if tool_calls is not None:
        message["tool_calls"] = tool_calls
    payload: dict = {
        "id": "chatcmpl-test",
        "object": "chat.completion",
        "choices": [{"index": 0, "message": message, "finish_reason": finish_reason}],
    }
    if usage is not None:
        payload["usage"] = usage
    return payload


class LocalChatServer:
    """ThreadingHTTPServer on 127.0.0.1:0 replaying a scripted response list."""

    def __init__(self, responses: list[tuple[int, object]]) -> None:
        self.responses = list(responses)
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def do_POST(self) -> None:  # noqa: N802 - http.server API
                length = int(self.headers.get("Content-Length", "0") or 0)
                raw = self.rfile.read(length) if length else b""
                try:
                    body = json.loads(raw.decode("utf-8")) if raw else None
                except json.JSONDecodeError:
                    body = raw.decode("utf-8", errors="replace")
                outer.requests.append(
                    {
                        "method": self.command,
                        "path": self.path,
                        "headers": {k.lower(): v for k, v in self.headers.items()},
                        "body": body,
                    }
                )
                if outer.responses:
                    status, payload = outer.responses.pop(0)
                else:
                    status, payload = 500, {"error": "no scripted response left"}
                if isinstance(payload, (dict, list)):
                    data = json.dumps(payload).encode("utf-8")
                elif isinstance(payload, str):
                    data = payload.encode("utf-8")
                else:
                    data = bytes(payload)
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: object) -> None:  # noqa: A002
                return

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.host, self.port = self.server.server_address
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    @property
    def origin(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    @property
    def base_url(self) -> str:
        return f"{self.origin}/v1"

    def __enter__(self) -> "LocalChatServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=5)


class ChatCompletionsClientTests(unittest.TestCase):
    def setUp(self) -> None:
        # Localhost-only: make sure no inherited proxy setting reroutes the request.
        env_patch = mock.patch.dict(
            os.environ,
            {
                "no_proxy": "127.0.0.1,localhost",
                "NO_PROXY": "127.0.0.1,localhost",
            },
            clear=False,
        )
        env_patch.start()
        self.addCleanup(env_patch.stop)
        for key in ("http_proxy", "https_proxy", "HTTP_PROXY", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"):
            os.environ.pop(key, None)

    def make_client(self, base_url: str, **kwargs) -> ChatCompletionsClient:
        defaults = {
            "api_key": API_KEY,
            "model": MODEL,
            "temperature": 0.25,
            "max_tokens": 321,
            "timeout_seconds": 10,
            "max_retries": 3,
        }
        defaults.update(kwargs)
        return ChatCompletionsClient(base_url=base_url, **defaults)

    def test_request_path_headers_body_and_response_parsing(self) -> None:
        payload = success_payload(
            content="done",
            tool_calls=[
                {
                    "id": "call_abc",
                    "type": "function",
                    "function": {
                        "name": "finish",
                        "arguments": json.dumps({"summary": "all set", "stop": True}),
                    },
                },
                {
                    "type": "function",
                    "function": {"name": "list_files", "arguments": {}},
                },
            ],
            usage={"prompt_tokens": 11, "completion_tokens": 22, "total_tokens": 33},
            finish_reason="tool_calls",
        )
        messages = [
            {"role": "system", "content": "you are a test agent"},
            {"role": "user", "content": "write tests"},
        ]
        with LocalChatServer([(200, payload)]) as server:
            client = self.make_client(server.base_url)
            response = client.chat(messages, tools=TOOLS)
            self.assertEqual(len(server.requests), 1)
            request = server.requests[0]
            self.assertEqual(request["method"], "POST")
            self.assertEqual(request["path"], "/v1/chat/completions")
            self.assertEqual(request["headers"]["authorization"], f"Bearer {API_KEY}")
            self.assertEqual(request["headers"]["content-type"], "application/json")
            self.assertEqual(request["headers"]["accept"], "application/json")
            body = request["body"]
            self.assertEqual(body["model"], MODEL)
            self.assertEqual(body["messages"], messages)
            self.assertEqual(body["tools"], TOOLS)
            self.assertEqual(body["tool_choice"], "auto")
            self.assertEqual(body["temperature"], 0.25)
            self.assertEqual(body["max_tokens"], 321)

        self.assertEqual(response.content, "done")
        self.assertEqual(response.finish_reason, "tool_calls")
        self.assertEqual(response.usage, LLMUsage(11, 22, 33))
        self.assertEqual(len(response.tool_calls), 2)
        self.assertEqual(
            response.tool_calls[0],
            ToolCall(id="call_abc", name="finish", arguments={"summary": "all set", "stop": True}),
        )
        # A tool call without an id gets a deterministic synthetic id.
        self.assertEqual(
            response.tool_calls[1],
            ToolCall(id="call-2", name="list_files", arguments={}),
        )

    def test_without_tools_omits_tools_and_tool_choice(self) -> None:
        payload = success_payload(content="plain", finish_reason="stop")
        with LocalChatServer([(200, payload)]) as server:
            client = self.make_client(server.base_url)
            response = client.chat([{"role": "user", "content": "hi"}])
            body = server.requests[0]["body"]
        self.assertNotIn("tools", body)
        self.assertNotIn("tool_choice", body)
        self.assertEqual(response.content, "plain")
        self.assertEqual(response.tool_calls, [])
        self.assertEqual(response.usage, LLMUsage(0, 0, 0))

    def test_base_url_ending_with_chat_completions_is_not_doubled(self) -> None:
        for base_url in (
            f"http://127.0.0.1:{{port}}/v1/chat/completions",
            f"http://127.0.0.1:{{port}}/v1/chat/completions/",
        ):
            with LocalChatServer([(200, success_payload())]) as server:
                url = base_url.format(port=server.port)
                client = self.make_client(url)
                client.chat([{"role": "user", "content": "hi"}])
                self.assertEqual(server.requests[0]["path"], "/v1/chat/completions")

    def test_usage_total_defaults_to_prompt_plus_completion(self) -> None:
        payload = success_payload(usage={"prompt_tokens": 5, "completion_tokens": 7})
        with LocalChatServer([(200, payload)]) as server:
            client = self.make_client(server.base_url)
            response = client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(response.usage, LLMUsage(5, 7, 12))

    def test_tool_call_arguments_parsing_edge_cases(self) -> None:
        payload = success_payload(
            tool_calls=[
                {
                    "id": "call_bad_json",
                    "type": "function",
                    "function": {"name": "write_test", "arguments": "{not json"},
                },
                {
                    "id": "call_dict",
                    "type": "function",
                    "function": {"name": "read_file", "arguments": {"path": "a.txt"}},
                },
                {
                    "id": "call_list",
                    "type": "function",
                    "function": {"name": "list_files", "arguments": ["a", "b"]},
                },
            ]
        )
        with LocalChatServer([(200, payload)]) as server:
            client = self.make_client(server.base_url)
            response = client.chat([{"role": "user", "content": "hi"}])
        calls = {call.name: call for call in response.tool_calls}
        self.assertEqual(calls["write_test"].arguments, {"_raw_arguments": "{not json"})
        self.assertEqual(calls["read_file"].arguments, {"path": "a.txt"})
        self.assertEqual(calls["list_files"].arguments, {"value": ["a", "b"]})

    def test_401_is_an_immediate_error_without_leaking_the_key(self) -> None:
        body = {"error": f"invalid api key: {API_KEY}", "code": "invalid_api_key"}
        with LocalChatServer([(401, body)]) as server:
            client = self.make_client(server.base_url)
            with mock.patch("testgen_agent.llm.time.sleep") as sleep:
                with self.assertRaises(LLMError) as ctx:
                    client.chat([{"role": "user", "content": "hi"}], tools=TOOLS)
            self.assertEqual(len(server.requests), 1)  # client errors are not retried
        sleep.assert_not_called()
        message = str(ctx.exception)
        self.assertIn("HTTP 401", message)
        self.assertNotIn(API_KEY, message)
        self.assertNotIn("sk-", message)
        self.assertIn("[REDACTED]", message)

    def test_400_and_403_are_not_retried(self) -> None:
        for status in (400, 403):
            with self.subTest(status=status):
                with LocalChatServer([(status, {"error": "nope"})]) as server:
                    client = self.make_client(server.base_url)
                    with mock.patch("testgen_agent.llm.time.sleep") as sleep:
                        with self.assertRaises(LLMError) as ctx:
                            client.chat([{"role": "user", "content": "hi"}])
                    self.assertEqual(len(server.requests), 1)
                sleep.assert_not_called()
                self.assertIn(f"HTTP {status}", str(ctx.exception))

    def test_429_then_success_retries(self) -> None:
        responses = [
            (429, {"error": "rate limited"}),
            (200, success_payload(content="after retry", finish_reason="stop")),
        ]
        with LocalChatServer(responses) as server:
            client = self.make_client(server.base_url, max_retries=3)
            with mock.patch("testgen_agent.llm.time.sleep") as sleep:
                response = client.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(len(server.requests), 2)
        self.assertEqual(response.content, "after retry")
        self.assertEqual(sleep.call_args_list, [mock.call(0.5)])

    def test_5xx_retries_then_llm_error(self) -> None:
        responses = [
            (503, {"error": "unavailable 1"}),
            (502, {"error": "bad gateway"}),
            (500, {"error": "boom"}),
        ]
        with LocalChatServer(responses) as server:
            client = self.make_client(server.base_url, max_retries=2)
            with mock.patch("testgen_agent.llm.time.sleep") as sleep:
                with self.assertRaises(LLMError) as ctx:
                    client.chat([{"role": "user", "content": "hi"}])
            # max_retries=2 -> 3 attempts total.
            self.assertEqual(len(server.requests), 3)
        self.assertEqual(sleep.call_args_list, [mock.call(0.5), mock.call(1.0)])
        self.assertIn("HTTP 500", str(ctx.exception))

    def test_5xx_then_success_retries(self) -> None:
        responses = [
            (500, {"error": "boom"}),
            (200, success_payload(content="recovered", finish_reason="stop")),
        ]
        with LocalChatServer(responses) as server:
            client = self.make_client(server.base_url, max_retries=1)
            with mock.patch("testgen_agent.llm.time.sleep") as sleep:
                response = client.chat([{"role": "user", "content": "hi"}])
            self.assertEqual(len(server.requests), 2)
        self.assertEqual(response.content, "recovered")
        self.assertEqual(sleep.call_args_list, [mock.call(0.5)])

    def test_invalid_json_response_raises_llm_error(self) -> None:
        with LocalChatServer([(200, "not json at all")]) as server:
            client = self.make_client(server.base_url)
            with self.assertRaises(LLMError) as ctx:
                client.chat([{"role": "user", "content": "hi"}])
        self.assertIn("not valid JSON", str(ctx.exception))

    def test_response_without_choices_raises_llm_error(self) -> None:
        with LocalChatServer([(200, {"choices": []})]) as server:
            client = self.make_client(server.base_url)
            with self.assertRaises(LLMError) as ctx:
                client.chat([{"role": "user", "content": "hi"}])
        self.assertIn("no choices", str(ctx.exception))

    def test_connection_error_retries_then_llm_error(self) -> None:
        # Grab a free port by starting and stopping a server, then talk to the closed port.
        with LocalChatServer([]) as server:
            closed_url = server.base_url
        client = self.make_client(closed_url, max_retries=1, timeout_seconds=2)
        with mock.patch("testgen_agent.llm.time.sleep") as sleep:
            with self.assertRaises(LLMError) as ctx:
                client.chat([{"role": "user", "content": "hi"}])
        self.assertEqual(len(sleep.call_args_list), 1)
        self.assertIn("network/timeout error", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
