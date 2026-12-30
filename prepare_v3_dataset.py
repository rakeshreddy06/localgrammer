#!/usr/bin/env python3
"""Clean, deduplicate, and export local feedback.jsonl into v3 training pairs.

Reads ~/.local/state/localgrammer/feedback.jsonl, collapses repeated checks
for the same (mode, input) keeping the latest explicit decision, converts
accepted & partial-hunk edits into training pairs, adds targeted lowercase /
multi-sentence / technical seed examples using the exact live prompts, and
writes v3_custom_pairs.jsonl ready for Colab QLoRA v3 training.
"""

from __future__ import annotations

import argparse
import json
import re
from collections import Counter
from pathlib import Path

FEEDBACK_FILE = Path.home() / ".local" / "state" / "localgrammer" / "feedback.jsonl"
DEFAULT_OUT = Path(__file__).resolve().parent / "v3_custom_pairs.jsonl"

MODE_PROMPTS = {
    "fix": "Fix grammar, spelling, capitalization, and punctuation errors in this text",
    "concise": "Make this text more concise",
    "polish": "Make this text clearer and smoother while preserving meaning",
    "professional": "Make this text sound more professional",
}

# Targeted v3 seed examples addressing real v2 edge cases:
# - multi-sentence all-lowercase paragraphs
# - terse tech/status lines (avoiding unnecessary "The" insertions)
# - casual chat shorthand & missing question marks
V3_SEED_PAIRS = [
    (
        MODE_PROMPTS["fix"],
        "i don't know how to write in english. i want to write in english without any mistakes. my local llm model is helping me to achieve my dreams of writing.",
        "I don't know how to write in English. I want to write in English without any mistakes. My local LLM model is helping me to achieve my dreams of writing.",
    ),
    (
        MODE_PROMPTS["fix"],
        "i am building a linux app today. it runs fully offline on my laptop. i want it to be fast and simple.",
        "I am building a Linux app today. It runs fully offline on my laptop. I want it to be fast and simple.",
    ),
    (
        MODE_PROMPTS["fix"],
        "why it is not working while iam typing",
        "Why is it not working while I am typing?",
    ),
    (
        MODE_PROMPTS["fix"],
        "what is bigger balls ?",
        "What are bigger balls?",
    ),
    (
        MODE_PROMPTS["fix"],
        "What is micer.",
        "What is micer?",
    ),
    (
        MODE_PROMPTS["fix"],
        "Cargo build succeeded with zero warnings on Rust 1.85.",
        "Cargo build succeeded with zero warnings on Rust 1.85.",
    ),
    (
        MODE_PROMPTS["fix"],
        "PR merged. Deploying to staging now.",
        "PR merged. Deploying to staging now.",
    ),
    (
        MODE_PROMPTS["fix"],
        "Running localgrammer on Omarchy with llama-server.",
        "Running localgrammer on Omarchy with llama-server.",
    ),
    (
        MODE_PROMPTS["fix"],
        "The p95 latency dropped from 420ms to 115ms after enabling KV cache.",
        "The p95 latency dropped from 420ms to 115ms after enabling KV cache.",
    ),
    (
        MODE_PROMPTS["fix"],
        "hey can u check this pr asap its kinda urgent thx",
        "Hey, can you check this PR ASAP? It's kind of urgent, thanks.",
    ),
    (
        MODE_PROMPTS["fix"],
        "i didnt got a chance to look into that bug yet sorry. ill check it tommorow morning.",
        "I didn't get a chance to look into that bug yet, sorry. I'll check it tomorrow morning.",
    ),
    (
        MODE_PROMPTS["fix"],
        "please update `config.toml` and check https://example.com/docs before restarting.",
        "Please update `config.toml` and check https://example.com/docs before restarting.",
    ),
]


def norm_key(instr: str, text: str) -> tuple[str, str]:
    return (instr.strip().lower(), re.sub(r"\s+", " ", text.strip().lower()))


def main() -> int:
    parser = argparse.ArgumentParser(description="Prepare deduplicated v3 training JSONL from local feedback")
    parser.add_argument("--input", type=Path, default=FEEDBACK_FILE)
    parser.add_argument("--output", type=Path, default=DEFAULT_OUT)
    parser.add_argument("--no-seed", action="store_true", help="Exclude built-in v3 edge-case seed pairs")
    args = parser.parse_args()

    stats = Counter()
    # Keep the latest decision for each (mode, input) to collapse repeated Esc/Alt+G retries
    latest_by_key: dict[tuple[str, str], dict] = {}

    if args.input.exists():
        for raw_line in args.input.read_text(encoding="utf-8").splitlines():
            line = raw_line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except json.JSONDecodeError:
                stats["invalid_json"] += 1
                continue
            stats["raw_events"] += 1
            mode = str(rec.get("mode") or "fix")
            inp = str(rec.get("input") or "").strip()
            if not inp:
                stats["empty_input"] += 1
                continue
            key = norm_key(mode, inp)
            prev = latest_by_key.get(key)
            if prev is None or float(rec.get("ts") or 0) >= float(prev.get("ts") or 0):
                latest_by_key[key] = rec
    else:
        print(f"Note: {args.input} not found yet; generating seed-only output.")

    exported: list[dict[str, str]] = []
    seen: set[tuple[str, str]] = set()

    for rec in latest_by_key.values():
        mode = str(rec.get("mode") or "fix")
        instr = MODE_PROMPTS.get(mode, MODE_PROMPTS["fix"])
        inp = str(rec.get("input") or "").strip()
        final = str(rec.get("final") or "").strip()
        decision = str(rec.get("decision") or "")
        stats[f"unique_{decision}"] += 1

        if decision == "accept" and final and final != inp:
            k = norm_key(instr, inp)
            if k not in seen:
                seen.add(k)
                exported.append({
                    "instruction": instr,
                    "input": inp,
                    "output": final,
                    "source": "feedback_accept",
                })
        elif decision == "accept" and final == inp:
            # Explicit identity confirmation
            k = norm_key(instr, inp)
            if k not in seen:
                seen.add(k)
                exported.append({
                    "instruction": instr,
                    "input": inp,
                    "output": inp,
                    "source": "feedback_identity",
                })

    if not args.no_seed:
        for instr, inp, out in V3_SEED_PAIRS:
            k = norm_key(instr, inp)
            if k not in seen:
                seen.add(k)
                exported.append({
                    "instruction": instr,
                    "input": inp,
                    "output": out,
                    "source": "v3_seed",
                })

    args.output.write_text(
        "\n".join(json.dumps(row, ensure_ascii=False) for row in exported) + ("\n" if exported else ""),
        encoding="utf-8",
    )

    print("=== v3 Dataset Prep Summary ===")
    for k, v in sorted(stats.items()):
        print(f"  {k}: {v}")
    print(f"  unique_deduped_events: {len(latest_by_key)}")
    print(f"  exported_pairs: {len(exported)} -> {args.output}")
    print("\nNote: Review v3_custom_pairs.jsonl before uploading to Colab to confirm no sensitive text is included.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
