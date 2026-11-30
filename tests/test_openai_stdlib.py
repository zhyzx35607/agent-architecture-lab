from io import BytesIO
import json
from unittest import TestCase
from unittest.mock import Mock, patch
from urllib.error import HTTPError, URLError

from shared_sdk.openai_stdlib import OpenAIClient, OpenAIError, TokenUsage, estimate_tokens


class ClientTests(TestCase):
    def setUp(self):
        self.opener = Mock()
        self.sleep = Mock()
        self.client = OpenAIClient("test-only", opener=self.opener, sleep=self.sleep, timeout=2)

    def reply(self, payload):
        self.opener.open.return_value = BytesIO(json.dumps(payload).encode())

    def test_chat_request_and_usage(self):
        self.reply({"id": "chat", "choices": [{"message": {"content": "hello"}}],
                    "usage": {"prompt_tokens": 4, "completion_tokens": 1, "total_tokens": 5}})
        result = self.client.chat_completions("mock", [{"role": "user", "content": "hi"}], temperature=0)
        self.assertEqual((result.text, result.response_id, result.usage), ("hello", "chat", TokenUsage(4, 1, 5)))
        request = self.opener.open.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/chat/completions"))
        self.assertEqual(request.get_method(), "POST")
        self.assertEqual(request.get_header("Authorization"), "Bearer test-only")
        self.assertEqual(json.loads(request.data)["temperature"], 0)
        self.assertEqual(self.opener.open.call_args.kwargs["timeout"], 2)

    def test_chat_tool_call(self):
        self.reply({"choices": [{"message": {"content": None, "tool_calls": [
            {"type": "function", "id": "call_1", "function": {"name": "lookup", "arguments": '{"n":2}'}}
        ]}}]})
        tool = {"type": "function", "function": {"name": "lookup"}}
        result = self.client.chat_completions("mock", [], tools=[tool])
        self.assertEqual(result.text, "")
        self.assertEqual(result.calls[0].arguments, {"n": 2})
        self.assertEqual(json.loads(self.opener.open.call_args.args[0].data)["tools"], [tool])

    def test_responses_tool_and_text(self):
        self.reply({"output": [
            {"type": "message", "content": [{"type": "output_text", "text": "A"}, {"type": "output_text", "text": "B"}]},
            {"type": "function_call", "call_id": "call_2", "name": "lookup", "arguments": "{}"},
        ], "usage": {"input_tokens": 2, "output_tokens": 3}})
        result = self.client.responses("mock", "hi", previous_response_id="earlier")
        self.assertEqual((result.text, result.calls[0].id, result.usage), ("AB", "call_2", TokenUsage(2, 3, 5)))
        request = self.opener.open.call_args.args[0]
        self.assertTrue(request.full_url.endswith("/responses"))
        self.assertEqual(json.loads(request.data)["previous_response_id"], "earlier")

    def http_error(self, status):
        return HTTPError("https://example.invalid/hidden", status, "private response", {}, BytesIO(b"private body"))

    def test_transient_failures_back_off_then_succeed(self):
        self.opener.open.side_effect = [self.http_error(429), TimeoutError("private timeout"),
                                        BytesIO(b'{"output":[]}')]
        self.assertEqual(self.client.responses("mock", "hi").text, "")
        self.assertEqual([call.args[0] for call in self.sleep.call_args_list], [0.5, 1.0])

    def test_permanent_status_is_sanitized_without_retry(self):
        self.opener.open.side_effect = self.http_error(401)
        with self.assertRaises(OpenAIError) as caught:
            self.client.responses("mock", "private message")
        self.assertEqual(caught.exception.status, 401)
        self.assertNotIn("private", str(caught.exception))
        self.assertIsNone(caught.exception.__context__)
        self.sleep.assert_not_called()
        self.assertEqual(self.opener.open.call_count, 1)

    def test_transport_retry_exhaustion(self):
        self.opener.open.side_effect = URLError("private data")
        with self.assertRaises(OpenAIError) as caught:
            self.client.responses("mock", "hi")
        self.assertEqual(caught.exception.category, "transport")
        self.assertEqual(self.opener.open.call_count, 3)
        self.assertNotIn("private", str(caught.exception))

    def test_bad_json_is_sanitized(self):
        self.opener.open.return_value = BytesIO(b"private text")
        with self.assertRaisesRegex(OpenAIError, "invalid_response"):
            self.client.responses("mock", "hi")
        self.sleep.assert_not_called()

    def test_invalid_function_arguments_are_rejected(self):
        self.reply({"output": [{"type": "function_call", "call_id": "c", "name": "f", "arguments": "[]"}]})
        with self.assertRaisesRegex(OpenAIError, "invalid_response"):
            self.client.responses("mock", "hi")

    def test_invalid_usage_is_rejected(self):
        self.reply({"output": [], "usage": {"input_tokens": True, "output_tokens": 0}})
        with self.assertRaisesRegex(OpenAIError, "invalid_response"):
            self.client.responses("mock", "hi")

    @patch.dict("os.environ", {}, clear=True)
    def test_missing_key_stops_before_network(self):
        with self.assertRaisesRegex(OpenAIError, "credentials"):
            OpenAIClient(opener=self.opener).responses("mock", "hi")
        self.opener.open.assert_not_called()

    def test_host_validation(self):
        for url in ("http://example.invalid", "https://name@example.invalid", "https://example.invalid?query=1"):
            with self.subTest(url=url), self.assertRaises(ValueError):
                OpenAIClient("test-only", base_url=url)

    def test_streaming_requires_explicit_support(self):
        with self.assertRaisesRegex(OpenAIError, "unsupported_stream"):
            self.client.responses("mock", "hi", stream=True)
        self.opener.open.assert_not_called()

    def test_body_limit(self):
        self.opener.open.return_value = BytesIO(b"large")
        with patch("shared_sdk.openai_stdlib._MAX_BODY", 3), self.assertRaisesRegex(OpenAIError, "response_too_large"):
            self.client.responses("mock", "hi")

    def test_estimate_handles_whitespace_and_non_ascii(self):
        self.assertEqual(estimate_tokens("abcdefgh 你好!"), 5)
        self.assertEqual(estimate_tokens(" \t\n"), 0)
