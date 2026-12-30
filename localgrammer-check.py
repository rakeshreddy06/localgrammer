#!/usr/bin/env python3
"""localgrammer CLI bridge for Omarchy.

Reads text from --selection (Wayland primary), --clipboard, or stdin,
and sends it to a local llama.cpp / Ollama OpenAI-compatible endpoint.
"""

from __future__ import annotations

import argparse
import difflib
import json
import os
import re
import subprocess
import sys
import urllib.error
import urllib.request

DEFAULT_API_URL = os.environ.get(
    "LOCALGRAMMER_API_URL", "http://127.0.0.1:8089/v1/chat/completions"
)
DEFAULT_MODEL = os.environ.get("LOCALGRAMMER_MODEL", "localgrammer")
MAX_INPUT_CHARS = 4000
MAX_RESPONSE_BYTES = 128 * 1024
TIMEOUT_SECONDS = 25

SYSTEM_PROMPT = (
    "You are a concise, precise writing editor. Follow the editing instruction "
    "with minimal necessary changes to preserve the author's voice. "
    "Return ONLY the edited text with no preamble, quotes, or explanation."
)

MODES = {
    "fix": "Fix grammatical errors in this sentence",
    "concise": "Make this sentence more concise",
    "polish": "Make this text clearer and smoother while preserving meaning",
    "professional": "Make this sentence sound more professional",
}


def read_wayland_text(primary: bool) -> str:
    cmd = ["wl-paste", "--no-newline"]
    if primary:
        cmd.append("--primary")
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=2,
            check=False,
        )
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return ""
    if proc.returncode != 0:
        return ""
    return proc.stdout.strip()


def copy_to_clipboard(text: str) -> bool:
    try:
        proc = subprocess.run(
            ["wl-copy"],
            input=text,
            text=True,
            timeout=2,
            check=False,
        )
        return proc.returncode == 0
    except (FileNotFoundError, subprocess.TimeoutExpired):
        return False


def check_health(api_url: str) -> bool:
    base = api_url.split("/v1/")[0].rstrip("/")
    for path in ("/health", "/v1/models", "/api/tags"):
        try:
            req = urllib.request.Request(f"{base}{path}", method="GET")
            with urllib.request.urlopen(req, timeout=1.5) as resp:
                if 200 <= resp.status < 300:
                    return True
        except Exception:
            continue
    return False


def call_local_llm(text: str, mode: str, api_url: str, model: str) -> tuple[bool, str, str]:
    instruction = MODES.get(mode, MODES["fix"])
    payload = {
        "model": model,
        "temperature": 0.0,
        "max_tokens": 512,
        "messages": [
            {
                "role": "user",
                "content": f"{SYSTEM_PROMPT}\n\n{instruction}: {text}",
            }
        ],
    }
    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        api_url,
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=TIMEOUT_SECONDS) as resp:
            raw = resp.read(MAX_RESPONSE_BYTES).decode("utf-8", errors="replace")
    except urllib.error.URLError as exc:
        return False, "", f"Local model server offline ({exc.reason})"
    except Exception as exc:
        return False, "", f"Request failed: {exc}"

    try:
        parsed = json.loads(raw)
        choices = parsed.get("choices") or []
        content = (choices[0].get("message") or {}).get("content", "")
        content = str(content).strip()
        if not content:
            return False, "", "Model returned an empty response."
        return True, content, ""
    except Exception:
        return False, "", "Could not parse model response."


def compute_word_diff(orig: str, fixed: str) -> tuple[list[dict[str, str]], int]:
    """Compute crisp word & punctuation-level inline diff tokens."""
    # Separate words (including contractions like don't) from punctuation so
    # changes like "micer." -> "micer?" highlight only "." -> "?".
    token_re = re.compile(r"\w+(?:'\w+)*|[^\w\s]")
    orig_toks = token_re.findall(orig.strip())
    fixed_toks = token_re.findall(fixed.strip())
    matcher = difflib.SequenceMatcher(a=orig_toks, b=fixed_toks, autojunk=False)
    tokens: list[dict[str, str]] = []
    changes_count = 0

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        if tag == "equal":
            for w in orig_toks[i1:i2]:
                tokens.append({"op": "equal", "text": w})
        elif tag == "delete":
            changes_count += 1
            for w in orig_toks[i1:i2]:
                tokens.append({"op": "del", "text": w})
        elif tag == "insert":
            changes_count += 1
            for w in fixed_toks[j1:j2]:
                tokens.append({"op": "ins", "text": w})
        elif tag == "replace":
            changes_count += 1
            for w in orig_toks[i1:i2]:
                tokens.append({"op": "del", "text": w})
            for w in fixed_toks[j1:j2]:
                tokens.append({"op": "ins", "text": w})

    return tokens, changes_count


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def main() -> int:
    parser = argparse.ArgumentParser(description="localgrammer helper")
    parser.add_argument("--mode", choices=sorted(MODES.keys()), default="fix")
    parser.add_argument("--source", choices=["selection", "clipboard", "stdin"], default="clipboard")
    parser.add_argument("--health", action="store_true", help="Only check if local server is online")
    parser.add_argument("--copy-output", action="store_true", help="Copy corrected text to clipboard")
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    if args.health:
        online = check_health(args.api_url)
        emit({"ok": True, "online": online, "apiUrl": args.api_url})
        return 0

    if args.source == "selection":
        text = read_wayland_text(primary=True) or read_wayland_text(primary=False)
    elif args.source == "clipboard":
        text = read_wayland_text(primary=False)
    else:
        text = sys.stdin.read(MAX_INPUT_CHARS + 1).strip()

    if not text:
        emit({
            "ok": False,
            "online": check_health(args.api_url),
            "mode": args.mode,
            "input": "",
            "output": "",
            "error": "No text found in selection or clipboard.",
        })
        return 0

    if len(text) > MAX_INPUT_CHARS:
        text = text[:MAX_INPUT_CHARS]

    ok, output, err = call_local_llm(text, args.mode, args.api_url, args.model)
    copied = False
    diff_tokens: list[dict[str, str]] = []
    changes_count = 0
    if ok:
        diff_tokens, changes_count = compute_word_diff(text, output)
        if args.copy_output:
            copied = copy_to_clipboard(output)

    emit({
        "ok": ok,
        "online": ok or check_health(args.api_url),
        "mode": args.mode,
        "input": text,
        "output": output,
        "diff": diff_tokens,
        "changesCount": changes_count,
        "copied": copied,
        "error": err,
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
