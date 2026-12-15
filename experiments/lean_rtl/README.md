# Lean to RTL evaluation

[Accuracy and runtime across three models](results/MODELS.md) · [Goedel precision study](results/README.md) · [Dataset sources and revisions](DATA.md)

This experiment asks how well Lean theorem provers and a code model implement digital circuits from natural-language specifications. It reuses ChipMATE's benchmark interfaces and scoring code. The scores here belong to the Lean experiment and are separate from the ChipMATE agent results.

1. Give the model the public specification, port declaration, and a fixed description of the supported CKTLean operations. Withhold implementation bodies and tests.
2. Ask for the body of a Lean circuit, supply the signature, and compile with NL2Chip. Connect the generated SystemVerilog module to the requested top-level interface.
3. Score using Icarus Verilog and each suite's testbench. The primary circuit metric is functional simulation. ChipBench-SC also has a separate strict score for source-level constraints. The run does not use synthesis or return test results to the model.

The experiment covers 156 VerilogEval V2, 33 RTLLM V2, 30 ChipBench-SC and 78 CVDP cid003 tasks. We generate five independent answers per task. Both pass rates count distinct tasks. **Pass@1** uses only the answer with seed 0, regardless of completion order. **Pass@5** uses any success among seeds 0–4. Both rates use 30 as the denominator for ChipBench-SC and 297 for the combined results.

In each summary, `first_passed` counts tasks solved on seed 0 and `solved` counts tasks solved within five attempts. The separate `passed_samples` field counts successful generations across all seeds for diagnostics. This first-attempt definition applies to the Lean experiment. ChipMATE paper Table 1 retains its original estimator.

## Verify the archive without a GPU

Run these commands from this directory using Python 3.11 or newer. The audit uses only the Python standard library.

```bash
python3 audit_results.py
python3 analysis/compare_models.py --readme
python3 analysis/compare_models.py | diff -u results/MODELS.md -
python3 analysis/compare_precision.py results/fp8_replay results/bf16_all --out work/precision
```

The archive contains verdicts, generation lengths, input hashes and configuration metadata. Model weights, prompts, generated code, third-party test data, credentials and machine logs are excluded. The script hashes in each historical manifest identify the original evaluation code. This portable copy replaces machine-specific paths and the original local client. Its prompts were checked against all 297 archived hashes.

## Prepare a fresh run

Use Linux with Git, a C toolchain, Icarus Verilog 11 (`iverilog` and `vvp`), `prlimit` and the Elan toolchain manager. Read the [data terms and setup](DATA.md) first. The following setup keeps private data and dependencies outside the archive.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e ../.. pyslang==10.0.0 cocotb==2.0.1 pytest
python3 prepare_data.py
python3 prepare_data.py --check
./run.sh bf16 --check
git clone https://github.com/menik1126/NL2Chip.git NL2Chip
git -C NL2Chip checkout 5f068aa54182642d5b2d7d89226ae2b37a795708
(cd NL2Chip && lake build Cktlean)
export NL2CHIP="$PWD/NL2Chip"
export LEAN_BIN="$(cd "$NL2CHIP" && elan which lean)"
python3 -B test_batch.py
```

The tests use synthetic circuits. For existing environments, point `NL2CHIP` at the upstream project, `LEAN_BIN` at its Lean 4.28.0-rc1 executable, and optionally `CVDP_PYTHON` at a separate Python interpreter with cocotb and pytest installed.

## Generate and evaluate

Use an isolated, disposable evaluation environment. The restrictive expression parser, identifier rewriting and process limits are defense in depth. They do not provide a sandbox for arbitrary Lean, Verilog, or downloaded Python test code. Keep credentials outside the checkout and outside the reach of test processes.

The recorded runs used vLLM 0.19.0 on one H100 80 GB, with 40 concurrent sequences and 48 client workers. For the Goedel runs, use a trusted local endpoint bound to loopback with model name `Goedel-Prover-V3`. Set `MODEL_ROOT` to the exact absolute model directory used by the server, with basename `Goedel-Prover-V3` or `Goedel-Prover-V3-FP8`. The server must report this path under `/v1/models`. Use the pinned [BF16](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3/tree/a3c768ef80fa584bee63777bc68eecaf6c0858ca) or [FP8](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3-FP8/tree/88630c2b801302bd4f6528abb0963371ddd4dbff) files and check the revision before serving. [Runtime settings](results/bf16_all/runtime.json) give the exact limits.

```bash
export VLLM_PORT=8173
export VLLM_KEY_FILE=/path/to/private/key-file
export MODEL_ROOT=/path/to/models/Goedel-Prover-V3
./run.sh bf16 --workers 48
python3 report.py runs/bf16_all --audit
```

To run the other precision, change the endpoint to the matching FP8 server, update `MODEL_ROOT`, and use `./run.sh fp8 --workers 48`. Rerun the same command after interruption to use saved answers. Each run has its own locked directory under `runs/`. A configuration change requires a new directory. The compatibility audit for three Icarus testbench issues is reported separately and never replaces primary scores.

### Additional BF16 checkpoints

The additional runs keep the same sampling parameters and pre-template prompts. Each model uses its own tokenizer and shipped chat template. The request sets `enable_thinking=false` for every model. Seed-Coder uses its Instruct template and has no separate reasoning parser. Its native template prepends the default programming-assistant system message when the request has only a user message. No custom system message was supplied.

| Run name | Pinned checkpoint | vLLM served name and model directory basename | Runtime |
|---|---|---|---|
| `pythagoras_bf16` | [Pythagoras-LM](https://huggingface.co/Pythagoras-LM/Pythagoras-Prover-32B/tree/de862fe8358461b5b90e95d25609929d4ff6ef9d) | `Pythagoras-Prover-32B` | [settings](results/pythagoras_bf16/runtime.json) |
| `seed_coder_bf16` | [ByteDance-Seed](https://huggingface.co/ByteDance-Seed/Seed-Coder-8B-Instruct/tree/1c5af72afa21c22c9272a0b60a3a404195e88fcd) | `Seed-Coder-8B-Instruct` | [settings](results/seed_coder_bf16/runtime.json) |

Start the corresponding local server before each command. Both checkpoints used an unquantized BF16 server with a 32,768-token context, tensor parallel size 1 and prefix caching. The Pythagoras server used the Qwen3 reasoning parser. Verify the exact revision and runtime settings separately. The client checks the model identifier and directory returned by the server.

For example, in a disposable single-user GPU environment with vLLM 0.19.0, run the following in a separate terminal with `VLLM_PORT`, `VLLM_KEY_FILE` and `MODEL_ROOT` set as above. Keep the endpoint isolated from other clients. The recorded deployment additionally used a local authentication middleware for auxiliary routes and a private single-process distributed store.

```bash
case "${MODEL_ROOT##*/}" in
  Pythagoras-Prover-32B) opts=(--gpu-memory-utilization 0.94 --reasoning-parser qwen3) ;;
  Seed-Coder-8B-Instruct) opts=(--gpu-memory-utilization 0.60) ;;
  *) echo 'Expected a pinned additional BF16 checkpoint' >&2; exit 2 ;;
esac
VLLM_API_KEY="$(cat "$VLLM_KEY_FILE")" vllm serve "$MODEL_ROOT" \
    --host 127.0.0.1 --port "$VLLM_PORT" --served-model-name "${MODEL_ROOT##*/}" \
    --dtype bfloat16 --tensor-parallel-size 1 --max-model-len 32768 \
    --max-num-seqs 40 --enable-prefix-caching "${opts[@]}"
```

Use the corresponding client command in the evaluation environment.

```bash
MODEL_ROOT=/path/to/models/Pythagoras-Prover-32B ./run.sh pythagoras_bf16 --workers 48
# Switch the server to Seed-Coder before starting the second run.
MODEL_ROOT=/path/to/models/Seed-Coder-8B-Instruct ./run.sh seed_coder_bf16 --workers 48
```

The historical runs used a thin local driver around the Goedel evaluator. The portable runner selects the checkpoint directly. All four scorers and the adapter used the same source hashes across the three BF16 runs. The offline audit checks every task, sample, verdict and aggregate. The archived timing summaries are measurements from the original machine. To verify them against the private files, `analysis/timing.py` takes the original run directory, its stripped archive directory and the uninterrupted batch log. It checks the recorded requests, verdicts, prompt hashes and evaluator hashes before printing aggregate counts and durations. Public files alone cannot remeasure time.

The bundled `results/export_run.py` strips original run artifacts for publication. The historical archive audit requires the original scorer hashes. For a new run with the portable scripts, keep a separate output directory and use `report.py --audit` on that run. The published scores remain under `results/`.

The `def` diagnostic in the comparison counts one exact parser error. Seed-Coder also produced 185 rejections for the name `leanCircuit`. Those samples are already in the DSL rejection total and are outside the `def` count.

### Cross-check of the published evaluator

Using the saved Pythagoras and Seed-Coder responses, we checked all 2,970 prompt texts and reproduced all 2,276 parser rejections and 682 Lean source files. Twelve generations hit the output cap. Rewrapping the original compiler output reproduced all 315 RTL files and five interface rejections. We replayed all 315 emitted designs with the portable scorers. Every functional and strict verdict matched, including 142 functional passes and six CVDP timeouts at the 300-second limit. This check reused the original raw compiler output. It added no new generation samples or scoring attempts to the published denominators.

### Goedel direct control

To repeat the optional single-sample SC control after generating both sets of local answers, run these two scripts first for FP8 and then for BF16 with the corresponding server active. Both expect the local prompts in `runs/`. They do not use the stripped public archive as a response cache.

```bash
python3 analysis/direct_control.py --precision fp8
python3 analysis/score_direct.py --precision fp8
```

The restricted DSL has one implicit clock and does not cover all timing and reset conventions. Passing simulation exercises selected inputs only. It does not establish formal equivalence.
