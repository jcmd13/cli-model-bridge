"""Tests for cli_model_bridge.py. They use tests/fake_claude.py, so no Claude login is needed.

    python -m unittest discover -s tests -v
"""
import base64
import http.client
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import cli_model_bridge as bridge  # noqa: E402

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode()
BMP = base64.b64encode(b"BM" + b"\x00" * 32).decode()
USER = [{"role": "user", "content": "hello"}]


class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep the bridge's work folder and log out of the real %TEMP%\cli-model-bridge.
        cls.tmp = tempfile.mkdtemp()
        cls.old_tempdir, tempfile.tempdir = tempfile.tempdir, cls.tmp
        cls.srv = bridge.build_server(["--port", "0", "--claude", os.path.join(HERE, "fake_claude.py")])
        cls.port = cls.srv.server_address[1]
        for s in filter(None, [cls.srv, cls.srv.ipv6]):
            threading.Thread(target=s.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        for s in filter(None, [cls.srv, cls.srv.ipv6]):
            s.shutdown()
            s.server_close()
        tempfile.tempdir = cls.old_tempdir
        bridge.CFG.logfile = None
        shutil.rmtree(cls.tmp, ignore_errors=True)

    def request(self, method, path, body=None, headers=None, host="127.0.0.1"):
        conn = http.client.HTTPConnection(host, self.port, timeout=60)
        data = json.dumps(body).encode() if isinstance(body, (dict, list)) else body
        h = {"Content-Type": "application/json"}
        h.update(headers or {})
        conn.request(method, path, body=data, headers=h)
        resp = conn.getresponse()
        raw = resp.read().decode()
        conn.close()
        return resp.status, raw

    def chat(self, model="haiku", messages=None, stream=False, **extra):
        if messages is None:
            messages = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hello"}]
        return self.request("POST", "/api/chat", {"model": model, "stream": stream, "messages": messages, **extra})

    def report(self, raw):
        return json.loads(json.loads(raw)["message"]["content"])

    # --- discovery routes
    def test_root_and_tags(self):
        self.assertEqual(self.request("GET", "/")[1], "Ollama is running")
        status, raw = self.request("GET", "/api/tags")
        self.assertEqual(status, 200)
        self.assertEqual([m["name"] for m in json.loads(raw)["models"]], bridge.ALIASES)
        self.assertEqual(json.loads(self.request("GET", "/v1/models")[1])["object"], "list")

    # --- Ollama chat
    def test_chat_non_stream(self):
        status, raw = self.chat()
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(raw)["done"])
        r = self.report(raw)
        self.assertEqual((r["model"], r["system"], r["text"]), ("haiku", "SYS", "hello"))
        self.assertTrue(r["tools_disabled"])
        self.assertTrue(r["safe_mode"])
        self.assertTrue(r["system_prompt_file"])
        self.assertIsNone(r["schema"])

    def test_chat_stream_sends_deltas(self):
        status, raw = self.chat(stream=True)
        self.assertEqual(status, 200)
        lines = [json.loads(x) for x in raw.strip().splitlines()]
        self.assertEqual(len(lines), 3)  # two streamed deltas + the final "done" line
        self.assertEqual([x["done"] for x in lines], [False, False, True])
        text = "".join(x["message"]["content"] for x in lines)
        self.assertEqual(json.loads(text)["text"], "hello")

    def test_stream_defaults_to_true_like_ollama(self):
        status, raw = self.request("POST", "/api/chat", {"model": "haiku", "messages": USER})
        self.assertEqual(len(raw.strip().splitlines()), 3)

    def test_model_name_mapping(self):
        self.assertEqual(self.report(self.chat(model="sonnet:latest")[1])["model"], "sonnet")
        self.assertEqual(self.report(self.chat(model="llama3")[1])["model"], "haiku")
        self.assertEqual(self.report(self.chat(model="claude-opus-4-1")[1])["model"], "claude-opus-4-1")
        # Odd characters never reach the command line.
        self.assertEqual(self.report(self.chat(model="claude & calc")[1])["model"], "haiku")

    def test_generate(self):
        status, raw = self.request("POST", "/api/generate", {"model": "opus", "stream": False, "prompt": "hi", "system": "S"})
        self.assertEqual(status, 200)
        r = json.loads(json.loads(raw)["response"])
        self.assertEqual((r["model"], r["system"], r["text"]), ("opus", "S", "hi"))

    def test_default_system_prompt(self):
        r = self.report(self.chat(messages=USER)[1])
        self.assertEqual(r["system"], bridge.DEFAULT_SYSTEM)

    def test_multi_turn_is_flattened(self):
        msgs = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}]
        self.assertEqual(self.report(self.chat(messages=msgs)[1])["text"], "[user]\na\n[assistant]\nb\n[user]\nc")

    # --- JSON output
    def test_ollama_json_mode(self):
        status, raw = self.chat(messages=USER, format="json")
        self.assertEqual(status, 200)
        out = json.loads(json.loads(raw)["message"]["content"])
        self.assertEqual(out, {"answer": "structured", "schema_seen": {"type": "object"}})

    def test_ollama_json_schema_streamed_in_one_piece(self):
        schema = {"type": "object", "properties": {"city": {"type": "string"}}}
        status, raw = self.chat(messages=USER, stream=True, format=schema)
        lines = [json.loads(x) for x in raw.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertEqual(json.loads(lines[0]["message"]["content"])["schema_seen"], schema)

    def test_bad_format(self):
        self.assertEqual(self.chat(messages=USER, format=42)[0], 400)

    # --- images
    def test_image(self):
        msgs = [{"role": "user", "content": "read this", "images": [PNG]}]
        self.assertEqual(self.report(self.chat(messages=msgs)[1])["images"], ["image/png"])

    def test_unsupported_image(self):
        status, raw = self.chat(messages=[{"role": "user", "content": "x", "images": [BMP]}])
        self.assertEqual(status, 400)
        self.assertIn("Unsupported image format", json.loads(raw)["error"])

    # --- errors
    def test_claude_error_is_readable_400(self):
        status, raw = self.chat(model="claude-fail")
        self.assertEqual(status, 400)  # OllamaSharp (PowerToys) only shows error text for 400
        self.assertIn("issue with the selected model", json.loads(raw)["error"])

    def test_claude_error_while_streaming_is_still_a_400(self):
        # Nothing was streamed yet, so the response can still carry a proper error status.
        status, raw = self.chat(model="claude-fail", stream=True)
        self.assertEqual(status, 400)

    def test_timeout_kills_claude(self):
        old = bridge.CFG.timeout
        bridge.CFG.timeout = 1
        try:
            status, raw = self.chat(model="claude-slow")
        finally:
            bridge.CFG.timeout = old
        self.assertEqual(status, 400)
        self.assertIn("timed out", json.loads(raw)["error"])

    def test_bad_json(self):
        self.assertEqual(self.request("POST", "/api/chat", b"{not json")[0], 400)

    def test_no_content(self):
        self.assertEqual(self.request("POST", "/api/chat", {"model": "haiku", "stream": False, "messages": []})[0], 400)
        self.assertEqual(self.request("POST", "/api/chat", {"model": "haiku", "stream": False})[0], 400)

    def test_body_too_large(self):
        old = bridge.MAX_BODY
        bridge.MAX_BODY = 100
        try:
            status, _ = self.request("POST", "/api/chat", {"model": "haiku", "messages": [{"role": "user", "content": "x" * 500}]})
        finally:
            bridge.MAX_BODY = old
        self.assertEqual(status, 413)

    def test_embeddings_not_supported(self):
        status, raw = self.request("POST", "/v1/embeddings", {"model": "haiku", "input": "x"})
        self.assertEqual(status, 400)
        self.assertIn("Embeddings", json.loads(raw)["error"]["message"])
        self.assertEqual(self.request("POST", "/api/embed", {"model": "haiku", "input": "x"})[0], 400)

    # --- OpenAI-compatible
    def test_openai(self):
        status, raw = self.request("POST", "/v1/chat/completions",
                                   {"model": "sonnet", "messages": [{"role": "developer", "content": "D"},
                                                                    {"role": "user", "content": [{"type": "text", "text": "q"}]}]})
        self.assertEqual(status, 200)
        body = json.loads(raw)
        r = json.loads(body["choices"][0]["message"]["content"])
        self.assertEqual((r["model"], r["system"], r["text"]), ("sonnet", "D", "q"))
        self.assertEqual(body["usage"]["total_tokens"], 15)

    def test_openai_unknown_model_uses_default(self):
        status, raw = self.request("POST", "/v1/chat/completions", {"model": "gpt-4o", "messages": USER})
        self.assertEqual(json.loads(json.loads(raw)["choices"][0]["message"]["content"])["model"], "haiku")

    def test_openai_stream(self):
        status, raw = self.request("POST", "/v1/chat/completions",
                                   {"model": "haiku", "stream": True, "stream_options": {"include_usage": True},
                                    "messages": USER})
        self.assertEqual(status, 200)
        events = [x[6:] for x in raw.split("\n\n") if x.startswith("data: ")]
        self.assertEqual(events[-1], "[DONE]")
        chunks = [json.loads(e) for e in events[:-1]]
        text = "".join(c["choices"][0]["delta"].get("content", "") for c in chunks if c["choices"])
        self.assertEqual(json.loads(text)["text"], "hello")
        self.assertEqual(chunks[0]["choices"][0]["delta"]["role"], "assistant")
        self.assertEqual(chunks[-1]["usage"]["completion_tokens"], 5)

    def test_openai_json_schema(self):
        schema = {"type": "object", "properties": {"n": {"type": "integer"}}}
        status, raw = self.request("POST", "/v1/chat/completions",
                                   {"model": "haiku", "messages": USER,
                                    "response_format": {"type": "json_schema", "json_schema": {"name": "x", "schema": schema}}})
        self.assertEqual(status, 200)
        out = json.loads(json.loads(raw)["choices"][0]["message"]["content"])
        self.assertEqual(out["schema_seen"], schema)

    def test_openai_json_object(self):
        status, raw = self.request("POST", "/v1/chat/completions",
                                   {"model": "haiku", "messages": USER, "response_format": {"type": "json_object"}})
        out = json.loads(json.loads(raw)["choices"][0]["message"]["content"])
        self.assertEqual(out["schema_seen"], {"type": "object"})

    def test_openai_error_shape(self):
        status, raw = self.request("POST", "/v1/chat/completions", {"model": "claude-fail", "messages": USER})
        self.assertEqual(status, 502)
        self.assertIn("message", json.loads(raw)["error"])

    # --- local-only guards
    def test_browser_origin_rejected(self):
        status, _ = self.request("POST", "/api/chat", {"model": "haiku", "messages": []}, {"Origin": "https://example.com"})
        self.assertEqual(status, 403)
        self.assertEqual(self.request("OPTIONS", "/api/chat")[0], 403)

    def test_foreign_host_rejected(self):
        self.assertEqual(self.request("GET", "/api/tags", headers={"Host": "attacker.example"})[0], 403)

    def test_ipv6_loopback(self):
        if self.srv.ipv6 is None:
            self.skipTest("IPv6 loopback not available")
        self.assertEqual(self.request("GET", "/api/version", host="::1")[0], 200)

    def test_temp_files_cleaned_up(self):
        self.chat()
        self.assertEqual([f for f in os.listdir(bridge.CFG.workdir) if f.startswith("system-")], [])

    def test_second_copy_cannot_share_port(self):
        with self.assertRaises(OSError):
            bridge.BridgeServer(("127.0.0.1", self.port), bridge.Handler)


class HelperTest(unittest.TestCase):
    def test_host_only(self):
        self.assertEqual(bridge.host_only("localhost:11435"), "localhost")
        self.assertEqual(bridge.host_only("[::1]:11435"), "::1")
        self.assertEqual(bridge.host_only("127.0.0.1"), "127.0.0.1")

    def test_has_flag(self):
        self.assertTrue(bridge.has_flag("  --tools <tools...>", "--tools"))
        self.assertFalse(bridge.has_flag("  --disallowed-tools <x>", "--tools"))

    def test_requested_schema(self):
        self.assertIsNone(bridge.requested_schema({}, openai=False))
        self.assertEqual(bridge.requested_schema({"format": "json"}, openai=False), {"type": "object"})
        self.assertIsNone(bridge.requested_schema({"response_format": {"type": "text"}}, openai=True))
        with self.assertRaises(bridge.BadRequest):
            bridge.requested_schema({"response_format": {"type": "json_schema"}}, openai=True)


if __name__ == "__main__":
    unittest.main()
