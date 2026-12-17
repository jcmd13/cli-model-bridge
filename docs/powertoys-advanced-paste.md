# Use Claude in PowerToys Advanced Paste (Paste with AI)

Microsoft PowerToys **Advanced Paste** can fix, translate, summarize or reformat whatever is on
your clipboard with AI, but its model providers are OpenAI, Azure OpenAI, Mistral, Google, Azure
AI Inference, Foundry Local, Ollama and Phi Silica. There's no Claude option.
[CLI Model Bridge](../README.md) adds one through the **Ollama** provider: PowerToys talks to the
bridge as if it were Ollama, and the bridge runs Claude Code (`claude -p`) with your own login.
No Anthropic API key in PowerToys, no OpenAI key, no local model.

![Demo: a rough note is copied, Win+Shift+V opens PowerToys Advanced Paste, "Rewrite as a friendly, professional email" is typed, and Claude Haiku's rewrite is previewed and pasted back](images/advanced-paste-demo.gif)

<sub>Recorded on Windows 11 with PowerToys 0.102 and Claude Haiku, pasting into a sample compose window. Typing is sped up; the wait for Claude is real time.</sub>

```mermaid
flowchart LR
    A["Advanced Paste<br/>(Ollama provider)"] -- "localhost:11435" --> B["CLI Model Bridge"] -- "claude -p" --> C["Claude"]
```

## Requirements

- **Windows 10 or 11** with [Microsoft PowerToys](https://learn.microsoft.com/windows/powertoys/advanced-paste),
  in a version whose Advanced Paste offers the **Ollama** model provider. Tested with PowerToys 0.102.
- **[Python 3.10 or newer](https://www.python.org/downloads/)**.
- **[Claude Code](https://code.claude.com/docs/en/setup)**, installed and logged in. Running
  `claude -p "say hi"` in a terminal should print a reply.

## 1. Install the bridge

```powershell
git clone https://github.com/jcmd13/cli-model-bridge.git
cd cli-model-bridge
powershell -ExecutionPolicy Bypass -File .\install-startup.ps1
```

The bridge now runs on `http://localhost:11435/` with no window, and starts at every login. (Or
download the ZIP from GitHub instead of using `git`.)

## 2. Add Claude in PowerToys

1. Open **PowerToys Settings → Advanced Paste** and turn on **Paste with AI**.
2. Under **Model providers**, select **Add model** and choose **Ollama**.
3. Fill in:

   | Field         | Value                                                                      |
   | ------------- | -------------------------------------------------------------------------- |
   | Model name    | `haiku` (fastest), `sonnet`, `opus`, `fable`, or a full `claude-…` model ID |
   | Endpoint URL  | `http://localhost:11435/` (**not** 11434, which is the real Ollama's port)  |
   | System prompt | Leave the default                                                          |

4. **Save**, then set it as the **Default** provider (or choose it for specific actions such as
   **Fix spelling and grammar** or your own custom actions).

## 3. Use it

Copy some text, press **Win+Shift+V**, and type an instruction such as *"fix the grammar"*,
*"translate to Spanish"* or *"turn this into a bulleted list"*.

- Add the provider more than once, for example `haiku` for quick fixes and `sonnet` for rewrites,
  and pick one per action.
- Copied **images** (PNG, JPEG, GIF, WebP) are sent to Claude too, so *"extract this table as
  CSV"* works on a screenshot.
- `haiku` usually answers in about 1.5–3 seconds.

## Troubleshooting

**"An error occurred during the paste operation"**: the paste window shows only this, so check
the Advanced Paste log at `%LOCALAPPDATA%\Microsoft\PowerToys\AdvancedPaste\Logs\` for the real
error:

| Error in the log | Fix |
| --- | --- |
| `No connection could be made because the target machine actively refused it. (localhost:11434)` | The provider's **Endpoint URL** points to port **11434**. Edit it to `http://localhost:11435/`. |
| `... actively refused it. (localhost:11435)` | The bridge isn't running. Run `install-startup.ps1`, or check `%TEMP%\cli-model-bridge\bridge.log`. |
| `There's an issue with the selected model` | Use `haiku`, `sonnet`, `opus`, `fable` or a valid `claude-…` model ID. |
| `... log in` / `Invalid API key` | Run `claude` in a terminal and log in to Claude Code. |
| `claude -p timed out` | Very long input or a slow model. Try `haiku`, or reinstall with a longer `--timeout`. |

**The preview shows Claude's answer, but nothing is pasted into Windows 11 Notepad or Word** (letters
appear over the menus instead): the result is already on your clipboard, so press **Esc**, then
**Ctrl+V**. This is a PowerToys issue, not a bridge one: Advanced Paste sends an Alt key release
before its Ctrl+V, which those apps take as "show access keys". See
[microsoft/PowerToys#44933](https://github.com/microsoft/PowerToys/issues/44933).

**Test the bridge directly:** open `http://localhost:11435/` in a browser (it shows "Ollama is
running").

**Test it through PowerToys without the paste window:** PowerToys includes a command-line tool:

```powershell
"their going too the store" | PowerToys.AdvancedPaste.CLI.exe transform --action paste-with-ai --prompt "fix the grammar" --stdin --stdout
```

## FAQ

**Why the Ollama provider and not OpenAI?**
In PowerToys the OpenAI provider always calls OpenAI. Only a few providers let you set the
endpoint, and of those, Ollama is the only one that doesn't need an API key.

**Does the advanced "Semantic Kernel" mode work?**
No. Multi-step chains and file outputs in Advanced Paste only work with the OpenAI provider. Plain
Paste with AI, Fix spelling and grammar, and custom actions all work.

**Where does my clipboard text go?**
From PowerToys to the bridge on your own computer, then through Claude Code to Anthropic, the same
as any Claude Code request. The bridge doesn't keep it: sessions aren't saved, the temporary
system-prompt file is deleted after each request, and the log has no clipboard text.

**Does this count toward my Claude plan?**
Yes, each paste is one Claude Code request on your account. Occasional clipboard fixes are
ordinary personal use; see [Use it within your Claude plan's terms](../README.md#use-it-within-your-claude-plans-terms).

More options, the full API and other apps are in the [main README](../README.md).
