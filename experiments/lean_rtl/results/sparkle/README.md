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

All four BF16 checkpoints used [Sparkle 0.2.2](https://github.com/Verilean/sparkle/tree/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5) and Lean 4.36.0. The workloads cover 156 VerilogEval V2, 33 RTLLM V2, 30 self-contained ChipBench and 78 CVDP cid003 tasks. Each model received the same user prompts, formatted with its own chat template. Every request set `enable_thinking=false` to disable thinking mode on templates that support it. We requested five independent samples per task with seeds 0 through 4, temperature 1.0, top-p 0.95, top-k 20 and up to 4,096 output tokens. There was no model feedback or proof retrieval.

Pass@1 uses the answer with seed 0. Pass@5 uses any successful answer. Both include every task in the denominator. A generation limit, rejected expression, compilation failure, simulation mismatch, incompatible test or timeout counts as a failed attempt.

The prompt asks for a function body. If the parser rejects `def` at the start of a single fenced block, the evaluator can strip the exact signature it supplied and check the remaining body again. It never edits the logic. For Pythagoras we used the earlier native Sparkle responses and re-evaluated the affected samples with this rule. All four models use the same acceptance criteria. No CKTLean answer was translated into Sparkle.

## What a pass means

VerilogEval and RTLLM use the ChipMATE differential testbenches with 200 stimuli. ChipBench-SC uses the dataset testbenches. CVDP uses the bundled cocotb tests at default parameters and a 300-second limit. These tests cover only the behavior they exercise. Clock-edge scheduling and incomplete reset coverage can affect results.

We repeated all 1,168 simulations that finished within the time limit and reproduced every verdict. All five timeouts outside CVDP also recurred. We checked the 41 CVDP timeout records against their original durations. Each occurred on a task that also timed out in the constant-zero check below.

### VerilogEval V2 compatibility

Icarus Verilog 11.0 failed to compile three tests even with the reference design as the candidate. On `Prob097`, the testbench loop counter `i` conflicts with an input of the same name. On `Prob151` and `Prob156`, the reference designs use unsupported enum casts. Six generated designs reached these tests. All six retain their original `compile_fail` verdicts in the main results.

The [compatibility check](../../compat_audit.py) renamed the loop counter and used equivalent four-bit state constants in the two references. All three reference controls passed. Goedel's `Prob097` designs for seeds 1 and 2 passed, and the other four designs produced mismatches. With these changes, Goedel's VerilogEval pass@5 would rise from 42.95% to 43.59% and its combined pass@5 from 28.28% to 28.62%. Every pass@1 and the other models' pass@5 stayed the same.

### CVDP coverage

In a [separate coverage check](cvdp_zero.json), we kept each of the 78 CVDP module interfaces and tied every output to zero. The same test runner accepted 9 designs, rejected 52 with mismatches, timed out on 13 and encountered 4 incompatible tests. A pass on one of those nine tasks offers limited evidence of correctness. The main results include all 78 tasks.

The overlap column gives the share of each model's CVDP pass@5 successes on those nine tasks. The last two columns show what happens when we exclude the same nine tasks for every model and score the remaining 69.

| Model | Overlap with constant-zero passes | Remaining pass@1 | Remaining pass@5 |
|---|---:|---:|---:|
| Goedel-Prover-V3 | 30.00% | 2.90% | 10.14% |
| Pythagoras-Prover-32B | 66.67% | 2.90% | 4.35% |
| Seed-Coder-8B-Instruct | 100.00% | 0.00% | 0.00% |
| OProver-32B | 50.00% | 0.00% | 1.45% |

### Sensitivity to the first seed

Using seed 0 for pass@1 makes close rankings sensitive to that draw. Across all 297 tasks, OProver scored 4.38% and Seed-Coder scored 3.03% on seed 0. Averaging the single-attempt rates for seeds 0–4 reverses their order, with OProver at 2.56% and Seed-Coder at 4.11%. The published pass@1 always uses seed 0.

## Check the archive

The [manifest](manifest.json) pins model and compiler revisions, sampling settings and the hash of each user prompt. Each linked CSV records the task ID, seed, output token count, finish reason, whether the echoed header was stripped, RTL emission and both verdicts. [Summary data](summary.json) includes failure categories and counts. Raw responses, generated code, private paths and weights stay outside the archive.

Run the following from the repository root with Python 3.11 or later.

```bash
python3 -B experiments/lean_rtl/results/sparkle/scores.py --check
```

The check requires a complete set of five distinct seeds per task. It recomputes both rates and compares the results with the JSON summary and the two tables marked `sparkle-results`. Use `--write` to regenerate those outputs after updating the archived records. The coverage and seed checks above use the linked CSVs and `cvdp_zero.json`. Repeating the Icarus compatibility check requires the generated RTL in a private run directory. See the [run instructions](../../README.md) for fresh inference and simulation.
