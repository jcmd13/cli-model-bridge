# Claude for PowerToys Advanced Paste

**Use Anthropic's Claude as the AI model in Microsoft PowerToys Advanced Paste ("Paste with AI") on
Windows.** It goes through the Claude Code CLI (`claude -p`), so it needs no Anthropic API key,
no OpenAI key and no local LLM.

[![tests](https://github.com/jcmd13/powertoys-advanced-paste-claude/actions/workflows/tests.yml/badge.svg)](https://github.com/jcmd13/powertoys-advanced-paste-claude/actions/workflows/tests.yml)
![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue)
![Windows](https://img.shields.io/badge/platform-Windows%2010%20%7C%2011-0078D6)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)

PowerToys Advanced Paste can rewrite, translate, summarize or reformat whatever is on your
clipboard, but its AI providers are OpenAI, Azure, Mistral, Google, Foundry Local, Ollama and Phi
Silica. There's no Claude option. This project adds one. `claude_paste_bridge.py` is a small
**Ollama-compatible (and OpenAI-compatible) local server** that answers each request by running
`claude -p`, using the account your Claude Code CLI is already logged in with: a Claude
subscription (such as Pro or Max) or an API key.

It's a single Python file with no dependencies. It runs windowless, starts at login, and also
works as a **general Ollama-to-Claude bridge** for other local apps.

```mermaid
flowchart LR
    A["PowerToys Advanced Paste<br/>(Ollama provider)"] -- "Ollama API<br/>localhost:11435" --> B["claude_paste_bridge.py"]
    C["Other apps<br/>(Ollama or OpenAI API)"] -.-> B
    B -- "claude -p" --> D["Claude Code CLI"] --> E["Claude<br/>(Haiku, Sonnet, Opus)"]
```

## Contents

- [Requirements](#requirements)
- [Quick start](#quick-start)
- [Set up PowerToys Advanced Paste](#set-up-powertoys-advanced-paste)
- [Choosing a model](#choosing-a-model)
- [Start at login, stop, uninstall](#start-at-login-stop-uninstall)
- [Use it with other apps (Ollama or OpenAI API)](#use-it-with-other-apps-ollama-or-openai-api)
- [Troubleshooting](#troubleshooting)
- [FAQ](#faq)
- [How it works](#how-it-works)
- [Security and privacy](#security-and-privacy)
- [Development](#development)

## Requirements

- **Windows 10 or 11** with [Microsoft PowerToys](https://learn.microsoft.com/windows/powertoys/advanced-paste),
  in a version whose Advanced Paste offers the **Ollama** model provider. Tested with PowerToys 0.102.
- **[Python 3.10 or newer](https://www.python.org/downloads/)** (standard library only; nothing to `pip install`).
- **[Claude Code](https://code.claude.com/docs/en/setup)**, installed and logged in. Running
  `claude -p "say hi"` in a terminal should print a reply.

## Quick start

```powershell
git clone https://github.com/jcmd13/powertoys-advanced-paste-claude.git
cd powertoys-advanced-paste-claude
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
```

This starts the bridge on `http://localhost:11435/` and adds it to your Startup folder so it runs
at every login. You can also download the ZIP from GitHub instead of using `git`. Then
[add it in PowerToys](#set-up-powertoys-advanced-paste).

To try it without installing anything, run `python claude_paste_bridge.py` and leave that window
open.

## Set up PowerToys Advanced Paste

1. Open **PowerToys Settings → Advanced Paste** and turn on **Paste with AI**.
2. Under **Model providers**, select **Add model** and choose **Ollama**.
3. Fill in:

   | Field        | Value                                                               |
   | ------------ | ------------------------------------------------------------------- |
   | Model name   | `haiku` (fastest), `sonnet`, `opus`, `fable`, or a full `claude-…` model ID |
   | Endpoint URL | `http://localhost:11435/` (**not** 11434, which is the real Ollama's port) |
   | System prompt | Leave the default                                                  |

4. **Save**, then set it as the **Default** provider (or choose it for specific actions such as
   **Fix spelling and grammar** or your own custom actions).
5. Copy some text, press **Win+Shift+V**, and type an instruction such as *"fix the grammar"*,
   *"translate to Spanish"* or *"turn this into a bulleted list"*.

You can add the provider more than once, for example `haiku` for quick fixes and `sonnet` for
rewrites, and pick one per action. Copied **images** (PNG, JPEG, GIF, WebP) are sent to Claude
too, so *"extract this table as CSV"* works on a screenshot.

## Choosing a model

| Model name | Good for | Typical time |
| --- | --- | --- |
| `haiku` | Grammar, spelling, translation, quick reformatting | ~1.5–3 s |
| `sonnet` | Rewrites, tone changes, summaries, code | a few seconds |
| `opus` / `fable` | The hardest transformations | slower |

Any other name (such as PowerToys' `llama3` placeholder) falls back to the bridge's default model,
`haiku`, which you can change with `-DefaultModel sonnet` (installer) or `--default-model sonnet`.

## Start at login, stop, uninstall

```powershell
# Install or restart (re-run after updating the files)
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1

# Use a different default model or port
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -DefaultModel sonnet -Port 11436

# Stop the bridge and remove it from startup
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1 -Remove
```

The installer puts a **Claude Paste Bridge** shortcut in your Startup folder (`shell:startup`).
The shortcut runs `pythonw` with no window. Run it from a normal PowerShell window rather than
from inside another app, because some packaged apps get a private copy of `%APPDATA%` that Windows
ignores at login. `start-claude-paste-bridge.cmd` starts the bridge once without installing
anything.

**Log:** `%TEMP%\claude-paste-bridge\bridge.log` records the model, token counts and time for each
request, never your clipboard text.

**Options:** `--port` (default 11435), `--default-model` (default haiku), `--effort low|medium|high|xhigh|max`,
`--timeout` seconds (default 180), `--max-concurrent` (default 4) and `--claude <path>`.
`CLAUDE_BRIDGE_PORT` and `CLAUDE_BRIDGE_MODEL` also work as environment variables.

## Use it with other apps (Ollama or OpenAI API)

The bridge isn't tied to PowerToys. Any local app that can talk to **Ollama** can use Claude
through it: set the Ollama URL to `http://localhost:11435` and pick `haiku`, `sonnet`, `opus` or
`fable` from the model list. Apps that speak the **OpenAI API** can use `http://localhost:11435/v1`
as the base URL, with any API key.

| Endpoint | What it does |
| --- | --- |
| `POST /api/chat`, `POST /api/generate` | Ollama chat and completion, streaming or not, with images |
| `GET /api/tags`, `/api/ps`, `/api/version`, `POST /api/show` | Model list and health checks |
| `POST /v1/chat/completions`, `GET /v1/models` | OpenAI-compatible chat completions |

```powershell
Invoke-RestMethod http://localhost:11435/api/chat -Method Post -ContentType application/json -Body '{"model":"haiku","stream":false,"messages":[{"role":"user","content":"Say hi"}]}'
```

Limits to know about:

- **The whole reply arrives at once.** Streaming clients work, but text doesn't appear word by word.
- **No tool or function calling, JSON mode (`format`), or embeddings.** Options such as
  `temperature` and `num_ctx` are ignored.
- **Each request is a fresh `claude -p`.** Chat history the client sends is passed in as a
  transcript, so very long chats get slower and use more of your plan with every turn.
- **No browser-based apps.** Requests from web pages are refused on purpose. Desktop apps,
  scripts and server-side tools (such as Open WebUI's backend) are fine.

The bridge itself is plain Python and also runs on macOS and Linux, but PowerToys and the
installer are Windows-only.

## Troubleshooting

**"An error occurred during the paste operation"**: the paste window shows only this, so check
the Advanced Paste log at `%LOCALAPPDATA%\Microsoft\PowerToys\AdvancedPaste\Logs\` for the real
error:

| Error in the log | Fix |
| --- | --- |
| `No connection could be made because the target machine actively refused it. (localhost:11434)` | The provider's **Endpoint URL** points to port **11434**. Edit it to `http://localhost:11435/`. |
| `... actively refused it. (localhost:11435)` | The bridge isn't running. Run `install-startup.ps1`, or check `%TEMP%\claude-paste-bridge\bridge.log`. |
| `There's an issue with the selected model` | Use `haiku`, `sonnet`, `opus`, `fable` or a valid `claude-…` model ID. |
| `... log in` / `Invalid API key` | Run `claude` in a terminal and log in to Claude Code. |
| `claude -p timed out` | Very long input or a slow model. Try `haiku`, or start the bridge with `--timeout 300`. |

**Bridge log says "Port 11435 is busy"**: another copy is already running (that's fine), or
another program uses the port. Pick a different one with `-Port`, and use it in PowerToys too.

**Test the bridge directly:** open `http://localhost:11435/` in a browser (it shows
"Ollama is running"), or run the `Invoke-RestMethod` command above.

**Test it through PowerToys without the paste window:** PowerToys includes a command-line tool:

```powershell
"their going too the store" | PowerToys.AdvancedPaste.CLI.exe transform --action paste-with-ai --prompt "fix the grammar" --stdin --stdout
```

## FAQ

**Do I need an Anthropic API key or an OpenAI key?**
No. The bridge runs your installed Claude Code CLI, which uses whatever it's logged in with: a
Claude subscription (Pro or Max) or an Anthropic API key. Usage counts toward that plan's limits
or that key's billing.

**Why not use the OpenAI provider with a custom URL?**
In PowerToys the OpenAI provider always calls OpenAI. Only a few providers let you set the
endpoint, and of those, Ollama is the only one that doesn't require an API key, so the bridge
speaks Ollama's API.

**Where does my clipboard text go?**
From PowerToys to the bridge on your own machine, then through Claude Code to Anthropic, the same
as any Claude Code request. The bridge doesn't keep your text: sessions aren't saved
(`--no-session-persistence`), the temporary system-prompt file is deleted after each request,
and the log has no prompt or clipboard text.

**Can Claude run commands or read my files through this?**
No. The bridge runs `claude -p` with all tools disabled (`--tools ""`) and in `--safe-mode`, from
an empty temp folder, so no CLAUDE.md, plugins, hooks or MCP servers are loaded. It can only turn
text and images into text.

**Does PowerToys' advanced "Semantic Kernel" mode work?**
No. Multi-step chains and file outputs in Advanced Paste only work with the OpenAI provider. Plain
Paste with AI, Fix spelling and grammar, and custom actions all work.

**How fast is it?**
Each paste starts one `claude -p` process. Expect about 1.5–3 seconds with Haiku.

## How it works

1. PowerToys' Ollama provider (built on OllamaSharp) sends `POST /api/chat` to the endpoint you set.
2. The bridge turns the messages into one Claude turn: the system prompt goes to a temporary file
   passed with `--system-prompt-file`, and the clipboard text and any image go in as stream-json content.
3. It runs `claude -p --safe-mode --tools "" --no-session-persistence --model <model> --input-format stream-json --output-format stream-json`
   from an empty temp folder, and returns the result in Ollama's (or OpenAI's) response format.
4. Errors come back as HTTP 400 with a message, which is the only kind of error OllamaSharp shows.

On startup the bridge checks which flags your Claude Code version supports and falls back
gracefully on older versions.

## Security and privacy

- Listens on **loopback only** (`127.0.0.1` and `::1`). It isn't reachable from your network, and
  there's no option to change that, because it would share your Claude login with anyone who could
  reach it. (It listens on both so that `localhost` connects instantly; on Windows a refused IPv6
  attempt would otherwise add about 2 seconds to every request.)
- Rejects requests with a non-localhost `Host` header (DNS rebinding) or any browser `Origin`
  header (web pages), so websites you visit can't use it.
- Limits request size (64 MB) and concurrent `claude` runs (4 by default).
- Model names are checked against a strict pattern before they reach the command line.
- Use it within the terms of your Claude plan. It's meant for you, on your own computer.

## Development

```powershell
python -m unittest discover -s tests -v
```

The tests use a fake `claude` (`tests/fake_claude.py`), so they need no login. GitHub Actions runs
them on Windows, macOS and Linux. Issues and pull requests are welcome.

## Disclaimer

This is an independent community project. It isn't affiliated with, endorsed by or sponsored by
Microsoft or Anthropic. PowerToys is a Microsoft project; Claude and Claude Code are products of
Anthropic; Ollama is a trademark of its owners. The names are used only to describe compatibility.

## License

[MIT](LICENSE)
