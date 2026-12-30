#!/usr/bin/env python3
"""Merge a PEFT LoRA adapter into a base safetensors model on CPU with zero GPU needed."""

from __future__ import annotations

import json
import shutil
from pathlib import Path

import torch
from safetensors.torch import load_file, save_file

BASE_DIR = Path("/home/rakesh/Projects/localgrammer/base_gemma3")
ADAPTER_DIR = Path("/home/rakesh/Projects/localgrammer/adapters/localgrammer-gemma-v2-lora-final")
OUT_DIR = Path("/home/rakesh/Projects/localgrammer/merged_gemma3_v2")


def main() -> None:
    cfg = json.loads((ADAPTER_DIR / "adapter_config.json").read_text())
    r = float(cfg["r"])
    alpha = float(cfg["lora_alpha"])
    scaling = alpha / r
    print(f"LoRA config: r={r}, lora_alpha={alpha}, scaling={scaling}", flush=True)

    print("Loading base weights...", flush=True)
    base_state = load_file(str(BASE_DIR / "model.safetensors"), device="cpu")
    print(f"  Loaded {len(base_state)} base tensors", flush=True)

    print("Loading LoRA adapter weights...", flush=True)
    lora_state = load_file(str(ADAPTER_DIR / "adapter_model.safetensors"), device="cpu")
    print(f"  Loaded {len(lora_state)} adapter tensors", flush=True)

    pairs: dict[str, dict[str, torch.Tensor]] = {}
    for k, v in lora_state.items():
        if k.endswith(".lora_A.weight"):
            base_k = k.removeprefix("base_model.model.").removesuffix(".lora_A.weight") + ".weight"
            pairs.setdefault(base_k, {})["A"] = v
        elif k.endswith(".lora_B.weight"):
            base_k = k.removeprefix("base_model.model.").removesuffix(".lora_B.weight") + ".weight"
            pairs.setdefault(base_k, {})["B"] = v

    print(f"Found {len(pairs)} target LoRA layers to merge", flush=True)
    merged_count = 0
    for base_k, ab in sorted(pairs.items()):
        if base_k not in base_state:
            raise KeyError(f"Adapter target {base_k} not found in base_state! Sample keys: {list(base_state.keys())[:5]}")
        if "A" not in ab or "B" not in ab:
            raise ValueError(f"Incomplete LoRA pair for {base_k}: {list(ab.keys())}")
        w = base_state[base_k]
        orig_dtype = w.dtype
        A = ab["A"].to(torch.float32)
        B = ab["B"].to(torch.float32)
        delta = (B @ A) * scaling
        if delta.shape != w.shape:
            raise ValueError(f"Shape mismatch for {base_k}: delta={delta.shape} vs base={w.shape}")
        base_state[base_k] = (w.to(torch.float32) + delta).to(orig_dtype)
        merged_count += 1

    print(f"Successfully merged {merged_count} LoRA layers.", flush=True)

    if OUT_DIR.exists():
        shutil.rmtree(OUT_DIR)
    OUT_DIR.mkdir(parents=True, exist_ok=True)

    # Copy config & tokenizer files (prefer adapter's tokenizer/chat template where present)
    for fname in [
        "config.json",
        "generation_config.json",
        "added_tokens.json",
        "special_tokens_map.json",
        "chat_template.jinja",
        "tokenizer.json",
        "tokenizer.model",
        "tokenizer_config.json",
    ]:
        src = ADAPTER_DIR / fname if (ADAPTER_DIR / fname).exists() else BASE_DIR / fname
        if src.exists():
            shutil.copy2(src, OUT_DIR / fname)

    print("Saving merged model.safetensors...", flush=True)
    save_file(base_state, str(OUT_DIR / "model.safetensors"), metadata={"format": "pt"})
    size_mb = (OUT_DIR / "model.safetensors").stat().st_size / (1024 * 1024)
    print(f"Saved merged HF model to {OUT_DIR} ({size_mb:.1f} MB)", flush=True)


if __name__ == "__main__":
    main()
