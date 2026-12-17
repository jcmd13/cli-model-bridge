# CLI Model Bridge

**Use Claude from apps that only speak the Ollama or OpenAI API.** CLI Model Bridge is a small
local server that looks like Ollama (and like an OpenAI-compatible endpoint) to your apps, and
answers each request by running the Claude Code CLI (`claude -p`) on your computer, signed in with
your own account.

[![tests](https://github.com/jcmd13/cli-model-bridge/actions/workflows/tests.yml/badge.svg)](https://github.com/jcmd13/cli-model-bridge/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Windows | macOS | Linux](https://img.shields.io/badge/platform-Windows%20%7C%20macOS%20%7C%20Linux-0078D6)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

![Demo: a rough note is copied, Win+Shift+V opens PowerToys Advanced Paste, "Rewrite as a friendly, professional email" is typed, and Claude Haiku's rewrite is previewed and pasted back](docs/images/advanced-paste-demo.gif)

<sub>Recorded on Windows 11 with PowerToys 0.102 and Claude Haiku, pasting into a sample compose window. Typing is sped up; the wait for Claude is real time.</sub>

Lots of tools let you plug in a local Ollama server or an "OpenAI-compatible" base URL but have
no Claude option: clipboard tools, chat front-ends, note apps, editor plugins, scripts. Point
them at CLI Model Bridge and pick `haiku`, `sonnet`, `opus` or `fable` as the model. No Anthropic
API key setup in the app, no OpenAI key, no local LLM.

- One Python file, standard library only. Nothing to `pip install`.
- Ollama API (`/api/chat`, `/api/generate`, `/api/tags`) and OpenAI API (`/v1/chat/completions`, `/v1/models`).
- Real streaming, JSON mode and JSON-schema output, and images (PNG, JPEG, GIF, WebP).
- Claude runs with all tools off and in safe mode: text and images in, text out.
- Loopback only, refuses web pages, starts at login on Windows with no window.

**Featured use: [Claude in PowerToys Advanced Paste](docs/powertoys-advanced-paste.md)**
(*Paste with AI* on Windows), through its Ollama provider.

```mermaid
flowchart LR
    A["PowerToys Advanced Paste<br/>and other Ollama apps"] -- "Ollama API<br/>localhost:11435" --> B["CLI Model Bridge"]
    C["OpenAI-compatible apps<br/>and scripts"] -- "OpenAI API<br/>localhost:11435/v1" --> B
    B -- "claude -p" --> D["Claude Code CLI"] --> E["Claude<br/>(Haiku, Sonnet, Opus)"]
```

## Contents

- [What it's good for, and what it isn't](#what-its-good-for-and-what-it-isnt)
- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Connect an app](#connect-an-app)
- [Choosing a model](#choosing-a-model)
- [API reference](#api-reference)
- [Start at login, stop, uninstall (Windows)](#start-at-login-stop-uninstall-windows)
- [Use it within your Claude plan's terms](#use-it-within-your-claude-plans-terms)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)
- [How it works](#how-it-works)
- [Security and privacy](#security-and-privacy)
- [Development](#development)
- [Upgrading from v1.1](#upgrading-from-v11)

## What it's good for, and what it isn't

| Works well | Won't work |
| --- | --- |
| One-shot text jobs: fix, rewrite, translate, summarize, extract | **Tool or function calling**, so agents and agent frameworks that rely on it |
| Chat front-ends and assistants that send plain messages | **Embeddings** (Claude has no embedding model) |
| Screenshots and images: "read this table", "what does this error say" | Apps running in **Docker, WSL or on another machine**: the bridge only answers on this computer's loopback |
| Scripts using the OpenAI or Ollama client libraries | Web pages calling it from a browser (refused on purpose) |
| JSON output, including a JSON schema | Heavy automation on a subscription plan: [see the terms](#use-it-within-your-claude-plans-terms) |

Each request starts one `claude -p` process, so expect about **1.5–3 seconds** before the first
word with Haiku. Options such as `temperature`, `top_p`, `max_tokens` and `num_ctx` are ignored.

## Requirements

- **[Python 3.10 or newer](https://www.python.org/downloads/)**.
- **[Claude Code](https://code.claude.com/docs/en/setup)**, installed and logged in. Running
  `claude -p "say hi"` in a terminal should print a reply.
- Windows 10/11, macOS or Linux. The startup installer is Windows-only; elsewhere, run it under
  your usual service manager.

## Quick start

**Windows:**

```powershell
git clone https://github.com/jcmd13/cli-model-bridge.git
cd cli-model-bridge
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
```

This starts the bridge on `http://localhost:11435/` and adds it to your Startup folder so it runs
at every login, with no window. You can also download the ZIP from GitHub instead of using `git`.

**macOS / Linux, or just to try it:**

```bash
python3 cli_model_bridge.py
```

Then check it:

```powershell
Invoke-RestMethod http://localhost:11435/api/chat -Method Post -ContentType application/json -Body '{"model":"haiku","stream":false,"messages":[{"role":"user","content":"Say hi"}]}'
```

```bash
curl -s http://localhost:11435/v1/chat/completions -H 'Content-Type: application/json' \
  -d '{"model":"haiku","messages":[{"role":"user","content":"Say hi"}]}'
```

## Connect an app

**Apps with an Ollama setting:** set the Ollama URL (host) to `http://localhost:11435` and choose
`haiku`, `sonnet`, `opus` or `fable` from the model list. The bridge uses port **11435** so it
doesn't clash with a real Ollama on 11434.

**Apps with an OpenAI-compatible setting:** set the base URL to `http://localhost:11435/v1`, the
API key to anything (it isn't checked), and the model to `haiku`, `sonnet`, `opus` or `fable`.
Apps that insist on an OpenAI model name such as `gpt-4o` get the bridge's default model.

**Python, with the official `openai` package:**

```python
from openai import OpenAI

client = OpenAI(base_url="http://localhost:11435/v1", api_key="unused")
stream = client.chat.completions.create(
    model="sonnet",
    messages=[{"role": "user", "content": "Write a limerick about clipboards."}],
    stream=True,
)
for chunk in stream:
    if chunk.choices and chunk.choices[0].delta.content:
        print(chunk.choices[0].delta.content, end="", flush=True)
```

**Python, with the `ollama` package:**

```python
from ollama import Client

reply = Client(host="http://localhost:11435").chat(
    model="haiku", messages=[{"role": "user", "content": "Translate to French: good morning"}])
print(reply.message.content)
```

**PowerToys Advanced Paste:** see the [step-by-step guide](docs/powertoys-advanced-paste.md).

## Choosing a model

| Model name | Good for | Typical time |
| --- | --- | --- |
| `haiku` | Grammar, translation, reformatting, quick answers | ~1.5–3 s |
| `sonnet` | Rewrites, summaries, code, most chat | a few seconds |
| `opus` / `fable` | The hardest tasks | slower |

A full model ID (`claude-…`) also works. Ollama-style tags are dropped
(`sonnet:latest` is `sonnet`). Any other name falls back to the default model, `haiku`, which you
can change with `--default-model sonnet` (or `-DefaultModel sonnet` in the installer).

## API reference

| Endpoint | What it does |
| --- | --- |
| `POST /api/chat`, `POST /api/generate` | Ollama chat and completion. Streams by default, like Ollama; send `"stream": false` for one response. |
| `POST /v1/chat/completions` | OpenAI chat completions, streaming (SSE) or not. `stream_options.include_usage` is supported. |
| `GET /api/tags`, `/api/ps`, `/api/version`, `/`, `POST /api/show` | Ollama model list and health checks |
| `GET /v1/models` | OpenAI model list |
| `/api/embed`, `/api/embeddings`, `/v1/embeddings` | Answer with a clear "not supported" error |

- **Streaming:** text arrives as Claude writes it (`claude -p --include-partial-messages`).
- **JSON:** Ollama `"format": "json"` or a JSON-schema object, and OpenAI
  `response_format` `json_object` or `json_schema`, are passed to `claude -p --json-schema`. The
  reply is the JSON text (streamed in one piece).
- **Images:** Ollama `images` (base64) and OpenAI `image_url` parts with `data:` URLs.
- **System prompts:** `system` and `developer` messages become Claude's system prompt. With none,
  a short "reply with only the requested output" prompt is used.
- **Chat history:** `claude -p` takes one turn, so earlier messages are sent as a labelled
  transcript. Long chats get slower and cost more with every turn.
- **Tools:** a `tools` list is ignored (logged), and Claude answers in plain text.
- **Errors:** Ollama routes return HTTP 400 `{"error": "..."}` (the only error text some Ollama
  clients show); OpenAI routes return the usual `{"error": {"message", "type"}}` with 400, 413,
  502 or 504. Timeouts stop the `claude` process, and so does a client hanging up.

## Start at login, stop, uninstall (Windows)

```powershell
# Install or restart (re-run after updating the files)
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1

# Use a different default model or port
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -DefaultModel sonnet -Port 11436

# Stop the bridge and remove it from startup
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -Remove
```

The installer puts a **CLI Model Bridge** shortcut in your Startup folder (`shell:startup`) that
runs `pythonw` with no window. Run it from a normal PowerShell window rather than from inside
another app, because some packaged apps get a private copy of `%APPDATA%` that Windows ignores at
login. `start-bridge.cmd` starts the bridge once without installing anything.

**Log:** `%TEMP%\cli-model-bridge\bridge.log` (on macOS/Linux, `$TMPDIR/cli-model-bridge/bridge.log`)
records the model, token counts and time of each request, never your text.

**Options:** `--port` (default 11435), `--default-model` (default haiku),
`--effort low|medium|high|xhigh|max`, `--timeout` seconds (default 180), `--max-concurrent`
(default 4) and `--claude <path>`. `CLI_BRIDGE_PORT` and `CLI_BRIDGE_MODEL` also work as
environment variables.

## Use it within your Claude plan's terms

CLI Model Bridge doesn't log in to anything itself. It runs the unmodified Claude Code CLI, which
uses whatever account you signed it in with, so the requests are yours and count toward your plan.
That makes it a **personal tool**:

- **For you, on your own computer.** Don't share it or run it as a service for other people.
  Anthropic doesn't allow routing other people's requests through Free, Pro, Max or Ultra plan
  credentials, which is also why the bridge only answers on localhost.
- **Subscriptions are for ordinary use.** Anthropic says plan limits "assume ordinary, individual
  usage of Claude Code and the Agent SDK". Clipboard fixes, a chat window or a script you run now
  and then fit that. For heavy automation, batch jobs or anything you build for others, sign
  Claude Code in with an Anthropic API key from the Claude Console instead
  ([how](https://code.claude.com/docs/en/authentication)), which is billed per token.

Read Anthropic's [Claude Code legal and compliance page](https://code.claude.com/docs/en/legal-and-compliance)
for the current rules. They're Anthropic's to set and can change.

## Troubleshooting

| Problem | Fix |
| --- | --- |
| Connection refused on port 11435 | The bridge isn't running. Run `install-startup.ps1` (Windows) or `python cli_model_bridge.py`, and check the log. |
| Connection refused on port **11434** | The app points at the real Ollama's port. Change it to `11435`. |
| `There's an issue with the selected model` | Use `haiku`, `sonnet`, `opus`, `fable` or a valid `claude-…` model ID. |
| `... log in` / `Invalid API key` | Run `claude` in a terminal and log in to Claude Code. |
| `claude -p timed out` | Very long input or a slow model. Try `haiku`, or start the bridge with `--timeout 300`. |
| `Port 11435 is busy` in the log | Another copy is already running (that's fine), or another program uses the port: pick another with `--port`. |
| `Requests from web pages are not allowed` | The app calls the API from a browser page. That's blocked so websites can't use your Claude login. |
| An app in Docker or WSL can't connect | Expected: the bridge only listens on this computer's loopback address. |

PowerToys-specific errors are covered in the [PowerToys guide](docs/powertoys-advanced-paste.md#troubleshooting).

## FAQ

**Do I need an API key?**
No. The bridge uses whatever Claude Code is logged in with: a Claude subscription or an Anthropic
API key. Apps that ask for an OpenAI key can be given any text.

**Is it a real Ollama replacement?**
For chat and completion, most apps work unchanged. It can't pull or run local models, and it
doesn't do embeddings or tool calling.

**Can I use it with coding agents?**
Mostly no. Agents rely on tool calling, which the bridge can't provide, and Claude Code itself is
already the better way to give Claude your code.

**Can Claude run commands or read my files through this?**
No. Every run uses `--tools ""` (no tools) and `--safe-mode` (no CLAUDE.md, plugins, hooks or MCP
servers), from an empty temp folder.

**Does it work on macOS and Linux?**
Yes. The bridge is plain Python. Only the startup installer and `start-bridge.cmd` are Windows-only.

**How fast is it?**
Each request starts one `claude -p` process: about 1.5–3 seconds to the first word with Haiku,
then the text streams.

## How it works

1. An app sends an Ollama or OpenAI request to `localhost:11435`.
2. The bridge turns the messages into one Claude turn. The system prompt goes into a temporary
   file passed with `--system-prompt-file`; text and images go in as stream-json content.
3. It runs `claude -p --safe-mode --tools "" --no-session-persistence --model <model>
   --input-format stream-json --output-format stream-json` from an empty temp folder, adding
   `--include-partial-messages` to stream or `--json-schema` for JSON output.
4. It turns Claude's output back into the app's format (Ollama NDJSON or OpenAI server-sent events).

On startup it checks which flags your Claude Code version supports and falls back gracefully on
older versions.

## Security and privacy

- Listens on **loopback only** (`127.0.0.1` and `::1`), with no option to change that, because it
  would share your Claude login with anyone who could reach it. (It listens on both so that
  `localhost` connects instantly; on Windows a refused IPv6 attempt adds about 2 seconds.)
- Rejects requests with a non-localhost `Host` header (DNS rebinding) or any browser `Origin`
  header, so websites you visit can't use it.
- Limits request size (64 MB) and concurrent `claude` runs (4 by default).
- Model names are checked against a strict pattern before they reach the command line.
- Keeps nothing: sessions aren't saved (`--no-session-persistence`), the temporary system-prompt
  file is deleted after each request, and the log has no prompt or reply text.

## Development

```bash
python -m unittest discover -s tests -v
```

The tests use a fake `claude` (`tests/fake_claude.py`), so they need no login. GitHub Actions runs
them on Windows, macOS and Linux with Python 3.10 and the latest 3.x. Issues and pull requests are
welcome.

## Upgrading from v1.1

This project was called *powertoys-advanced-paste-claude* until v1.2.0. Old links redirect here.

- The script is now `cli_model_bridge.py`. `claude_paste_bridge.py` still works and just starts
  the new one, so an existing startup shortcut keeps working.
- Re-run `install-startup.ps1` once: it replaces the old **Claude Paste Bridge** shortcut with
  **CLI Model Bridge** and restarts the bridge. Nothing changes in PowerToys.
- The log moved to `%TEMP%\cli-model-bridge\bridge.log`. The `CLAUDE_BRIDGE_*` environment
  variables still work; the new names are `CLI_BRIDGE_*`.

## Disclaimer

This is an independent community project. It isn't affiliated with, endorsed by or sponsored by
Anthropic, Microsoft or Ollama. Claude and Claude Code are products of Anthropic, PowerToys is a
Microsoft project, and Ollama is a trademark of its owners. The names are used only to describe
compatibility.

## License

[MIT](LICENSE)
