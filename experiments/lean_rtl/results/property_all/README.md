# Mathematical specifications and independent Lean checks

Each BF16 model handles both roles in separate requests. The designer translates a hardware description into a mathematical specification and builds a Sparkle Lean circuit. The verifier independently predicts outputs for concrete inputs from the original public question. Lean executes the candidate on those inputs. Only the offline ChipMATE benchmark determines the reported functional outcome.

[Workflow diagram](../../docs/math_spec_agent.png) · [Task records](tasks.json) · [Summary by suite](summary.json) · [Model revisions and hashes](manifest.json)

## Functional pass rates

<!-- property-all-results -->

| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 | 47.44% | 24.24% | 16.67% | 12.82% | 32.66% |
| Pythagoras-Prover-32B | 28.21% | 3.03% | 3.33% | 8.97% | 17.85% |
| Seed-Coder-8B-Instruct | 18.59% | 0.00% | 3.33% | 3.85% | 11.11% |
| OProver-32B | 18.59% | 3.03% | 3.33% | 3.85% | 11.45% |

<!-- property-all-results -->

Each task has one trajectory and at most one final submission. All 156 VerilogEval V2, 33 RTLLM V2, 30 ChipBench self-contained and 78 CVDP cid003 tasks count, including timeouts and failed builds. Combined rates weight the 297 tasks equally. No task received five independent answers to choose from. The [24-task pilot](../property_pilot/README.md) is a separate experiment. All model responses here were generated afresh. The 24 tasks used to develop the method remain in VerilogEval, so the full suite is not a held-out set.

## What changed after checking

<!-- property-all-repair -->

| BF16 model | First build | Final selection | Gained | Lost |
|---|---:|---:|---:|---:|
| Goedel-Prover-V3 | 29.97% | 32.66% | 2.69% | 0.00% |
| Pythagoras-Prover-32B | 17.85% | 17.85% | 0.67% | 0.67% |
| Seed-Coder-8B-Instruct | 10.44% | 11.11% | 0.67% | 0.00% |
| OProver-32B | 11.45% | 11.45% | 0.00% | 0.00% |

<!-- property-all-repair -->

The first-build and final-selection columns use the **same initial circuit** whenever one exists. Gained and lost show the share of all tasks that changed from fail to pass and from pass to fail, respectively. These paired results isolate the effect of accepting a repair. Comparing with the [previous review agent](../agent_review/README.md) also changes the input format, retry allocation and sampled responses. This experiment alone cannot establish the effect of the mathematical rewrite.

The [call budget experiment](../property_budget/README.md) reuses these trajectories and continues the three earlier finishers under larger limits. It is separate from the results above.

## Which steps succeeded

<!-- property-all-coverage -->

| BF16 model | Used rewrite | Usable checks | Built RTL | Attempted repair | Accepted repair |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 | 97.31% | 84.85% | 78.45% | 48.15% | 5.05% |
| Pythagoras-Prover-32B | 53.54% | 91.92% | 57.91% | 41.08% | 2.69% |
| Seed-Coder-8B-Instruct | 84.51% | 63.30% | 29.63% | 16.84% | 0.67% |
| OProver-32B | 8.42% | 63.97% | 35.69% | 15.49% | 1.01% |

<!-- property-all-coverage -->

All percentages use 297 tasks per model. A rewrite counts when it passes format validation and reaches the designer. Usable checks require at least three distinct input histories with specified outputs. Neither test proves that the model interpreted the task correctly. A built circuit passed the compiler, interface and elaboration checks. An accepted repair is a replacement that passed all fixed Lean checks. A repair request can also end in KEEP or a failed build.

<details>
<summary>Rewrite and check coverage by benchmark</summary>

<!-- property-all-by-suite -->

| BF16 model | Stage | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 |
|---|---|---:|---:|---:|---:|
| Goedel-Prover-V3 | Used rewrite | 99.36% | 96.97% | 100.00% | 92.31% |
|  | Usable checks | 85.26% | 84.85% | 93.33% | 80.77% |
| Pythagoras-Prover-32B | Used rewrite | 66.67% | 60.61% | 56.67% | 23.08% |
|  | Usable checks | 92.31% | 93.94% | 96.67% | 88.46% |
| Seed-Coder-8B-Instruct | Used rewrite | 88.46% | 90.91% | 90.00% | 71.79% |
|  | Usable checks | 67.95% | 54.55% | 60.00% | 58.97% |
| OProver-32B | Used rewrite | 10.90% | 6.06% | 16.67% | 1.28% |
|  | Usable checks | 73.08% | 66.67% | 70.00% | 42.31% |

<!-- property-all-by-suite -->

</details>

A combinational task with fewer than three possible inputs cannot meet the minimum of three distinct checks. For those tasks the first build is retained. The rewrite parser requires four strings and rejects objects nested under an output field, even when a human could interpret them.

## Selection rule

1. **Public inputs.** A separate preparation process extracts only the public question and module declaration. Some declarations come from reference headers. The runner reconstructs all 297 baseline prompts and checks their digests against the [tutorial manifest](../sparkle_tutorial_8192/manifest.json). No reference body, testbench, benchmark verdict or simulator trace from the benchmark enters a model prompt.
2. **Independent checks.** The verifier receives the original public question and typed ports, with no proposed circuit or rewritten text. It gets one retry for malformed or truncated output. The runner interprets columns in the declared order and checks row lengths, widths, known values and conflicts, then freezes the resulting cases per task. It never rewrites the expectations to accommodate a candidate.
3. **Mathematical specification.** A separate request describes timing, state changes, output relations and unknowns. The designer sees those four fields, the ports, the Sparkle guide and four tutorial examples. A malformed or truncated rewrite falls back to the public question with the pilot's target-language cleanup. This cleanup only removes recognized Verilog output instructions.
4. **First build.** The designer has up to three attempts, with diagnostics after a failed build. The runner checks the restricted Lean body, compiles with Sparkle 0.2.2 on Lean 4.36.0, matches the interface, and runs Icarus elaboration on temporary RTL. It keeps the first successful build. Three failed builds end the task with no submission.
5. **Feedback.** Lean evaluates the circuit on the frozen checks. An observed mismatch permits up to four additional designer requests. Feedback includes at most two failing prefixes with observed and predicted values. Each successful rebuild must satisfy all the original checks. A failed rebuild consumes an attempt. No synthesis, area or power feedback is used.
6. **Fallback.** Select the first circuit that satisfies every check. If assertions are missing, evaluation is inconclusive, the designer replies KEEP, or no repair qualifies, select the first build. Freeze every selection across all four models before loading evaluation records for simulation. The scorer also evaluates the first build as a paired control. No benchmark result changes a selection.

The designer and verifier share weights and may share mistakes. The checks sample a finite set of behaviors. The verifier requests a JSON table of unsigned values. Combinational checks allow 3–12 rows. Clocked checks allow one sequence of 3–19 rising edges and skip unspecified outputs. Each edge consumes that row's inputs. To observe the output immediately afterwards, Lean replays the prefix and holds the last stimulus through the observation. This covers direct input-to-output paths as well as registered outputs. The single implicit clock cannot capture arbitrary multi-clock interactions, asynchronous events between edges or four-state behavior.

## Benchmark conventions

ChipBench-SC uses the pinned self-contained subset and functional verdicts. Its source-structure checks do not affect this table. VerilogEval and RTLLM retain ChipMATE's differential tests. VerilogEval Prob097, Prob151 and Prob156 have known Icarus compatibility issues. CVDP uses the supplied tests with default parameters and a 300-second simulation timeout. Some tests depend on internal signal names, and some accept constant outputs. The [tutorial results](../sparkle_tutorial_8192/README.md) document these limitations. No test was removed or patched to improve a score.

## Run checks

The four services recorded 7,012 completion requests, one per saved response. With the model endpoint disabled, the [independent replay](../../property_all_audit.py) reconstructed all 1,188 trajectories, matching every prompt and all four frozen selection digests. A separate Icarus run reproduced the outcomes for all 382 distinct VerilogEval designs. It confirmed the same seven compile failures across Prob097, Prob151 and Prob156 and a timeout on Goedel's Prob133. No trajectory had a failed standalone Icarus elaboration or a Lean compile timeout. The CVDP environment used cocotb 2.0.1 and pytest 9.2.0.

The verifier's expectations can be wrong. Of Goedel's 71 selected designs that satisfied the checks, 54 also passed the benchmark. The first-build fallback kept another 43 benchmark passes. A successful check therefore has a different meaning from a functionally correct submission. OProver frequently returned nested objects or prose outside the requested four strings. Its low rewrite coverage means the measured rate includes many designs generated from the cleaned public question.

## Reproduction

Recompute both published tables and the diagnostic rates from the archived task metadata without a GPU, starting in `experiments/lean_rtl`.

```sh
python3 -BS results/property_all/scores.py --check
python3 -BS results/property_all/test_scores.py
```

For new runs, follow the [environment and model setup](../../README.md#prepare-a-fresh-run). Use a writable temporary directory with room for simulator logs. Run `lake build Sparkle.Core.Signal:dynlib` in the pinned Sparkle checkout to build its shared libraries. Each model uses a single H100 80 GB with vLLM 0.19.0 in BF16, 32,768 context tokens and at most 40 active sequences. The settings match the tutorial run, with temperature 1.0, top-p 0.95, top-k 20, thinking disabled and an 8,192-token output limit. Requests have one user message and no tools. Seed-Coder's chat template adds its default system message. Scheduling can affect reproducibility even with fixed seeds.

```sh
python3 -B -m unittest test_property_all test_property_all_score test_property_pilot test_property_lean test_spec_variants test_property_audit
python3 -B property_all.py prepare
```

For each of `goedel`, `pythagoras`, `seed_coder` and `oprover`, start the [corresponding service](../../README.md#serve-one-bf16-checkpoint) and set the matching client environment. Run each model in a separate process. The two roles share a ten-call ceiling. Assertion seeds are 7–8, the rewrite seed is 9, initial designs use 0–2 and repairs use 3–6.

```sh
python3 -B property_all.py generate "$model" --workers 56
python3 -B property_all_audit.py "$model" --workers 20
```

The audit reconstructs each request and build in a temporary directory with the model API disabled. It requires byte-identical prompts and an identical final selection digest. After all four freezes, run the scorer once. Scoring checks the identity of each task, the saved model responses, the selection rule and the RTL hashes. It checkpoints each distinct design for resumption.

```sh
python3 -B property_all_score.py --workers 32
python3 -B property_all_vev2.py
python3 -BS results/property_all/export.py --check
```

The last command compares the original private run with the published archive. For a new experiment use a separate run directory via `--out` and a separate archive location. The exporter refuses to overwrite different published results. Private prompts, responses, source code and test data stay out of the results archive.
