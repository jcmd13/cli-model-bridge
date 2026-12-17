"""A stand-in for the Claude Code CLI, so the bridge can be tested without a Claude login.

It answers --help/--version, and for a `-p` run it reads the stream-json user turn from stdin and
replies with a JSON description of what it received (model, system prompt, text, images, flags).
With --include-partial-messages it streams that reply in two text deltas first, like the real CLI.
Special models: "claude-fail" returns an error result, "claude-slow" sleeps for 30 seconds.
"""
import json
import sys
import time

HELP = """Usage: claude [options]
  --safe-mode  --tools <tools...>  --no-session-persistence  --input-format <format>
  --output-format <format>  --effort <level>  --strict-mcp-config  --include-partial-messages
  --json-schema <schema>
  --disallowedTools, --disallowed-tools <tools...>  --model <model>  --system-prompt <prompt>
  Explicitly provide context via: --system-prompt[-file], --append-system-prompt[-file]
"""


def arg(name):
    a = sys.argv
    return a[a.index(name) + 1] if name in a else None


def emit(obj):
    print(json.dumps(obj), flush=True)


def main():
    if "--help" in sys.argv:
        print(HELP)
        return
    if "--version" in sys.argv:
        print("9.9.9 (Claude Code)")
        return
    turn = json.loads(sys.stdin.readline())
    content = turn["message"]["content"]
    system = arg("--system-prompt")
    if arg("--system-prompt-file"):
        with open(arg("--system-prompt-file"), encoding="utf-8") as f:
            system = f.read()
    model = arg("--model")
    emit({"type": "system", "subtype": "init"})
    if model == "claude-slow":
        time.sleep(30)
    if model == "claude-fail":
        emit({"type": "result", "subtype": "success", "is_error": True,
              "result": "There's an issue with the selected model (claude-fail)."})
        return
    schema = json.loads(arg("--json-schema")) if arg("--json-schema") else None
    report = json.dumps({
        "model": model,
        "system": system,
        "text": "\n".join(b["text"] for b in content if b["type"] == "text"),
        "images": [b["source"]["media_type"] for b in content if b["type"] == "image"],
        "tools_disabled": "--tools" in sys.argv and arg("--tools") == "",
        "safe_mode": "--safe-mode" in sys.argv,
        "system_prompt_file": "--system-prompt-file" in sys.argv,
        "schema": schema,
    })
    result = {"type": "result", "subtype": "success", "is_error": False, "result": report,
              "usage": {"input_tokens": 10, "output_tokens": 5}}
    if schema is not None:
        result["structured_output"] = {"answer": "structured", "schema_seen": schema}
    elif "--include-partial-messages" in sys.argv:
        half = len(report) // 2
        for piece in (report[:half], report[half:]):
            emit({"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                                     "delta": {"type": "text_delta", "text": piece}}})
    emit(result)


if __name__ == "__main__":
    main()
