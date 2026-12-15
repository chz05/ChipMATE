# Lean to RTL evaluation

[Goedel results and paired comparisons](results/README.md) · [Dataset sources and revisions](DATA.md)

This experiment asks whether a Lean theorem prover can implement digital circuits from natural-language specifications. It reuses ChipMATE's benchmark interfaces and scoring code. The scores here belong to the Lean experiment and are separate from the ChipMATE agent results.

1. Give the model the public specification, port declaration, and a fixed description of the supported CKTLean operations. Withhold implementation bodies and tests.
2. Ask for the body of a Lean circuit, supply the signature, and compile with NL2Chip. Connect the generated SystemVerilog module to the requested top-level interface.
3. Score using Icarus Verilog and each suite's testbench. The primary circuit metric is functional simulation. ChipBench-SC also has a separate strict score for source-level constraints. The run does not use synthesis or return test results to the model.

The experiment covers 156 VerilogEval V2, 33 RTLLM V2, 30 ChipBench-SC and 78 CVDP cid003 tasks. Five independent samples per task give 1,485 samples per checkpoint. See the [result notes](results/README.md) for denominators and limitations.

## Verify the archive without a GPU

Run these commands from this directory using Python 3.11 or newer. The audit uses only the Python standard library.

```bash
python3 audit_results.py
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

The recorded runs used vLLM 0.19.0 on one H100 80 GB, with 40 concurrent sequences and 48 client workers. Use a trusted local endpoint bound to loopback with model name `Goedel-Prover-V3`. Set `MODEL_ROOT` to the exact absolute model directory used by the server, with basename `Goedel-Prover-V3` or `Goedel-Prover-V3-FP8`. The server must report this path under `/v1/models`. Use the pinned [BF16](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3/tree/a3c768ef80fa584bee63777bc68eecaf6c0858ca) or [FP8](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3-FP8/tree/88630c2b801302bd4f6528abb0963371ddd4dbff) files and check the revision before serving. [Runtime settings](results/bf16_all/runtime.json) give the exact limits.

```bash
export VLLM_PORT=8173
export VLLM_KEY_FILE=/path/to/private/key-file
export MODEL_ROOT=/path/to/models/Goedel-Prover-V3
./run.sh bf16 --workers 48
python3 report.py runs/bf16_all --audit
```

To run the other precision, change the endpoint to the matching FP8 server, update `MODEL_ROOT`, and use `./run.sh fp8 --workers 48`. Rerun the same command after interruption to use saved answers. Each run has its own locked directory under `runs/`. A configuration change requires a new directory. The compatibility audit for three Icarus testbench issues is reported separately and never replaces primary scores.

To repeat the optional single-sample SC control after generating both sets of local answers, run these two scripts first for FP8 and then for BF16 with the corresponding server active. Both expect the local prompts in `runs/`. They do not use the stripped public archive as a response cache.

```bash
python3 analysis/direct_control.py --precision fp8
python3 analysis/score_direct.py --precision fp8
```

The restricted DSL has one implicit clock and does not cover all timing and reset conventions. Passing simulation exercises selected inputs only. It does not establish formal equivalence.
