#!/usr/bin/env python3
"""
claude_paste_bridge.py - use Claude as the AI model in PowerToys Advanced Paste ("Paste with AI"),
or in any app that speaks the Ollama or OpenAI chat API, by running the Claude Code CLI (`claude -p`).

PowerToys Advanced Paste has no Anthropic/Claude provider, but its Ollama provider accepts any
endpoint URL and needs no API key. This script is a small Ollama-compatible (and OpenAI-compatible)
server on 127.0.0.1 that answers each chat request with one `claude -p` run, using whatever account
your Claude Code CLI is logged in with.

    python claude_paste_bridge.py                      # http://localhost:11435/, default model haiku
    python claude_paste_bridge.py --default-model sonnet --port 11435

PowerToys > Advanced Paste > Model providers > Add model > Ollama
    Endpoint URL: http://localhost:11435/
    Model name:   haiku | sonnet | opus | fable | a full claude-... model ID

Standard library only. https://github.com/jcmd13/powertoys-advanced-paste-claude
"""

from __future__ import annotations

import argparse
import base64
import binascii
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

__version__ = "1.1.0"

ALIASES = ["haiku", "sonnet", "opus", "fable"]
DEFAULT_PORT = 11435
DEFAULT_SYSTEM = "Reply with only the requested output. No preamble, no explanation, no code fences unless asked."
ALLOWED_HOSTS = {"localhost", "127.0.0.1", "::1"}
MODEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._\-\[\]]{0,99}$")  # also keeps names safe on a command line
MAX_BODY = 64 * 1024 * 1024  # big enough for screenshots sent as base64
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)  # no console flash per request on Windows

# Tools to block on old Claude Code versions that lack `--tools ""`.
FALLBACK_DISALLOWED = "Bash,PowerShell,Edit,Write,MultiEdit,NotebookEdit,Read,Glob,Grep,WebFetch,WebSearch,Task"

CFG = argparse.Namespace(logfile=None)
FEATURES: dict = {}
SLOTS = threading.BoundedSemaphore(4)
_log_lock = threading.Lock()


class BadRequest(ValueError):
    """The client sent something we can't use (HTTP 400)."""


class TooLarge(ValueError):
    """Request body over MAX_BODY (HTTP 413)."""


# --------------------------------------------------------------------------- helpers

def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")


def log(msg: str) -> None:
    line = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"
    with _log_lock:
        if sys.stdout is not None:  # None under pythonw
            try:
                print(line, flush=True)
            except OSError:
                pass
        if CFG.logfile:  # always kept, so a windowless run can be checked; never contains prompt text
            try:
                with open(CFG.logfile, "a", encoding="utf-8") as f:
                    f.write(line + "\n")
            except OSError:
                pass


def child_env() -> dict:
    # Don't let a bridge started from inside a Claude Code session look like a nested session.
    return {k: v for k, v in os.environ.items() if k != "CLAUDECODE"}


def resolve_model(name: str | None) -> str:
    """Map the model name a client sends to something `claude --model` accepts."""
    base = (name or "").strip().split(":", 1)[0]  # Ollama clients append tags like ":latest"
    low = base.lower()
    if low in ALIASES:
        return low
    if low.startswith("claude") and MODEL_RE.match(base):
        return base
    # Anything else (PowerToys' "llama3" placeholder, junk, odd characters) uses the default.
    return CFG.default_model


def sniff_media_type(data: bytes) -> str | None:
    if data.startswith(b"\x89PNG"):
        return "image/png"
    if data.startswith(b"\xff\xd8"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def image_block(b64: str) -> dict:
    if b64.startswith("data:"):
        b64 = b64.split(",", 1)[-1]
    b64 = "".join(b64.split())
    try:
        raw = base64.b64decode(b64, validate=True)
    except (binascii.Error, ValueError):
        raise BadRequest("An image was not valid base64.")
    media = sniff_media_type(raw)
    if not media:
        raise BadRequest("Unsupported image format. Claude accepts PNG, JPEG, GIF or WebP.")
    return {"type": "image", "source": {"type": "base64", "media_type": media, "data": b64}}


def build_turn(messages) -> tuple[str, list[dict]]:
    """Turn Ollama- or OpenAI-style messages into (system prompt, Claude content blocks)."""
    if not isinstance(messages, list):
        raise BadRequest("'messages' must be a list.")
    system_parts, convo = [], []
    for m in messages:
        if not isinstance(m, dict):
            raise BadRequest("Each message must be an object.")
        role = str(m.get("role") or "user")
        content = m.get("content") or ""
        if isinstance(content, list):  # OpenAI-style content parts
            text = "\n".join(str(p.get("text", "")) for p in content
                             if isinstance(p, dict) and p.get("type") == "text")
            images = []
            for p in content:
                if isinstance(p, dict) and p.get("type") == "image_url":
                    url = p.get("image_url")
                    url = url.get("url") if isinstance(url, dict) else url
                    if isinstance(url, str):
                        if not url.startswith("data:"):
                            raise BadRequest("Only inline (data: URL) images are supported.")
                        images.append(url)
        else:
            text, images = str(content), list(m.get("images") or [])
        if role in ("system", "developer"):
            system_parts.append(text)
        else:
            convo.append((role, text, images))

    blocks: list[dict] = []
    multi_turn = len(convo) > 1
    for role, text, images in convo:
        if text:
            # `claude -p` takes one user turn, so earlier turns are passed as a labelled transcript.
            blocks.append({"type": "text", "text": f"[{role}]\n{text}" if multi_turn else text})
        blocks.extend(image_block(i) for i in images)
    if not blocks:
        raise BadRequest("The request had no user content.")
    return "\n\n".join(p for p in system_parts if p.strip()) or DEFAULT_SYSTEM, blocks


# --------------------------------------------------------------------------- claude

def find_claude(explicit: str | None) -> list[str]:
    if explicit:
        path = explicit
    else:
        path = shutil.which("claude")
        if not path:
            home = os.path.expanduser("~")
            for cand in (os.path.join(home, ".local", "bin", "claude.exe"),
                         os.path.join(home, ".local", "bin", "claude"),
                         os.path.join(home, ".claude", "local", "claude")):
                if os.path.exists(cand):
                    path = cand
                    break
    if not path or not os.path.exists(path):
        raise SystemExit("Could not find the Claude Code CLI ('claude'). Install it, or pass --claude <path>.")
    if path.lower().endswith(".py"):  # lets the test suite use a fake claude script
        return [sys.executable, path]
    return [path]


def has_flag(help_text: str, flag: str) -> bool:
    return re.search(r"(?<![\w-])" + re.escape(flag) + r"(?![\w-])", help_text) is not None


def detect_features() -> None:
    """Check which flags this Claude Code version supports, so older versions still work."""
    run = lambda *a: subprocess.run(CFG.claude_cmd + list(a), capture_output=True, text=True, encoding="utf-8",
                                    errors="replace", timeout=60, env=child_env(), creationflags=NO_WINDOW,
                                    stdin=subprocess.DEVNULL)
    try:
        help_text = run("--help")
        help_text = (help_text.stdout or "") + (help_text.stderr or "")
        CFG.claude_version = ((run("--version").stdout or "").strip().splitlines() or ["unknown"])[0]
    except (OSError, subprocess.TimeoutExpired) as e:
        raise SystemExit(f"Could not run the Claude Code CLI ({CFG.claude_cmd[-1]}): {e}")
    for flag in ("--safe-mode", "--tools", "--no-session-persistence", "--input-format", "--effort",
                 "--strict-mcp-config", "--disallowedTools"):
        FEATURES[flag] = has_flag(help_text, flag)
    FEATURES["--system-prompt-file"] = has_flag(help_text, "--system-prompt-file") or "--system-prompt[-file]" in help_text
    if not FEATURES["--input-format"]:
        raise SystemExit("This Claude Code version is too old (no --input-format). Run `claude update`.")

    flags = []
    if FEATURES["--safe-mode"]:
        flags.append("--safe-mode")  # no CLAUDE.md, plugins, hooks or MCP servers: fast and clean
    elif FEATURES["--strict-mcp-config"]:
        flags.append("--strict-mcp-config")
        log("Note: this Claude Code has no --safe-mode; your CLAUDE.md, hooks and plugins may apply. Consider `claude update`.")
    if FEATURES["--tools"]:
        flags += ["--tools", ""]  # pure text transform: no file, shell or web tools
    elif FEATURES["--disallowedTools"]:
        flags += ["--disallowedTools", FALLBACK_DISALLOWED]
    if FEATURES["--no-session-persistence"]:
        flags.append("--no-session-persistence")  # don't fill /resume with clipboard jobs
    CFG.isolation_flags = flags


def run_claude(model: str, system: str, blocks: list[dict]) -> tuple[str, dict]:
    """Run one `claude -p` turn and return (text, usage)."""
    cmd = CFG.claude_cmd + ["-p", *CFG.isolation_flags, "--model", model,
                            "--input-format", "stream-json", "--output-format", "stream-json", "--verbose"]
    if CFG.effort and FEATURES.get("--effort"):
        cmd += ["--effort", CFG.effort]
    sp_path = None
    if FEATURES.get("--system-prompt-file"):
        # A file keeps arbitrary prompt text off the command line (length limits, quoting, .cmd shims).
        fd, sp_path = tempfile.mkstemp(prefix="system-", suffix=".txt", dir=CFG.workdir)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(system)
        cmd += ["--system-prompt-file", sp_path]
    else:
        if len(system) > 8000:
            blocks = [{"type": "text", "text": f"System instructions:\n{system}"}] + blocks
            system = DEFAULT_SYSTEM
        cmd += ["--system-prompt", system]
    stdin = json.dumps({"type": "user", "message": {"role": "user", "content": blocks}}) + "\n"
    try:
        proc = subprocess.run(cmd, input=stdin, capture_output=True, text=True, encoding="utf-8", errors="replace",
                              cwd=CFG.workdir, env=child_env(), timeout=CFG.timeout, creationflags=NO_WINDOW)
    finally:
        if sp_path:
            try:
                os.remove(sp_path)
            except OSError:
                pass
    result = None
    for line in (proc.stdout or "").splitlines():
        try:
            obj = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(obj, dict) and obj.get("type") == "result":
            result = obj
    if result is None:
        err = (proc.stderr or proc.stdout or "no output").strip()[-500:]
        raise RuntimeError(f"claude exited with code {proc.returncode}: {err}")
    if result.get("is_error") or result.get("subtype") != "success":
        msg = str(result.get("result") or result.get("subtype") or "unknown error")
        if "login" in msg.lower() or "api key" in msg.lower():
            msg += " (Run `claude` in a terminal and log in, then try again.)"
        raise RuntimeError(f"claude error: {msg}")
    return str(result.get("result") or ""), result.get("usage") or {}


# --------------------------------------------------------------------------- HTTP

def host_only(host_header: str) -> str:
    h = (host_header or "").strip().lower()
    if h.startswith("["):  # [::1]:11435
        return h[1:h.find("]")] if "]" in h else h
    return h.rsplit(":", 1)[0] if h.count(":") == 1 else h


class Handler(BaseHTTPRequestHandler):
    server_version = f"claude-paste-bridge/{__version__}"
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):  # no default access log (it would go to stderr)
        pass

    # --- plumbing
    def _guard(self) -> bool:
        if host_only(self.headers.get("Host", "")) not in ALLOWED_HOSTS:
            self._send(403, {"error": "Host not allowed (the bridge only answers on localhost)."})
            return False
        if self.headers.get("Origin"):  # browsers send Origin; desktop apps and scripts don't
            self._send(403, {"error": "Requests from web pages are not allowed."})
            return False
        return True

    def _send(self, code: int, body, content_type: str = "application/json"):
        if isinstance(body, bytes):
            data = body
        elif isinstance(body, str):
            data = body.encode("utf-8")
        else:
            data = json.dumps(body).encode("utf-8")
        try:
            self.send_response(code)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(data)
        except (BrokenPipeError, ConnectionResetError, ConnectionAbortedError):
            pass  # client gave up (e.g. user cancelled the paste)

    def _json_body(self) -> dict:
        try:
            n = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            raise BadRequest("Bad Content-Length.")
        if n > MAX_BODY:
            raise TooLarge(f"Request too large ({n} bytes; limit {MAX_BODY}).")
        try:
            body = json.loads(self.rfile.read(n) or b"{}")
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise BadRequest("Request body is not valid JSON.")
        if not isinstance(body, dict):
            raise BadRequest("Request body must be a JSON object.")
        return body

    def _complete(self, req: dict, messages) -> tuple[str, str, dict, float]:
        model = resolve_model(req.get("model"))
        system, blocks = build_turn(messages)
        t0 = time.time()
        with SLOTS:  # cap concurrent claude processes
            text, usage = run_claude(model, system, blocks)
        return model, text, usage, time.time() - t0

    # --- routes
    def do_HEAD(self):
        if self._guard():
            self._send(200, b"", "text/plain")

    def do_OPTIONS(self):  # CORS preflight: never allowed
        self._send(403, {"error": "Requests from web pages are not allowed."})

    def do_GET(self):
        if not self._guard():
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        if path == "":
            self._send(200, "Ollama is running", "text/plain")
        elif path == "/api/version":
            self._send(200, {"version": "0.12.0"})
        elif path in ("/api/tags", "/api/ps"):
            self._send(200, {"models": [
                {"name": a, "model": a, "modified_at": now_iso(), "size": 0, "digest": a,
                 "details": {"format": "api", "family": "claude", "families": ["claude"],
                             "parameter_size": "", "quantization_level": ""}} for a in ALIASES]})
        elif path == "/v1/models":
            self._send(200, {"object": "list",
                             "data": [{"id": a, "object": "model", "created": 0, "owned_by": "anthropic"} for a in ALIASES]})
        else:
            self._send(404, {"error": "not found"})

    def do_POST(self):
        if not self._guard():
            return
        path = self.path.split("?", 1)[0].rstrip("/")
        openai = path.startswith("/v1/")
        try:
            req = self._json_body()
            if path == "/api/show":
                self._send(200, {"modelfile": "", "parameters": "", "template": "",
                                 "details": {"format": "api", "family": "claude", "families": ["claude"]},
                                 "model_info": {}, "capabilities": ["completion", "vision"]})
            elif path in ("/api/chat", "/api/generate"):
                self._ollama(path, req)
            elif path == "/v1/chat/completions":
                self._openai(req)
            else:
                self._send(404, {"error": "not found"})
        except Exception as e:
            if isinstance(e, subprocess.TimeoutExpired):
                code, msg = 504, f"claude -p timed out after {CFG.timeout}s"
            elif isinstance(e, TooLarge):
                code, msg = 413, str(e)
            elif isinstance(e, (BadRequest, RuntimeError)):
                code, msg = (400 if isinstance(e, BadRequest) else 502), str(e)
            else:
                code, msg = 500, f"internal error: {e}"
                log(traceback.format_exc().strip())
            log(f"{path} failed ({code}): {msg}")
            if openai:
                self._send(code, {"error": {"message": msg, "type": "invalid_request_error" if code < 500 else "server_error"}})
            else:
                # OllamaSharp (used by PowerToys) only shows the error text from HTTP 400 responses.
                self._send(400 if code != 413 else 413, {"error": msg})

    def _ollama(self, path: str, req: dict):
        if path == "/api/generate":
            messages = ([{"role": "system", "content": req["system"]}] if req.get("system") else []) + \
                       [{"role": "user", "content": req.get("prompt", ""), "images": req.get("images") or []}]
        else:
            messages = req.get("messages")
        model, text, usage, secs = self._complete(req, messages)
        tokens_in = sum(usage.get(k, 0) or 0 for k in ("input_tokens", "cache_read_input_tokens", "cache_creation_input_tokens"))
        log(f"{path} model={model} in={tokens_in}tok out={usage.get('output_tokens', 0)}tok {secs:.1f}s")
        stats = {"done": True, "done_reason": "stop", "total_duration": int(secs * 1e9), "load_duration": 0,
                 "prompt_eval_count": tokens_in, "prompt_eval_duration": 0,
                 "eval_count": usage.get("output_tokens", 0), "eval_duration": int(secs * 1e9)}
        head = {"model": req.get("model") or model, "created_at": now_iso()}
        if path == "/api/chat":
            msg = lambda t: {"message": {"role": "assistant", "content": t}}
        else:
            msg = lambda t: {"response": t}
        if req.get("stream", True):  # Ollama streams unless told not to
            lines = [{**head, **msg(text), "done": False}, {**head, **msg(""), **stats}]
            self._send(200, "".join(json.dumps(x) + "\n" for x in lines), "application/x-ndjson")
        else:
            self._send(200, {**head, **msg(text), **stats})

    def _openai(self, req: dict):
        model, text, usage, secs = self._complete(req, req.get("messages"))
        log(f"/v1/chat/completions model={model} out={usage.get('output_tokens', 0)}tok {secs:.1f}s")
        cid, created = f"chatcmpl-{int(time.time() * 1000)}", int(time.time())
        p_tok, c_tok = usage.get("input_tokens", 0) or 0, usage.get("output_tokens", 0) or 0
        if req.get("stream"):
            base = {"id": cid, "object": "chat.completion.chunk", "created": created, "model": model}
            chunks = [{**base, "choices": [{"index": 0, "delta": {"role": "assistant", "content": text}, "finish_reason": None}]},
                      {**base, "choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}]
            body = "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"
            self._send(200, body, "text/event-stream")
        else:
            self._send(200, {"id": cid, "object": "chat.completion", "created": created, "model": model,
                             "choices": [{"index": 0, "message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                             "usage": {"prompt_tokens": p_tok, "completion_tokens": c_tok, "total_tokens": p_tok + c_tok}})


class BridgeServer(ThreadingHTTPServer):
    daemon_threads = True
    # On Windows, SO_REUSEADDR would let a second copy bind the same port and steal requests.
    # Ask for exclusive use instead, so a second copy fails fast with "port busy".
    allow_reuse_address = os.name != "nt"

    def server_bind(self):
        if os.name == "nt" and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def handle_error(self, request, client_address):
        log("request handler crashed:\n" + traceback.format_exc().strip())


class BridgeServer6(BridgeServer):
    # "localhost" resolves to ::1 first on Windows. Without an IPv6 listener every new connection
    # waits ~2 s for the refused ::1 attempt before falling back to 127.0.0.1.
    address_family = socket.AF_INET6


# --------------------------------------------------------------------------- startup

def build_server(argv=None) -> BridgeServer:
    global SLOTS
    ap = argparse.ArgumentParser(
        description="Ollama- and OpenAI-compatible local bridge to the Claude Code CLI (claude -p). "
                    "Made for PowerToys Advanced Paste, usable by any local app.")
    ap.add_argument("--port", type=int, default=int(os.environ.get("CLAUDE_BRIDGE_PORT", DEFAULT_PORT)),
                    help=f"port on 127.0.0.1 (default {DEFAULT_PORT}; real Ollama uses 11434). Env: CLAUDE_BRIDGE_PORT")
    ap.add_argument("--default-model", default=os.environ.get("CLAUDE_BRIDGE_MODEL", "haiku"),
                    help="model used when a client sends an unknown name such as 'llama3' (default haiku). Env: CLAUDE_BRIDGE_MODEL")
    ap.add_argument("--effort", choices=["low", "medium", "high", "xhigh", "max"], help="pass --effort to claude")
    ap.add_argument("--timeout", type=int, default=180, help="seconds to wait for each claude -p run (default 180)")
    ap.add_argument("--max-concurrent", type=int, default=4, help="most claude -p runs at once (default 4)")
    ap.add_argument("--claude", help="path to the claude executable (default: found on PATH)")
    ap.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    ap.parse_args(argv, namespace=CFG)

    # Run claude from an empty folder so no project files or CLAUDE.md come along. The log lives there too.
    CFG.workdir = os.path.join(tempfile.gettempdir(), "claude-paste-bridge")
    os.makedirs(CFG.workdir, exist_ok=True)
    CFG.logfile = os.path.join(CFG.workdir, "bridge.log")
    try:
        if os.path.getsize(CFG.logfile) > 1_000_000:
            os.replace(CFG.logfile, CFG.logfile + ".old")
    except OSError:
        pass

    try:
        if CFG.default_model.lower() in ALIASES:
            CFG.default_model = CFG.default_model.lower()
        elif not (CFG.default_model.lower().startswith("claude") and MODEL_RE.match(CFG.default_model)):
            raise SystemExit(f"--default-model must be one of {', '.join(ALIASES)} or a claude-... model ID.")
        if not 1 <= CFG.max_concurrent <= 64:
            raise SystemExit("--max-concurrent must be between 1 and 64.")
        SLOTS = threading.BoundedSemaphore(CFG.max_concurrent)
        CFG.claude_cmd = find_claude(CFG.claude)
        detect_features()
        try:
            srv = BridgeServer(("127.0.0.1", CFG.port), Handler)
        except OSError as e:
            raise SystemExit(f"Port {CFG.port} is busy ({e}). Is the bridge already running?")
    except SystemExit as e:
        log(str(e))  # pythonw has no console, so make sure the reason lands in the log
        raise
    port = srv.server_address[1]
    srv.ipv6 = None
    if socket.has_ipv6:
        try:
            srv.ipv6 = BridgeServer6(("::1", port), Handler)
        except OSError as e:  # IPv6 off or ::1 port taken: IPv4 still works, just slower via "localhost"
            log(f"Note: not listening on [::1]:{port} ({e}); use http://127.0.0.1:{port}/ for the fastest connection.")
    log(f"claude-paste-bridge {__version__} listening on http://localhost:{port}/ "
        f"(IPv4{' + IPv6' if srv.ipv6 else ''}; claude {CFG.claude_version} at {CFG.claude_cmd[-1]}, "
        f"default model {CFG.default_model}, pid {os.getpid()})")
    return srv


def main(argv=None):
    srv = build_server(argv)
    if srv.ipv6:
        threading.Thread(target=srv.ipv6.serve_forever, daemon=True).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        log("Stopped.")
    finally:
        srv.server_close()
        if srv.ipv6:
            srv.ipv6.server_close()


if __name__ == "__main__":
    main()
