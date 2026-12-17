"""Tests for claude_paste_bridge.py. They use tests/fake_claude.py, so no Claude login is needed.

    python -m unittest discover -s tests -v
"""
import base64
import http.client
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(HERE))
import claude_paste_bridge as bridge  # noqa: E402

PNG = base64.b64encode(b"\x89PNG\r\n\x1a\n" + b"\x00" * 32).decode()
BMP = base64.b64encode(b"BM" + b"\x00" * 32).decode()


class BridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        # Keep the bridge's work folder and log out of the real %TEMP%\claude-paste-bridge.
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

    def chat(self, model="haiku", messages=None, stream=False, path="/api/chat"):
        messages = messages or [{"role": "system", "content": "SYS"}, {"role": "user", "content": "hello"}]
        status, raw = self.request("POST", path, {"model": model, "stream": stream, "messages": messages})
        return status, raw

    def report(self, raw):
        return json.loads(json.loads(raw)["message"]["content"])

    # --- discovery routes
    def test_root_and_tags(self):
        self.assertEqual(self.request("GET", "/")[1], "Ollama is running")
        status, raw = self.request("GET", "/api/tags")
        self.assertEqual(status, 200)
        self.assertEqual([m["name"] for m in json.loads(raw)["models"]], bridge.ALIASES)
        self.assertEqual(json.loads(self.request("GET", "/v1/models")[1])["object"], "list")

    # --- chat
    def test_chat_non_stream(self):
        status, raw = self.chat()
        self.assertEqual(status, 200)
        body = json.loads(raw)
        self.assertTrue(body["done"])
        r = self.report(raw)
        self.assertEqual(r["model"], "haiku")
        self.assertEqual(r["system"], "SYS")
        self.assertEqual(r["text"], "hello")
        self.assertTrue(r["tools_disabled"])
        self.assertTrue(r["safe_mode"])
        self.assertTrue(r["system_prompt_file"])

    def test_chat_stream_is_ndjson(self):
        status, raw = self.chat(stream=True)
        self.assertEqual(status, 200)
        lines = [json.loads(x) for x in raw.strip().splitlines()]
        self.assertEqual(len(lines), 2)
        self.assertFalse(lines[0]["done"])
        self.assertTrue(lines[1]["done"])
        self.assertEqual(json.loads(lines[0]["message"]["content"])["text"], "hello")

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
        r = self.report(self.chat(messages=[{"role": "user", "content": "x"}])[1])
        self.assertEqual(r["system"], bridge.DEFAULT_SYSTEM)

    def test_multi_turn_is_flattened(self):
        msgs = [{"role": "user", "content": "a"}, {"role": "assistant", "content": "b"}, {"role": "user", "content": "c"}]
        self.assertEqual(self.report(self.chat(messages=msgs)[1])["text"], "[user]\na\n[assistant]\nb\n[user]\nc")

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

    def test_bad_json(self):
        status, raw = self.request("POST", "/api/chat", b"{not json")
        self.assertEqual(status, 400)

    def test_no_content(self):
        status, _ = self.request("POST", "/api/chat", {"model": "haiku", "stream": False, "messages": []})
        self.assertEqual(status, 400)
        status, _ = self.request("POST", "/api/chat", {"model": "haiku", "stream": False})
        self.assertEqual(status, 400)

    def test_body_too_large(self):
        old = bridge.MAX_BODY
        bridge.MAX_BODY = 100
        try:
            status, _ = self.request("POST", "/api/chat", {"model": "haiku", "messages": [{"role": "user", "content": "x" * 500}]})
        finally:
            bridge.MAX_BODY = old
        self.assertEqual(status, 413)

    # --- OpenAI-compatible
    def test_openai(self):
        status, raw = self.request("POST", "/v1/chat/completions",
                                   {"model": "sonnet", "messages": [{"role": "developer", "content": "D"},
                                                                    {"role": "user", "content": [{"type": "text", "text": "q"}]}]})
        self.assertEqual(status, 200)
        r = json.loads(json.loads(raw)["choices"][0]["message"]["content"])
        self.assertEqual((r["model"], r["system"], r["text"]), ("sonnet", "D", "q"))

    def test_openai_stream(self):
        status, raw = self.request("POST", "/v1/chat/completions",
                                   {"model": "haiku", "stream": True, "messages": [{"role": "user", "content": "q"}]})
        self.assertEqual(status, 200)
        self.assertTrue(raw.rstrip().endswith("data: [DONE]"))

    def test_openai_error_shape(self):
        status, raw = self.request("POST", "/v1/chat/completions", {"model": "claude-fail", "messages": [{"role": "user", "content": "q"}]})
        self.assertEqual(status, 502)
        self.assertIn("message", json.loads(raw)["error"])

    # --- local-only guards
    def test_browser_origin_rejected(self):
        status, _ = self.request("POST", "/api/chat", {"model": "haiku", "messages": []}, {"Origin": "https://example.com"})
        self.assertEqual(status, 403)
        self.assertEqual(self.request("OPTIONS", "/api/chat")[0], 403)

    def test_foreign_host_rejected(self):
        status, _ = self.request("GET", "/api/tags", headers={"Host": "attacker.example"})
        self.assertEqual(status, 403)

    def test_ipv6_loopback(self):
        if self.srv.ipv6 is None:
            self.skipTest("IPv6 loopback not available")
        status, raw = self.request("GET", "/api/version", host="::1")
        self.assertEqual(status, 200)

    def test_temp_files_cleaned_up(self):
        self.chat()
        leftovers = [f for f in os.listdir(bridge.CFG.workdir) if f.startswith("system-")]
        self.assertEqual(leftovers, [])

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


if __name__ == "__main__":
    unittest.main()
