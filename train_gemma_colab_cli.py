#!/usr/bin/env python3
"""Autonomous QLoRA fine-tuning script for localgrammer via Colab CLI.

Trains Gemma 3 1B-IT (or Gemma 2 2B-IT) on:
  - martinsr/c4_200m (streamed slice)
  - CoEdIT dataset
  - martinsr/wi_locness (config='wi', character-span edits applied)
  - custom Slack / email / developer chat pairs
  - ~10% identity (no-op) examples so clean sentences stay untouched

Benchmarks BEFORE vs AFTER on held-out jhu-clsp/jfleg (BLEU),
saves LoRA adapters, and exports merged Q4_K_M GGUF to /content/localgrammer-gemma-q4_k_m.gguf.
"""

from __future__ import annotations

import glob
import json
import os
import random
import re
import shutil
import time
from collections import Counter

import unsloth  # Must be imported before transformers/trl/peft for full optimizations
import sacrebleu
import torch
from datasets import Dataset, load_dataset
from transformers import TrainerCallback
from trl import SFTConfig, SFTTrainer
from unsloth import FastLanguageModel, is_bfloat16_supported

MODEL_NAME = os.environ.get("MODEL_NAME", "unsloth/gemma-3-1b-it")
MAX_SEQ_LENGTH = int(os.environ.get("MAX_SEQ_LENGTH", "512"))
LORA_R = int(os.environ.get("LORA_R", "32"))
LORA_ALPHA = int(os.environ.get("LORA_ALPHA", "64"))

C4_SAMPLES = int(os.environ.get("C4_SAMPLES", "50000"))
COEDIT_SAMPLES = int(os.environ.get("COEDIT_SAMPLES", "35000"))
WI_UPSAMPLE = int(os.environ.get("WI_UPSAMPLE", "2"))
IDENTITY_RATIO = float(os.environ.get("IDENTITY_RATIO", "0.10"))
CUSTOM_UPSAMPLE = int(os.environ.get("CUSTOM_UPSAMPLE", "12"))

NUM_EPOCHS = float(os.environ.get("NUM_EPOCHS", "1"))
LEARNING_RATE = float(os.environ.get("LEARNING_RATE", "1.5e-4"))
MAX_TRAIN_MINUTES = float(os.environ.get("MAX_TRAIN_MINUTES", "270"))  # 4.5h safe cap inside 5h budget

CHECKPOINT_DIR = "/content/checkpoints-gemma-lora"
LORA_FINAL_DIR = "/content/localgrammer-gemma-lora-final"
GGUF_DIR = "/content/localgrammer-gemma-gguf"
GGUF_OUT = "/content/localgrammer-gemma-q4_k_m.gguf"
METRICS_OUT = "/content/training_summary.json"
METRICS_LOG = "/content/metrics.jsonl"

SYSTEM_PROMPT = (
    "You are a concise, precise writing editor. Follow the editing instruction "
    "with minimal necessary changes to preserve the author's voice. "
    "Return ONLY the edited text with no preamble, quotes, or explanation."
)


class TimeBudgetCallback(TrainerCallback):
    """Logs metrics to JSONL and gracefully stops training cleanly before MAX_TRAIN_MINUTES."""

    def __init__(self, max_minutes: float):
        self.start = time.time()
        self.max_seconds = max_minutes * 60.0

    def on_log(self, args, state, control, logs=None, **kwargs):
        if not logs:
            return
        entry = {
            "step": state.global_step,
            "max_steps": state.max_steps,
            "elapsed_min": round((time.time() - self.start) / 60.0, 2),
        }
        for k in ("loss", "eval_loss", "learning_rate", "epoch"):
            if k in logs:
                entry[k] = float(logs[k])
        with open(METRICS_LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")
        loss_str = f"loss={entry['loss']:.4f}" if "loss" in entry else f"eval_loss={entry.get('eval_loss', 0):.4f}"
        pct = 100.0 * state.global_step / max(1, state.max_steps)
        print(
            f"[Step {state.global_step}/{state.max_steps} ({pct:.1f}%)] "
            f"{loss_str} | {entry['elapsed_min']:.1f}m elapsed",
            flush=True,
        )

    def on_step_end(self, args, state, control, **kwargs):
        elapsed = time.time() - self.start
        if elapsed >= self.max_seconds:
            print(
                f"\n[TimeBudget] Reached {elapsed/60:.1f} min "
                f"(budget {self.max_seconds/60:.1f} min) at step {state.global_step}. "
                "Stopping cleanly to evaluate & export GGUF!",
                flush=True,
            )
            control.should_training_stop = True
        return control


def clean_ok(src: str, tgt: str, min_len: int = 12, max_len: int = 450) -> bool:
    if not src or not tgt:
        return False
    if not (min_len <= len(src) <= max_len and min_len <= len(tgt) <= max_len):
        return False
    ratio = len(tgt) / max(1, len(src))
    return 0.55 <= ratio <= 1.65


def apply_wi_edits(text: str, edits: dict) -> str:
    starts = edits.get("start") or []
    ends = edits.get("end") or []
    repls = edits.get("text") or []
    spans = sorted(zip(starts, ends, repls), key=lambda x: (x[0], x[1]), reverse=True)
    out = text
    for s, e, r in spans:
        if 0 <= s <= e <= len(out):
            out = out[:s] + (r or "") + out[e:]
    return re.sub(r"\s+", " ", out).strip()


def main() -> None:
    t0 = time.time()
    gpu_name = torch.cuda.get_device_name(0) if torch.cuda.is_available() else "CPU"
    vram_gb = (
        torch.cuda.get_device_properties(0).total_memory / (1024**3)
        if torch.cuda.is_available()
        else 0.0
    )
    print(f"=== GPU: {gpu_name} ({vram_gb:.1f} GB VRAM) | Model: {MODEL_NAME} ===", flush=True)

    # Auto-tune micro-batch size by VRAM (effective batch size = 16)
    if vram_gb >= 35:
        batch_size, grad_accum = 16, 1
    elif vram_gb >= 20:
        batch_size, grad_accum = 8, 2
    else:
        batch_size, grad_accum = 4, 4
    print(f"Batch size: {batch_size} x grad_accum {grad_accum} = {batch_size * grad_accum}", flush=True)

    model, tokenizer = FastLanguageModel.from_pretrained(
        model_name=MODEL_NAME,
        max_seq_length=MAX_SEQ_LENGTH,
        load_in_4bit=True,
        dtype=None,
    )

    model = FastLanguageModel.get_peft_model(
        model,
        r=LORA_R,
        lora_alpha=LORA_ALPHA,
        lora_dropout=0.0,
        target_modules=[
            "q_proj", "k_proj", "v_proj", "o_proj",
            "gate_proj", "up_proj", "down_proj",
        ],
        bias="none",
        use_gradient_checkpointing="unsloth",
        random_state=42,
    )
    model.print_trainable_parameters()

    def edit_text(instruction: str, text: str, max_new_tokens: int = 160) -> str:
        messages = [{"role": "user", "content": f"{SYSTEM_PROMPT}\n\n{instruction}: {text}"}]
        prompt = tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=True
        )
        inputs = tokenizer(prompt, return_tensors="pt").to(model.device)
        if getattr(model, "generation_config", None) is not None:
            model.generation_config.max_length = None
        with torch.no_grad():
            outputs = model.generate(
                **inputs,
                max_new_tokens=max_new_tokens,
                temperature=0.0,
                do_sample=False,
            )
        gen = outputs[0][inputs["input_ids"].shape[1]:]
        return tokenizer.decode(gen, skip_special_tokens=True).strip()

    # Held-out JFLEG evaluation set (60 sentences)
    jfleg_val = load_dataset("jhu-clsp/jfleg", split="validation")
    jfleg_subset = [jfleg_val[i] for i in range(min(60, len(jfleg_val)))]

    def eval_jfleg(label: str) -> float:
        FastLanguageModel.for_inference(model)
        preds = []
        refs_t = [[], [], [], []]
        for row in jfleg_subset:
            preds.append(edit_text("Fix grammatical errors in this sentence", row["sentence"].strip()))
            corrs = [c.strip() for c in row["corrections"]]
            while len(corrs) < 4:
                corrs.append(corrs[-1])
            for j in range(4):
                refs_t[j].append(corrs[j])
        bleu = sacrebleu.corpus_bleu(preds, refs_t).score
        print(f"\n=== {label} JFLEG ({len(preds)} sents) BLEU: {bleu:.2f} ===", flush=True)
        for i in range(3):
            print(f"  IN  : {jfleg_subset[i]['sentence'].strip()}", flush=True)
            print(f"  PRED: {preds[i]}", flush=True)
            print(f"  REF : {jfleg_subset[i]['corrections'][0].strip()}\n", flush=True)
        return bleu

    baseline_bleu = eval_jfleg("BEFORE LoRA (Stock Gemma)")

    # --- Build Multi-Dataset Mix ---
    rng = random.Random(42)
    pairs: list[tuple[str, str, str, str]] = []

    print(f"Streaming {C4_SAMPLES:,} rows from martinsr/c4_200m...", flush=True)
    c4_stream = load_dataset("martinsr/c4_200m", split="train", streaming=True)
    c4_count = 0
    for row in c4_stream:
        src = str(row.get("input", "")).strip()
        tgt = str(row.get("output", "")).strip()
        if src == tgt or not clean_ok(src, tgt):
            continue
        pairs.append(("Fix grammatical errors in this sentence", src, tgt, "c4_200m"))
        c4_count += 1
        if c4_count >= C4_SAMPLES:
            break
    print(f"  Loaded {c4_count:,} c4_200m pairs", flush=True)

    print(f"Loading up to {COEDIT_SAMPLES:,} rows from CoEdIT...", flush=True)
    coedit_raw = load_dataset("grammarly/coedit")
    coedit_tasks = {"gec", "simplification", "coherence", "neutralization", "paraphrase", "clarity"}
    coedit_rows = [r for r in coedit_raw["train"] if r["task"] in coedit_tasks]
    rng.shuffle(coedit_rows)
    coedit_count = 0
    for row in coedit_rows:
        src_full = row["src"].strip()
        tgt = row["tgt"].strip()
        if ":" not in src_full:
            continue
        instr, text = src_full.split(":", 1)
        instr, text = instr.strip(), text.strip()
        if not clean_ok(text, tgt, min_len=10, max_len=500):
            continue
        pairs.append((instr, text, tgt, f"coedit:{row['task']}"))
        coedit_count += 1
        if coedit_count >= COEDIT_SAMPLES:
            break
    print(f"  Loaded {coedit_count:,} coedit pairs", flush=True)

    print("Loading martinsr/wi_locness (wi)...", flush=True)
    wi_ds = load_dataset("martinsr/wi_locness", "wi")
    wi_pairs = []
    for row in wi_ds["train"]:
        src = re.sub(r"\s+", " ", row["text"]).strip()
        tgt = apply_wi_edits(row["text"], row["edits"])
        if src != tgt and clean_ok(src, tgt, min_len=20, max_len=900):
            wi_pairs.append(("Fix grammatical errors in this text", src, tgt, "wi_locness"))
    for _ in range(WI_UPSAMPLE):
        pairs.extend(wi_pairs)
    print(f"  Loaded {len(wi_pairs):,} unique wi_locness pairs (x{WI_UPSAMPLE})", flush=True)

    custom_seed = [
        ("Fix grammatical errors in this sentence", "hi How r u ?", "Hi, how are you?"),
        ("Fix grammatical errors in this sentence", "hey can u check this pr asap its kinda urgent thx", "Hey, can you check this PR ASAP? It's kind of urgent, thanks."),
        ("Fix grammatical errors in this sentence", "i am going to the store yesterdays and buyed some milks.", "I went to the store yesterday and bought some milk."),
        ("Fix grammatical errors in this sentence", "why it is not working while iam typing", "Why isn't it working while I'm typing?"),
        ("Fix grammatical errors in this sentence", "lets deploy this to prod after lunch if tests passes", "Let's deploy this to prod after lunch if the tests pass."),
        ("Fix grammatical errors in this sentence", "i didnt got a chance to look into that bug yet sorry", "I didn't get a chance to look into that bug yet, sorry."),
        ("Fix grammatical errors in this sentence", "can we accept or decline before changing immediately?", "Can we accept or decline before applying the change immediately?"),
        ("Fix grammatical errors in this sentence", "please let me know if you have any question or feedback", "Please let me know if you have any questions or feedback."),
        ("Fix grammatical errors in this sentence", "the build was failing because of missing dependency in cargo", "The build was failing because of a missing dependency in Cargo."),
        ("Fix grammatical errors in this sentence", "we needs to optimize memory usages before shipping v1", "We need to optimize memory usage before shipping v1."),
        ("Fix grammatical errors in this sentence", "thanks for quick reply ill update the docs today evening", "Thanks for the quick reply—I'll update the docs this evening."),
        ("Fix grammatical errors in this sentence", "does this works on linux wayland too ?", "Does this work on Linux Wayland too?"),
        ("Make this sentence sound more professional", "hey can u send me the doc asap its kinda urgent thx", "Could you please send me the document as soon as possible? It's fairly urgent. Thank you."),
        ("Make this sentence more concise", "In order to make sure that we are able to finish the project on time, we really need to start working on it as soon as possible.", "To finish the project on time, we need to start as soon as possible."),
    ]
    for _ in range(CUSTOM_UPSAMPLE):
        for instr, s, t in custom_seed:
            pairs.append((instr, s, t, "custom"))

    n_identity = int(len(pairs) * IDENTITY_RATIO)
    clean_pool = [t for (_, _, t, _) in pairs if 15 <= len(t) <= 400]
    for clean_text in rng.sample(clean_pool, min(n_identity, len(clean_pool))):
        pairs.append(("Fix grammatical errors in this sentence", clean_text, clean_text, "identity"))

    rng.shuffle(pairs)
    print("Dataset mix:", dict(Counter(tag for (_, _, _, tag) in pairs)), flush=True)
    print(f"Total training examples: {len(pairs):,}", flush=True)

    def to_chat_text(instr: str, src: str, tgt: str) -> str:
        messages = [
            {"role": "user", "content": f"{SYSTEM_PROMPT}\n\n{instr}: {src}"},
            {"role": "assistant", "content": tgt},
        ]
        return tokenizer.apply_chat_template(
            messages, tokenize=False, add_generation_prompt=False
        )

    train_ds = Dataset.from_list([{"text": to_chat_text(i, s, t)} for (i, s, t, _) in pairs])
    val_rows = []
    for row in list(coedit_raw["validation"])[:400]:
        if ":" in row["src"]:
            i, s = row["src"].split(":", 1)
            val_rows.append({"text": to_chat_text(i.strip(), s.strip(), row["tgt"].strip())})
    val_ds = Dataset.from_list(val_rows)

    # --- QLoRA Training ---
    FastLanguageModel.for_training(model)
    use_bf16 = is_bfloat16_supported()
    use_fp16 = (not use_bf16) and ("gemma-3" not in MODEL_NAME.lower())
    trainer = SFTTrainer(
        model=model,
        processing_class=tokenizer,
        train_dataset=train_ds,
        eval_dataset=val_ds,
        callbacks=[TimeBudgetCallback(MAX_TRAIN_MINUTES)],
        args=SFTConfig(
            output_dir=CHECKPOINT_DIR,
            dataset_text_field="text",
            max_length=MAX_SEQ_LENGTH,
            dataset_num_proc=2,
            packing=True,
            per_device_train_batch_size=batch_size,
            gradient_accumulation_steps=grad_accum,
            warmup_steps=100,
            num_train_epochs=NUM_EPOCHS,
            learning_rate=LEARNING_RATE,
            fp16=use_fp16,
            bf16=use_bf16,
            logging_steps=25,
            eval_strategy="steps",
            eval_steps=500,
            save_strategy="steps",
            save_steps=500,
            save_total_limit=2,
            optim="adamw_8bit",
            weight_decay=0.01,
            lr_scheduler_type="cosine",
            seed=42,
            report_to="none",
        ),
    )

    existing_ckpts = sorted(glob.glob(f"{CHECKPOINT_DIR}/checkpoint-*"))
    resume_flag = len(existing_ckpts) > 0
    print("Starting training...", flush=True)
    trainer_stats = trainer.train(resume_from_checkpoint=resume_flag)
    print("Training metrics:", trainer_stats.metrics, flush=True)

    # --- Post-Training Eval ---
    after_bleu = eval_jfleg("AFTER QLoRA")
    print(f"JFLEG BLEU delta: {baseline_bleu:.2f} -> {after_bleu:.2f} ({after_bleu - baseline_bleu:+.2f})", flush=True)

    chat_tests = [
        ("Fix grammatical errors in this sentence", "hi How r u ?"),
        ("Fix grammatical errors in this sentence", "I am going to the store yesterdays and buyed some milks."),
        ("Fix grammatical errors in this sentence", "The meeting went well, and we agreed on the timeline for next week."),
        ("Fix grammatical errors in this sentence", "hey can u check why this script failing on linux"),
        ("Make this sentence more concise", "In order to make sure that we are able to finish the project on time, we really need to start working on it as soon as possible."),
        ("Make this sentence sound more professional", "hey can u send me the doc asap its kinda urgent thx"),
    ]
    sample_results = []
    for instr, sample in chat_tests:
        out = edit_text(instr, sample)
        sample_results.append({"instruction": instr, "input": sample, "output": out})
        print(f"[{instr}]\n  IN : {sample}\n  OUT: {out}\n", flush=True)

    # --- Save LoRA & Export Merged Q4_K_M GGUF ---
    model.save_pretrained(LORA_FINAL_DIR)
    tokenizer.save_pretrained(LORA_FINAL_DIR)
    print(f"Saved LoRA adapter to {LORA_FINAL_DIR}", flush=True)

    print("Exporting merged Q4_K_M GGUF...", flush=True)
    model.save_pretrained_gguf(GGUF_DIR, tokenizer, quantization_method="q4_k_m")
    gguf_files = glob.glob(f"{GGUF_DIR}/*.gguf")
    if not gguf_files:
        raise RuntimeError(f"No GGUF file produced in {GGUF_DIR}")
    shutil.copy2(gguf_files[0], GGUF_OUT)
    size_mb = os.path.getsize(GGUF_OUT) / (1024 * 1024)
    print(f"Exported GGUF: {GGUF_OUT} ({size_mb:.1f} MB)", flush=True)

    summary = {
        "gpu": gpu_name,
        "vram_gb": round(vram_gb, 2),
        "model_name": MODEL_NAME,
        "train_examples": len(pairs),
        "baseline_jfleg_bleu": round(baseline_bleu, 2),
        "after_jfleg_bleu": round(after_bleu, 2),
        "bleu_delta": round(after_bleu - baseline_bleu, 2),
        "elapsed_minutes": round((time.time() - t0) / 60.0, 2),
        "gguf_path": GGUF_OUT,
        "gguf_size_mb": round(size_mb, 1),
        "train_metrics": trainer_stats.metrics,
        "samples": sample_results,
    }
    with open(METRICS_OUT, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2)
    print(f"Wrote summary to {METRICS_OUT}", flush=True)


if __name__ == "__main__":
    main()
