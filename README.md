# localgrammer

**Local-first, human-in-the-loop writing assistant for Omarchy (Hyprland/Wayland)** — powered by a **QLoRA fine-tuned Gemma 3 1B** running locally via `llama.cpp` on CPU (~769 MB `Q4_K_M` GGUF, ~879 ms average latency on an AMD Ryzen 7 5700U).

All editing and feedback collection run **100% offline on your laptop**. Optional future fine-tuning in Google Colab only uses the reviewed, deduplicated dataset you explicitly choose to upload.

> **Demo:** Highlight text → **`Alt + G`** → toggle individual word/punctuation fixes → **`Enter`** to apply inline *(trimmed demo GIF/video coming soon).*

---

## What We Built

`localgrammer` replaces cloud grammar tools with a fast, fully local stack tailored to laptops without a discrete GPU:

```text
Highlighted text (any app on Omarchy)
        │  Alt + G
        ▼
localgrammer-inline.sh  ──  copies selection (backs up & restores clipboard)
        │
        ▼
localgrammer-check.py  ──  HTTP POST to http://127.0.0.1:8089/v1/chat/completions
        │
        ▼
llama-server  ──  localgrammer-gemma-v2-Q4_K_M.gguf (769 MB, CPU-only, --cache-prompt)
        │
        ▼
localgrammer-review.qml  ──  floating Accept (Enter) / Decline (Esc) chip near cursor
        │
        └── Accept → replaces highlighted text inline & restores original clipboard
```

Alongside the inline review workflow, `localgrammer` also includes an **Omarchy shell bar widget** (`rakesh.localgrammer`, `A✓`) with live server health status, editing modes (**Fix**, **Concise**, **Polish**, **Pro**), clipboard auto-watch (`wl-paste --watch`, 1.5 s debounce, zero idle polling), and plain-text-safe rendering.

---

## Repository Contents

| File / Folder | Purpose |
| :--- | :--- |
| `train_gemma_localgrammer_v2_l4.ipynb` | **Recommended Colab v2 notebook** (NVIDIA L4, `bf16`, response-only loss masking, buffered C4 shuffle + dedup, 18% identity ratio, JFLEG GLEU/BLEU + Overcorrection eval, checkpoints every 150 steps, fixed `_gguf` export path). |
| `train_gemma_localgrammer_colab.ipynb` | Earlier v1 Colab notebook (with `transformers 5.24` / `SFTConfig` fixes). |
| `train_gemma_colab_cli.py` | Headless CLI training script used via `colab` CLI. |
| `merge_lora.py` | Pure CPU LoRA merger (`W + (alpha / r) * (B @ A)`) for merging PEFT adapters (`adapter_model.safetensors`) into base `unsloth/gemma-3-1b-it` without a GPU. |
| `v2_eval_summary.json` | Saved Before vs. After evaluation metrics from the completed v2 L4 training run. |
| `localgrammer-check.py` | Python CLI bridge reading Wayland selection/clipboard/stdin, auto-starting `llama-server` on demand, preserving `` `code` ``/URLs/emails/newlines across paragraphs, computing word/punctuation diffs & selectable edit hunks, and logging local feedback with `prompt` + `model_version`. |
| `localgrammer-server.py` | On-demand `llama-server` lifecycle manager with a **5-minute idle shutdown watchdog** (`--ensure`, `--status`, `--stop`) to save RAM and battery. |
| `prepare_v3_dataset.py` | Deduplicates local `~/.local/state/localgrammer/feedback.jsonl` and exports `v3_custom_pairs.jsonl` (gitignored for privacy) merged with lowercase/multi-sentence/tech edge-case seeds for v3 LoRA training. |
| `localgrammer-inline.sh` | Hyprland hotkey driver: captures selection (PID-guarded lock dir, clipboard backup/restore, trimmed latency), launches the review chip, and pastes only accepted changes inline. |
| `localgrammer-review.qml` | Standalone Quickshell `WlrLayershell` overlay chip with **per-hunk selective Accept/Reject**, live `Result:` preview, and **in-chip mode switcher** (`1 Fix`, `2 Concise`, `3 Polish`, `4 Pro`). |
| `localgrammer-tip.sh` | Optional notification-toast variant using `omarchy-notification-send`. |
| `omarchy-plugin/` | Snapshot of the installed Omarchy bar widget (`manifest.json`, `BarWidget.qml`, `i18n/en.json`). |

*(Large binaries — `.gguf` weights, `adapters/`, `.venv-merge/`, and `llama_cpp_conv/` — are excluded via `.gitignore`.)*

---

## Training Summary (v2 QLoRA on NVIDIA L4)

### Configuration
- **Base model:** `unsloth/gemma-3-1b-it` (4-bit QLoRA during training)
- **LoRA:** `r = 32`, `lora_alpha = 64` (scaling `2.0`), all attention + MLP projections (`182` merged layers)
- **Training objective:** Assistant-response-only loss masking via Unsloth `train_on_responses_only` (`<start_of_turn>user\n` → `<start_of_turn>model\n`, `packing=False`)
- **Dataset mix (`103,554` deduplicated examples, 1 epoch):**
  - `martinsr/c4_200m` — 50,000 buffered-shuffled streamed pairs (`buffer_size=20_000`)
  - **CoEdIT** dataset — 35,000 multi-capability pairs (`gec`, `simplification`, `coherence`, `neutralization`, `paraphrase`, `clarity`)
  - `martinsr/wi_locness` (`config="wi"`) — human-annotated essay edits (character-span edits applied, upsampled 2×)
  - Custom Slack / email / technical writing examples
  - **18% identity (no-op) examples** to teach minimal editing and preserve the author's voice
- **Optimization:** `AdamW 8-bit`, `lr = 1.5e-4`, cosine schedule, `warmup_steps = 100`, effective batch size `16`
- **Training run:** `2,489 s` (**41.5 min**), final `train_loss = 0.5047`

### Held-Out Evaluation (`v2_eval_summary.json`)

| Metric | Stock Gemma 3 1B | localgrammer v2 QLoRA | Delta |
| :--- | :---: | :---: | :---: |
| **JFLEG GLEU** *(200 sents, higher = better)* | `28.18` | **`41.19`** | **`+13.01` (+46%)** |
| **JFLEG BLEU** *(200 sents, higher = better)* | `67.07` | **`81.96`** | **`+14.89`** |
| **Clean Overcorrection Rate** *(100 sents, lower = better)* | `100.0%` | **`52.0%`** | **`-48.0 pts`** |

> **Current limitation:** Clean overcorrection is still **`52.0%`** (down from `100%`), meaning the 1B model can occasionally tweak already-valid or terse technical sentences (e.g., inserting `"The"` before `"Cargo build..."`). That is why `localgrammer` ships with **per-hunk selective Accept/Reject** and targets `< 20%` overcorrection in v3.

---

## Local Merge, Quantization & Live Verification

Because Unsloth wrote the Colab GGUF into `/content/localgrammer-gemma-v2-gguf_gguf/` (an extra `_gguf` suffix), the exported file wasn't copied to Drive before the VM terminated — **but the trained LoRA adapter (`localgrammer-gemma-v2-lora-final/`) survived in Google Drive**. We recovered and built the final GGUF entirely on CPU in ~34 seconds with zero extra GPU credits:

1. Merged all `182` LoRA layers into base `unsloth/gemma-3-1b-it` with `merge_lora.py` (`1907.2 MB` BF16 safetensors).
2. Converted HF → BF16 GGUF via `llama.cpp/convert_hf_to_gguf.py`.
3. Quantized BF16 → `Q4_K_M` via `llama-quantize` → `~/Models/localgrammer-gemma-v2-Q4_K_M.gguf` (**769 MB**).

### Live Latency & Behavior (AMD Ryzen 7 5700U, 13 GB RAM, CPU-only)

Measured via `localgrammer-check.py` against `llama-server -c 2048 -t 8 --cache-prompt` (`avg: 879 ms`, `min: 640 ms`, `max: 1059 ms`):

| Mode | Input | Output | Latency |
| :--- | :--- | :--- | :---: |
| `fix` | `hi How r u ?` | `Hi, how are you?` | `640 ms` |
| `fix` | `I am going to the store yesterdays and buyed some milks.` | `I went to the store yesterday and bought some milk.` | `883 ms` |
| `fix` | `why it is not working while iam typing` | `why it is not working while iam typing.` *(minor miss on `iam` / `it is` — target for v3 casual-chat data)* | `734 ms` |
| `fix` | `Cargo build succeeded with zero warnings on Rust 1.85.` | *(unchanged — exact no-op)* | `943 ms` |
| `fix` | `The meeting went well, and we agreed on the timeline for next week.` | *(unchanged — exact no-op)* | `915 ms` |
| `concise` | `In order to make sure that we are able to finish the project on time, we really need to start working on it as soon as possible.` | `We need to start working on it as soon as possible to finish the project on time.` | `1059 ms` |
| `professional` | `hey can u send me the doc asap its kinda urgent thx` | `Could you please send me the document as soon as possible? It's a bit urgent.` | `976 ms` |

---

## Quick Start (One-Command Install on Omarchy / Hyprland)

```bash
git clone https://github.com/rakeshreddy06/localgrammer.git
cd localgrammer
./install.sh --bind
```

`install.sh` checks CLI dependencies (`python3`, `jq`, `wl-paste`, `wl-copy`, `wtype`, `qs`, `hyprctl`, `llama-server`), installs the Omarchy bar widget (`rakesh.localgrammer`) with portable paths, and adds the **`Alt + G`** binding to `~/.config/hypr/bindings.lua`.

### Model Weights
Place the quantized **`Q4_K_M` GGUF** (~769 MB) at:
```text
~/Models/localgrammer-gemma-v2-Q4_K_M.gguf
```
- **Download:** *(Attach `localgrammer-gemma-v2-Q4_K_M.gguf` as a GitHub Release asset or download from your own Drive/HF Hub.)*
- **Or train your own:** Open `train_gemma_localgrammer_v2_l4.ipynb` in Google Colab (NVIDIA L4, ~41.5 min) and merge locally with:
  ```bash
  python3 merge_lora.py --base ./base_gemma3 --adapter ./adapters/localgrammer-gemma-v2-lora-final --out ./merged_gemma3_v2
  ```

### On-demand inference server (auto-starts & unloads after 5 min idle)
`localgrammer-check.py` automatically calls `localgrammer-server.py --ensure` on your first request — no manual daemon required! You can inspect or stop it anytime:
```bash
python3 localgrammer-server.py --status
python3 localgrammer-server.py --stop
```

Or run `llama-server` manually:
```bash
~/.local/bin/llama-server \
  -m ~/Models/localgrammer-gemma-v2-Q4_K_M.gguf \
  --host 127.0.0.1 --port 8089 -c 2048 -t 8 --cache-prompt --log-disable
```

### 4. Use it
1. Highlight any text in any app (browser, editor, chat, terminal) — or copy it first.
2. Press **`Alt + G`**.
3. Review the interactive word/punctuation diff chip right near your cursor:
   - **`1` / `2` / `3` / `4`** (or click pills) — switch live between **Fix**, **Concise**, **Polish**, and **Pro**.
   - **Click any change pill** (or **`←`/`→` + `Space`**) — toggle individual edits between **Apply ✓** and **Keep original ✕**.
   - **`A` / `D`** — select all or none.
   - **`Enter`** — paste **only** your accepted changes inline.
   - **`Esc`** — cancel without touching your text.

Every Accept/Reject decision is logged **100% locally** to `~/.local/state/localgrammer/feedback.jsonl` so future v3 LoRA runs can learn directly from your preferences.

### Key Engineering Lessons Learned
- **Never use `flock` FD inheritance around `wl-copy`**: `wl-copy` forks a background daemon that keeps the Wayland clipboard alive and inherits open file descriptors, permanently blocking future runs. Use an atomic PID-guarded `mkdir` lock instead.
- **Standalone Quickshell overlays beat desktop notifications**: Notifications can be silently suppressed when Do Not Disturb is active, whereas a lightweight `WlrLayershell` overlay (~0.35 s launch) always appears cleanly near the cursor without tiling disruption.
- **`transformers 5.24+` & Unsloth quirks**: Import `unsloth` before `transformers`/`trl`/`peft`, use `SFTConfig` with `warmup_steps` (not `warmup_ratio`), disable `fp16` for Gemma 3 on T4, use `packing=False` with `train_on_responses_only`, and search both `<dir>` and `<dir>_gguf` when copying Unsloth's GGUF output.
- **Local LoRA merging works great on CPU**: For 1B models, merging `adapter_model.safetensors` directly into base BF16 weights and quantizing with `llama-quantize` takes ~34 seconds on a laptop.

---

## Continuous Fine-Tuning Loop (v3 & Beyond)

This is a **human-in-the-loop supervised fine-tuning (SFT) loop** (not online learning or RLHF): every time you use **`Alt + G`**, your selective Accept/Reject decisions accumulate locally in `feedback.jsonl`, and you periodically run a reviewed QLoRA fine-tune to specialize future model versions to your writing preferences.

*(Privacy note: inference and feedback logging are 100% local. Only if you choose to run optional fine-tuning on Google Colab do you upload the reviewed `v3_custom_pairs.jsonl` dataset.)*

```mermaid
flowchart LR
    A["Use Alt + G daily"] --> B["Local log\nfeedback.jsonl"]
    B --> C["prepare_v3_dataset.py\n(dedupe + add edge-case seeds)"]
    C --> D["Review & scrub\nv3_custom_pairs.jsonl"]
    D --> E["Upload to Drive &\nrun Colab QLoRA v3 (L4)"]
    E --> F["Benchmark vs v2\n(GLEU, Overcorrection, latency)"]
    F --> G["Merge + quantize Q4_K_M\n& swap into ~/Models/"]
```

### How to run your next fine-tune
1. **Collect real feedback locally** — Use **`Alt + G`** normally for days/weeks. Every `accept`, partial-hunk edit, `decline`, and `looks_good` (no-op) check is appended to `~/.local/state/localgrammer/feedback.jsonl` with exact `mode`, `prompt`, `model_version`, `accepted_hunks`, and `rejected_hunks`.
   *(Tip: Aim for ~100–500 unique real decisions before a new fine-tune pass.)*
2. **Build & deduplicate the custom dataset:**
   ```bash
   python3 prepare_v3_dataset.py
   ```
   This collapses duplicate retries (keeping your latest decision per `(mode, input)`), turns accepted & partial-hunk edits into gold pairs, merges targeted lowercase/multi-sentence/tech seeds using the **exact live prompts**, and writes `v3_custom_pairs.jsonl` (gitignored so personal text is never committed).
3. **Review for privacy** — Open `v3_custom_pairs.jsonl` and remove any sensitive emails, names, or secrets before uploading.
4. **Upload & train v3 on Colab (NVIDIA L4, `bf16`):**
   - Upload `v3_custom_pairs.jsonl` to `MyDrive/localgrammer/custom_pairs.jsonl` (matching `DRIVE_ROOT` inside the notebook).
   - Open `train_gemma_localgrammer_v2_l4.ipynb` on Colab L4 and update:
     - **`SYSTEM_PROMPT` / `fix` instruction** to match live `localgrammer-check.py` (`"Fix grammar, spelling, capitalization, and punctuation errors in this text"`).
     - **Training mix priorities for v3:**
       - Pure minimal-edit `fix` pairs (tight edit-distance cap; drop heavy `paraphrase`/`coherence` from `fix` mode).
       - **Lowercase → proper-case** multi-sentence paragraphs (~5–10%) so the model never skips missing capitals.
       - **Code-mixed & terse tech lines** (e.g., `PR merged.`, `Cargo build succeeded...`, `__LG0__` placeholders).
       - **Slightly higher identity ratio (~20–25%)** on clean sentences to push clean overcorrection rate below `20%`.
     - **Output paths:** Bump `CHECKPOINT_DIR`, `LORA_FINAL_DIR`, and `GGUF_DRIVE_OUT` to `v3` so `v2` stays backed up.
   - *(Optional fast personalization pass: start from your saved `v2` LoRA adapter with a lower LR like `3e-5` instead of retraining all 100k rows from scratch!)*
5. **Merge & quantize locally (~34 s on CPU):**
   ```bash
   python3 merge_lora.py --base ./base_gemma3 --adapter ./adapters/localgrammer-gemma-v3-lora-final --out ./merged_gemma3_v3
   # Convert merged HF safetensors -> BF16 GGUF -> Q4_K_M in ~/Models/
   ```
6. **Promote only if v3 beats v2** across all 3 objectives:
   - **Accuracy:** Higher held-out **JFLEG GLEU** (`v2` baseline: `41.19`)
   - **Meaning preservation:** Lower **Clean Overcorrection Rate** (`v2` baseline: `52.0%`) & zero mangled code/URLs
   - **Latency:** Comparable or faster local **p50/p95 ms** on CPU (`v2` baseline: `879 ms avg`)
7. **Hot-swap cleanly:** Point `LOCALGRAMMER_MODEL_PATH` (or replace `~/Models/localgrammer-gemma-v2-Q4_K_M.gguf`) and run `python3 localgrammer-server.py --stop` — the next **`Alt + G`** press auto-starts the new model!

---

## License
- **Code & scripts:** Released under the [MIT License](LICENSE).
- **Model weights:** Gemma 3 1B base and fine-tuned weights are governed by [Google's Gemma Terms of Use](https://ai.google.dev/gemma/terms).
- **Datasets:** Third-party training datasets (`c4_200m`, **CoEdIT**, `wi_locness`, `jfleg`) remain under their respective upstream licenses.

---

## Roadmap
- **Public GGUF release** hosted on GitHub Releases / Hugging Face Hub for one-command download.
- **v3 fine-tuning pass** trained on live `feedback.jsonl`, exact live prompts, lowercase multi-sentence paragraphs, and tighter minimal-edit filtering (target: clean overcorrection `< 20%`).
- **Dedicated hotkeys** for `concise`, `polish`, and `professional` modes alongside in-chip `1`–`4` switching.
- **Optional browser extension / editor plugin** talking to the same `127.0.0.1:8089` endpoint for live typing-pause underlines.
