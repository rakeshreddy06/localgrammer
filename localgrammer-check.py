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
import time
import urllib.error
import urllib.request
from pathlib import Path

DEFAULT_API_URL = os.environ.get(
    "LOCALGRAMMER_API_URL", "http://127.0.0.1:8089/v1/chat/completions"
)
DEFAULT_MODEL = os.environ.get("LOCALGRAMMER_MODEL", "localgrammer")
MODEL_VERSION = os.environ.get("LOCALGRAMMER_MODEL_VERSION", "v2-gemma-3-1b-q4_k_m")
MAX_INPUT_CHARS = 4000
MAX_RESPONSE_BYTES = 128 * 1024
TIMEOUT_SECONDS = 25
SCRIPT_DIR = Path(__file__).resolve().parent
SERVER_MANAGER = SCRIPT_DIR / "localgrammer-server.py"
STATE_DIR = Path.home() / ".local" / "state" / "localgrammer"
FEEDBACK_FILE = STATE_DIR / "feedback.jsonl"

# Protected spans preserved verbatim across LLM edits (order matters: longest/most-specific first)
PROTECTED_SPAN_RE = re.compile(
    r"```[\s\S]*?```|`[^`\n]+`|https?://[^\s<>)\]]+|\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
)

SYSTEM_PROMPT = (
    "You are a concise, precise writing editor. Follow the editing instruction "
    "with minimal necessary changes to preserve the author's voice. "
    "Return ONLY the edited text with no preamble, quotes, or explanation."
)

MODES = {
    "fix": "Fix grammar, spelling, capitalization, and punctuation errors in this text",
    "concise": "Make this text more concise",
    "polish": "Make this text clearer and smoother while preserving meaning",
    "professional": "Make this text sound more professional",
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


def mask_protected_spans(text: str) -> tuple[str, list[tuple[str, str]]]:
    """Replace code blocks, inline code, URLs, and emails with stable placeholders."""
    mapping: list[tuple[str, str]] = []

    def _repl(match: re.Match[str]) -> str:
        placeholder = f"__LG{len(mapping)}__"
        mapping.append((placeholder, match.group(0)))
        return placeholder

    return PROTECTED_SPAN_RE.sub(_repl, text), mapping


def restore_protected_spans(text: str, mapping: list[tuple[str, str]]) -> str:
    """Restore masked placeholders verbatim."""
    out = text
    for placeholder, original in mapping:
        out = out.replace(placeholder, original)
    return out


def call_local_llm_paragraphs(text: str, mode: str, api_url: str, model: str) -> tuple[bool, str, str]:
    """Process text paragraph-by-paragraph preserving exact newlines and protected spans."""
    # Split keeping blank-line/newline separators intact
    parts = re.split(r"(\n+)", text)
    out_parts: list[str] = []

    for part in parts:
        if not part or part.isspace() or "\n" in part:
            out_parts.append(part)
            continue

        lead_ws = part[: len(part) - len(part.lstrip(" \t"))]
        trail_ws = part[len(part.rstrip(" \t")) :]
        core = part.strip(" \t")
        if not core:
            out_parts.append(part)
            continue

        masked, mapping = mask_protected_spans(core)
        # If the whole paragraph is just code/URL/email placeholders, skip LLM call
        stripped_placeholders = masked
        for ph, _ in mapping:
            stripped_placeholders = stripped_placeholders.replace(ph, "")
        if not stripped_placeholders.strip():
            out_parts.append(part)
            continue

        ok, edited, err = call_local_llm(masked, mode, api_url, model)
        if not ok:
            return False, "", err

        # Safety check: if the model dropped any protected placeholder, keep original paragraph
        if any(ph not in edited for ph, _ in mapping):
            out_parts.append(part)
            continue

        restored = restore_protected_spans(edited, mapping)
        out_parts.append(f"{lead_ws}{restored}{trail_ws}")

    return True, "".join(out_parts), ""


def compute_word_diff(orig: str, fixed: str) -> tuple[list[dict[str, str]], list[dict], int]:
    """Compute word & punctuation-level diff tokens plus selectable edit hunks."""
    orig_s = orig.strip()
    fixed_s = fixed.strip()
    token_re = re.compile(r"\w+(?:'\w+)*|[^\w\s]")

    orig_matches = list(token_re.finditer(orig_s))
    fixed_matches = list(token_re.finditer(fixed_s))
    orig_toks = [m.group(0) for m in orig_matches]
    fixed_toks = [m.group(0) for m in fixed_matches]

    matcher = difflib.SequenceMatcher(a=orig_toks, b=fixed_toks, autojunk=False)
    tokens: list[dict[str, str]] = []
    hunks: list[dict] = []
    changes_count = 0

    def slice_orig(i1: int, i2: int) -> str:
        if i1 >= i2:
            return ""
        return orig_s[orig_matches[i1].start():orig_matches[i2 - 1].end()]

    def slice_fixed(j1: int, j2: int) -> str:
        if j1 >= j2:
            return ""
        return fixed_s[fixed_matches[j1].start():fixed_matches[j2 - 1].end()]

    def gap_before_orig(idx: int) -> str:
        if idx <= 0 or idx >= len(orig_matches):
            return ""
        return orig_s[orig_matches[idx - 1].end():orig_matches[idx].start()]

    def gap_before_fixed(idx: int) -> str:
        if idx <= 0 or idx >= len(fixed_matches):
            return ""
        return fixed_s[fixed_matches[idx - 1].end():fixed_matches[idx].start()]

    for tag, i1, i2, j1, j2 in matcher.get_opcodes():
        # Preserve original inter-token whitespace before every opcode segment
        if hunks:
            if tag == "insert":
                ws = gap_before_fixed(j1)
            else:
                ws = gap_before_orig(i1)
            if ws:
                hunks.append({"kind": "space", "text": ws})

        if tag == "equal":
            for w in orig_toks[i1:i2]:
                tokens.append({"op": "equal", "text": w})
            hunks.append({"kind": "equal", "text": slice_orig(i1, i2)})
        elif tag == "delete":
            d_toks = orig_toks[i1:i2]
            for w in d_toks:
                tokens.append({"op": "del", "text": w})
            hunks.append({
                "kind": "change",
                "id": changes_count,
                "orig": slice_orig(i1, i2),
                "new": "",
                "delToks": d_toks,
                "insToks": [],
                "accepted": True,
            })
            changes_count += 1
        elif tag == "insert":
            i_toks = fixed_toks[j1:j2]
            for w in i_toks:
                tokens.append({"op": "ins", "text": w})
            hunks.append({
                "kind": "change",
                "id": changes_count,
                "orig": "",
                "new": slice_fixed(j1, j2),
                "delToks": [],
                "insToks": i_toks,
                "accepted": True,
            })
            changes_count += 1
        elif tag == "replace":
            d_toks = orig_toks[i1:i2]
            i_toks = fixed_toks[j1:j2]
            for w in d_toks:
                tokens.append({"op": "del", "text": w})
            for w in i_toks:
                tokens.append({"op": "ins", "text": w})
            hunks.append({
                "kind": "change",
                "id": changes_count,
                "orig": slice_orig(i1, i2),
                "new": slice_fixed(j1, j2),
                "delToks": d_toks,
                "insToks": i_toks,
                "accepted": True,
            })
            changes_count += 1

    return tokens, hunks, changes_count


def emit(payload: dict) -> None:
    print(json.dumps(payload, ensure_ascii=False))


def ensure_server_running(api_url: str) -> tuple[bool, str]:
    """Auto-start managed local llama-server if pointing to localhost:8089 and offline."""
    if check_health(api_url):
        if SERVER_MANAGER.exists() and "127.0.0.1:8089" in api_url:
            try:
                subprocess.run(
                    [sys.executable, str(SERVER_MANAGER), "--touch"],
                    capture_output=True,
                    timeout=2,
                    check=False,
                )
            except Exception:
                pass
        return True, ""

    if not SERVER_MANAGER.exists() or "127.0.0.1:8089" not in api_url:
        return False, "Local model server offline"

    try:
        proc = subprocess.run(
            [sys.executable, str(SERVER_MANAGER), "--ensure"],
            capture_output=True,
            text=True,
            timeout=25,
            check=False,
        )
        if proc.returncode == 0:
            return True, ""
        info = json.loads(proc.stdout) if proc.stdout.strip() else {}
        return False, str(info.get("message") or "Could not start local model server")
    except Exception as exc:
        return False, f"Could not start local model server: {exc}"


def append_feedback(raw_json: str) -> None:
    """Append an Accept/Reject/No-op review event locally for future v3 personalization."""
    record = json.loads(raw_json)
    mode = str(record.get("mode") or "fix")
    record.setdefault("prompt", MODES.get(mode, MODES["fix"]))
    record.setdefault("model_version", MODEL_VERSION)
    record["ts"] = round(time.time(), 3)
    STATE_DIR.mkdir(parents=True, exist_ok=True)
    with open(FEEDBACK_FILE, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def main() -> int:
    parser = argparse.ArgumentParser(description="localgrammer helper")
    parser.add_argument("--mode", choices=sorted(MODES.keys()), default="fix")
    parser.add_argument("--source", choices=["selection", "clipboard", "stdin"], default="clipboard")
    parser.add_argument("--health", action="store_true", help="Only check if local server is online")
    parser.add_argument("--copy-output", action="store_true", help="Copy corrected text to clipboard")
    parser.add_argument("--no-autostart", action="store_true", help="Do not auto-start llama-server if offline")
    parser.add_argument("--log-feedback", action="store_true", help="Append feedback JSON from stdin to local JSONL")
    parser.add_argument("--api-url", default=DEFAULT_API_URL)
    parser.add_argument("--model", default=DEFAULT_MODEL)
    args = parser.parse_args()

    if args.log_feedback:
        raw = sys.stdin.read(64 * 1024).strip()
        if raw:
            append_feedback(raw)
        emit({"ok": True})
        return 0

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

    if not args.no_autostart:
        srv_ok, srv_err = ensure_server_running(args.api_url)
        if not srv_ok:
            emit({
                "ok": False,
                "online": False,
                "mode": args.mode,
                "input": text,
                "output": "",
                "diff": [],
                "hunks": [],
                "changesCount": 0,
                "copied": False,
                "error": srv_err,
            })
            return 0

    ok, output, err = call_local_llm_paragraphs(text, args.mode, args.api_url, args.model)
    copied = False
    diff_tokens: list[dict[str, str]] = []
    hunks: list[dict] = []
    changes_count = 0
    if ok:
        diff_tokens, hunks, changes_count = compute_word_diff(text, output)
        if args.copy_output:
            copied = copy_to_clipboard(output)

    emit({
        "ok": ok,
        "online": ok or check_health(args.api_url),
        "mode": args.mode,
        "prompt": MODES.get(args.mode, MODES["fix"]),
        "modelVersion": MODEL_VERSION,
        "input": text,
        "output": output,
        "diff": diff_tokens,
        "hunks": hunks,
        "changesCount": changes_count,
        "copied": copied,
        "error": err,
    })
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
