#!/usr/bin/env python3
"""Merge a PEFT LoRA adapter into a base safetensors model on CPU with zero GPU needed."""

from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import torch
from safetensors.torch import load_file, save_file


def main() -> None:
    parser = argparse.ArgumentParser(description="Merge a PEFT LoRA adapter into a base safetensors model on CPU")
    parser.add_argument("--base", type=Path, required=True, help="Path to base HF model directory (with model.safetensors)")
    parser.add_argument("--adapter", type=Path, required=True, help="Path to PEFT LoRA adapter directory")
    parser.add_argument("--out", type=Path, required=True, help="Output directory for merged HF model")
    args = parser.parse_args()

    base_dir: Path = args.base
    adapter_dir: Path = args.adapter
    out_dir: Path = args.out

    cfg = json.loads((adapter_dir / "adapter_config.json").read_text())
    r = float(cfg["r"])
    alpha = float(cfg["lora_alpha"])
    scaling = alpha / r
    print(f"LoRA config: r={r}, lora_alpha={alpha}, scaling={scaling}", flush=True)

    print("Loading base weights...", flush=True)
    base_state = load_file(str(base_dir / "model.safetensors"), device="cpu")
    print(f"  Loaded {len(base_state)} base tensors", flush=True)

    print("Loading LoRA adapter weights...", flush=True)
    lora_state = load_file(str(adapter_dir / "adapter_model.safetensors"), device="cpu")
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

    if out_dir.exists():
        shutil.rmtree(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)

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
        src = adapter_dir / fname if (adapter_dir / fname).exists() else base_dir / fname
        if src.exists():
            shutil.copy2(src, out_dir / fname)

    print("Saving merged model.safetensors...", flush=True)
    save_file(base_state, str(out_dir / "model.safetensors"), metadata={"format": "pt"})
    size_mb = (out_dir / "model.safetensors").stat().st_size / (1024 * 1024)
    print(f"Saved merged HF model to {out_dir} ({size_mb:.1f} MB)", flush=True)


if __name__ == "__main__":
    main()
