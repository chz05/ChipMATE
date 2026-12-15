# Sparkle results

The [main table](../../../../README.md#lean-results) reports functional simulation for each benchmark. The combined rate below gives equal weight to every task. The ChipBench-SC strict column additionally enforces ChipMATE's source-level checks. A design that simulates correctly can fail these checks, for example if it omits an explicit `output wire` declaration.

<!-- sparkle-results -->

| Model | Metric | Combined | ChipBench-SC strict |
|---|---|---:|---:|
| [Goedel-Prover-V3 BF16](goedel.csv) | pass@1 | 17.17% | 3.33% |
|  | pass@5 | 28.28% | 3.33% |
| [Pythagoras-Prover-32B BF16](pythagoras.csv) | pass@1 | 12.12% | 0.00% |
|  | pass@5 | 20.54% | 0.00% |
| [Seed-Coder-8B-Instruct BF16](seed_coder.csv) | pass@1 | 3.03% | 0.00% |
|  | pass@5 | 11.11% | 0.00% |
| [OProver-32B BF16](oprover.csv) | pass@1 | 4.38% | 0.00% |
|  | pass@5 | 7.74% | 0.00% |

<!-- sparkle-results -->

## Evaluation

All four BF16 checkpoints used [Sparkle 0.2.2](https://github.com/Verilean/sparkle/tree/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5) and Lean 4.36.0. The workloads cover 156 VerilogEval V2, 33 RTLLM V2, 30 self-contained ChipBench and 78 CVDP cid003 tasks. Each model received the same user prompts, formatted with its own chat template. We requested five independent samples, seeds 0 through 4, temperature 1.0, top-p 0.95, top-k 20 and up to 4,096 output tokens. There was no model feedback or proof retrieval.

Pass@1 uses the answer with seed 0. Pass@5 uses any successful answer. Both include every task in the denominator. A generation limit, rejected expression, compilation failure, simulation mismatch, incompatible test or timeout counts as a failed attempt.

The prompt asks for a function body. If the parser rejects `def` at the start of a single fenced block, the evaluator can strip the exact signature it supplied and check the remaining body again. It never edits the logic. For Pythagoras we used the earlier native Sparkle responses and re-evaluated the affected samples with this rule. All four models use the same acceptance criteria. No CKTLean answer was translated into Sparkle.

## What a pass means

VerilogEval and RTLLM use the ChipMATE differential testbenches with 200 stimuli. ChipBench-SC uses the dataset testbenches. CVDP uses the bundled cocotb tests at default parameters and a 300-second limit. These tests cover only the behavior they exercise. Clock-edge scheduling and incomplete reset coverage can affect results.

In a [separate coverage check](cvdp_zero.json), we kept each of the 78 CVDP module interfaces and tied every output to zero. The same test runner accepted 9 designs, rejected 52 with mismatches, timed out on 13 and encountered 4 incompatible tests. A pass on one of these nine tasks offers limited evidence of correctness. We kept every task and its original benchmark verdict in the reported rates.

## Check the archive

The [manifest](manifest.json) pins model and compiler revisions, sampling settings and the hash of each user prompt. Each linked CSV records the task ID, seed, output token count, finish reason, whether the echoed header was stripped, RTL emission and both verdicts. [Summary data](summary.json) includes failure categories and counts. Raw responses, generated code, private paths and weights stay outside the archive.

Run the following from the repository root with Python 3.11 or later.

```bash
python3 -B experiments/lean_rtl/results/sparkle/scores.py --check
```

The check requires a complete set of five distinct seeds per task. It recomputes both rates and compares the results with the JSON summary and the two README tables. Use `--write` to regenerate those outputs after updating the archived records. See the [run instructions](../../README.md) for fresh inference and simulation.
