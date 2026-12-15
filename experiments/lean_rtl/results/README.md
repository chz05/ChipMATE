# Goedel-Prover-V3 on four RTL benchmarks

See also the [three-model accuracy and runtime comparison](MODELS.md).

On 297 tasks, BF16 solved six more tasks than FP8 on the first attempt and four fewer within five attempts. Both paired 95% intervals include zero. This experiment provides no clear evidence that either checkpoint has a higher overall success rate.

## Functional simulation

Each checkpoint generated five answers per task, one each for seeds 0–4. **Pass@1** counts tasks where the answer with sample ID 0 passed, regardless of completion order. **Pass@5** counts tasks where any answer with ID 0–4 passed. Both divide by the number of tasks. Each task has equal weight, including tasks with generation, compilation, interface, simulation or testbench failures.

| Suite | FP8 pass@1 | BF16 pass@1 | FP8 pass@5 | BF16 pass@5 |
|---|---:|---:|---:|---:|
| VerilogEval V2 | 29.49% | 31.41% | 51.28% | 48.08% |
| RTLLM V2 | 12.12% | 15.15% | 21.21% | 21.21% |
| ChipBench-SC | 0.00% | 3.33% | 10.00% | 10.00% |
| CVDP cid003 | 5.13% | 6.41% | 12.82% | 14.10% |
| **Total** | **18.18%** | **20.20%** | **33.67%** | **32.32%** |

Across all 1,485 samples per checkpoint, the pipeline emitted wired SystemVerilog for 603 FP8 samples and 623 BF16 samples. Of these, 268 and 279 passed functional simulation, respectively. These sample totals help diagnose the pipeline. Each run had 10 timeouts. Testbench incompatibilities affected 9 FP8 and 6 BF16 samples. The tables use the original verdicts before any separate compatibility experiments.

**Strict scoring** also applies ChipMATE's source-structure checks to eight ChipBench-SC tasks. Both checkpoints scored 0.00% on pass@1 and 3.33% on pass@5 in that suite. The other three suites have identical functional and strict scores. Across all four suites, strict pass@1 and pass@5 were 18.18% and 33.00% for FP8, versus 19.87% and 31.65% for BF16.

## Paired differences and uncertainty

On the first attempt, both checkpoints passed functional simulation on 48 tasks. FP8 alone passed 6 and BF16 alone passed 12. Within five attempts, both solved 87 tasks, FP8 alone solved 13, BF16 alone solved 9, and neither solved 188.

| BF16 minus FP8 | Difference in percentage points | Paired 95% interval |
|---|---:|---:|
| Functional pass@1 | +2.02 | −0.67 to +4.71 |
| Functional pass@5 | −1.35 | −4.38 to +1.68 |
| Strict pass@1 | +1.68 | −1.01 to +4.38 |
| Strict pass@5 | −1.35 | −4.38 to +1.68 |

The [paired analysis](bf16_all/precision_audit.json) uses 20,000 bootstrap draws with NumPy seed 20261215. Each draw resamples tasks within each suite, keeping the two checkpoints paired. The per-task difference uses only seed 0 for pass@1 and the indicator of any success across seeds 0–4 for pass@5. The bounds are the 2.5th and 97.5th percentiles. They describe sensitivity to task selection with these seeds fixed. Matching seeds can produce different sampling paths. The exact two-sided McNemar test on functional pass@5 gives p = 0.5235.

## Direct Verilog control

The separate ChipBench-SC control compares one direct Verilog answer with the CKTLean sample at seed 0 on the same task. The table shows pass@1 over 30 tasks.

| Checkpoint | CKTLean functional | Direct functional | CKTLean strict | Direct strict |
|---|---:|---:|---:|---:|
| [FP8](direct_sc/paired.csv) | 0.00% | 40.00% | 0.00% | 33.33% |
| [BF16](direct_sc_bf16/paired.csv) | 3.33% | 33.33% | 0.00% | 23.33% |

The direct route changes the language, prompt, extraction and port adapter together. It preserves declaration storage types, while the CKTLean wrapper drives output nets. The direct runs used different request concurrency (2 for FP8 and 30 for BF16). These one-sample controls cannot estimate pass@5 or isolate a compiler effect. They are excluded from the main totals.

## Protocol and limits

- The main runs used one H100 with vLLM 0.19.0. The FP8 checkpoint revision was `88630c2b` and BF16 was `a3c768ef`. The [runtime record](bf16_all/runtime.json) includes full revisions, tokenizer and template hashes, memory settings and context limits. Both runs used temperature 1.0, top-p 0.95, top-k 20, thinking disabled and a 4,096-token completion budget. Maximum observed sequence lengths were 12,138 and 10,051 tokens, below both context limits. Scheduling and memory budgets differed.
- Each answer supplied the body of a restricted CKTLean function. The adapter provided declarations, packed outputs and top-level wiring, with one implicit primary clock. Lean 4.28.0-rc1 and NL2Chip `5f068aa5` emitted SystemVerilog for testing with Icarus Verilog 11.0 and, for CVDP, cocotb 2.0.1. There was no feedback repair or synthesis. Passing simulations do not establish formal equivalence.
- VerilogEval V2 used ChipMATE's rewording at `d94087b5`. The private RTLLM list was unavailable. Applying the released testbench eligibility check to RTLLM v2.0 `41b26896` selected 33 of 50 designs. Both suites use 200 differential samples per task. Random inputs have limited wide-bus coverage, and matching unknown bits can compare equal.
- ChipBench revision `d9354fb0` contributed all 30 self-contained tasks using public testbenches. The other 15 tasks belong to different subsets. CVDP used the 78 cid003 tasks in NVIDIA's v1.1.0 non-agentic code-generation release at `5b807d94`. It used fixed parameter settings. Some tests require specific internal names.

## Recomputing the tables

The [original FP8 run](fp8_all/summary.json) and [FP8 replay](fp8_replay/summary.json) share the same answers. The replay rescored them after a change to local identifier handling. All 1,485 functional, strict and RTL-emission outcomes were unchanged. The [BF16 run](bf16_all/summary.json) used fresh answers and the same evaluator as the replay. Count the FP8 run once.

Each main directory contains `manifest.json` with settings and prompt hashes, `results.json` with one compact record per sample, `summary.json` with suite totals, `samples.csv` with explicit verdicts and `tasks.csv` with the five strict outcomes and both pass counts. Join on `suite`, `task` and `sample`. JSON uses `id` in place of `task`. Missing `strict` in a JSON record inherits `status`, and missing `rtl` means false. In the task CSV, `samples_passed` is the strict count.

The [comparison](bf16_all/comparison.csv), [per-task pairs](bf16_all/paired_tasks.csv) and [per-sample pairs](bf16_all/paired_samples.csv) use FP8 replay as `base` and BF16 as `new`. In the comparison CSV, each side's `first_passed` and `solved` counts give the pass@1 and pass@5 numerators. The `passed` count covers all five samples per task and is diagnostic only. The `first_both`, `first_gained`, `first_lost` and `first_neither` columns describe seed 0. Their unprefixed counterparts describe pass@5. Rates in CSV and summary JSON are fractions. Fields ending in `_pp` are percentage points.

The archive contains scores and provenance only. It omits prompts, responses, benchmark sources, generated designs, testbenches, diagnostic text and logs. Script hashes identify the evaluator versions used for these runs. The scores can be recomputed offline from the tables. Running the simulations again requires the original inputs and generated designs.
