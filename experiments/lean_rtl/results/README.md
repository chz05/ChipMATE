# Goedel-Prover-V3 on four RTL benchmarks

See also the [three-model accuracy and runtime comparison](MODELS.md).

On 297 tasks, BF16 produced 11 more passing samples than FP8 but solved four fewer tasks in five attempts. Both paired 95% intervals include zero. This experiment provides no clear evidence that either checkpoint has a higher overall success rate.

## Functional simulation

Each checkpoint generated five answers per task, one each for seeds 0–4. The numerator for pass@1 counts passing samples. The numerator for pass@5 counts tasks with at least one passing sample. Totals give each task equal weight. All generation, compilation, interface, simulation and testbench failures stay in the denominators.

| Suite | FP8 pass@1 | BF16 pass@1 | FP8 pass@5 | BF16 pass@5 |
|---|---:|---:|---:|---:|
| VerilogEval V2 | 230/780 (29.49%) | 239/780 (30.64%) | 80/156 (51.28%) | 75/156 (48.08%) |
| RTLLM V2 | 16/165 (9.70%) | 17/165 (10.30%) | 7/33 (21.21%) | 7/33 (21.21%) |
| ChipBench-SC | 5/150 (3.33%) | 6/150 (4.00%) | 3/30 (10.00%) | 3/30 (10.00%) |
| CVDP cid003 | 17/390 (4.36%) | 17/390 (4.36%) | 10/78 (12.82%) | 11/78 (14.10%) |
| **Total** | **268/1,485 (18.05%)** | **279/1,485 (18.79%)** | **100/297 (33.67%)** | **96/297 (32.32%)** |

The pipeline emitted wired SystemVerilog for 603 FP8 samples and 623 BF16 samples. Each run had 10 timeouts. Testbench incompatibilities affected 9 FP8 and 6 BF16 samples. These are the original scores, before any separate compatibility experiments.

**Strict scoring** also applies ChipMATE's source-structure checks to eight ChipBench-SC tasks. FP8 passed 2/150 samples and 1/30 tasks under these checks. BF16 passed 1/150 samples and 1/30 tasks. The strict totals were 265/1,485 (17.85%) and 98/297 (33.00%) for FP8, versus 274/1,485 (18.45%) and 94/297 (31.65%) for BF16.

## Paired differences and uncertainty

Both checkpoints solved 87 tasks, only FP8 solved 13, only BF16 solved 9, and neither solved 188. On the shared 87 tasks, BF16 passed 269 samples versus 255 for FP8. The two checkpoints thus differ in repeat successes as well as coverage.

| BF16 minus FP8 | Difference in percentage points | Paired 95% interval |
|---|---:|---:|
| Functional pass@1 | +0.74 | −0.47 to +2.02 |
| Functional pass@5 | −1.35 | −4.38 to +1.68 |

The [paired analysis](bf16_all/precision_audit.json) uses 20,000 bootstrap draws with NumPy seed 20261215. Each draw resamples tasks within each suite, keeping both checkpoints and all five seeds together. The bounds are the 2.5th and 97.5th percentiles. They describe sensitivity to task selection with these seeds fixed. Matching seeds can produce different sampling paths. The exact two-sided McNemar test on task coverage gives p = 0.5235.

## Direct Verilog control

The separate ChipBench-SC control compares one direct Verilog answer with the CKTLean sample at seed 0 on the same task. The table shows tasks passed out of 30.

| Checkpoint | CKTLean functional | Direct functional | CKTLean strict | Direct strict |
|---|---:|---:|---:|---:|
| [FP8](direct_sc/paired.csv) | 0 | 12 | 0 | 10 |
| [BF16](direct_sc_bf16/paired.csv) | 1 | 10 | 0 | 7 |

The direct route changes the language, prompt, extraction and port adapter together. It preserves declaration storage types, while the CKTLean wrapper drives output nets. The direct runs used different request concurrency (2 for FP8 and 30 for BF16). These one-sample controls cannot estimate pass@5 or isolate a compiler effect. They are excluded from the main totals.

## Protocol and limits

- The main runs used one H100 with vLLM 0.19.0. The FP8 checkpoint revision was `88630c2b` and BF16 was `a3c768ef`. The [runtime record](bf16_all/runtime.json) includes full revisions, tokenizer and template hashes, memory settings and context limits. Both runs used temperature 1.0, top-p 0.95, top-k 20, thinking disabled and a 4,096-token completion budget. Maximum observed sequence lengths were 12,138 and 10,051 tokens, below both context limits. Scheduling and memory budgets differed.
- Each answer supplied the body of a restricted CKTLean function. The adapter provided declarations, packed outputs and top-level wiring, with one implicit primary clock. Lean 4.28.0-rc1 and NL2Chip `5f068aa5` emitted SystemVerilog for testing with Icarus Verilog 11.0 and, for CVDP, cocotb 2.0.1. There was no feedback repair or synthesis. Passing simulations do not establish formal equivalence.
- VerilogEval V2 used ChipMATE's rewording at `d94087b5`. The private RTLLM list was unavailable. Applying the released testbench eligibility check to RTLLM v2.0 `41b26896` selected 33 of 50 designs. Both suites use 200 differential samples per task. Random inputs have limited wide-bus coverage, and matching unknown bits can compare equal.
- ChipBench revision `d9354fb0` contributed all 30 self-contained tasks using public testbenches. The other 15 tasks belong to different subsets. CVDP used the 78 cid003 tasks in NVIDIA's v1.1.0 non-agentic code-generation release at `5b807d94`. It used fixed parameter settings. Some tests require specific internal names.

## Recomputing the tables

The [original FP8 run](fp8_all/summary.json) and [FP8 replay](fp8_replay/summary.json) share the same answers. The replay rescored them after a change to local identifier handling. All 1,485 functional, strict and RTL-emission outcomes were unchanged. The [BF16 run](bf16_all/summary.json) used fresh answers and the same evaluator as the replay. Count the FP8 run once.

Each main directory contains `manifest.json` with settings and prompt hashes, `results.json` with one compact record per sample, `summary.json` with suite totals, `samples.csv` with explicit verdicts and `tasks.csv` with the five strict outcomes and both pass counts. Join on `suite`, `task` and `sample`. JSON uses `id` in place of `task`. Missing `strict` in a JSON record inherits `status`, and missing `rtl` means false. In the task CSV, `samples_passed` is the strict count.

The [comparison](bf16_all/comparison.csv), [per-task pairs](bf16_all/paired_tasks.csv) and [per-sample pairs](bf16_all/paired_samples.csv) use FP8 replay as `base` and BF16 as `new`. Rates in CSV and summary JSON are fractions. Fields ending in `_pp` are percentage points.

The archive contains scores and provenance only. It omits prompts, responses, benchmark sources, generated designs, testbenches, diagnostic text and logs. Script hashes identify the evaluator versions used for these runs. The scores can be recomputed offline from the tables. Running the simulations again requires the original inputs and generated designs.
