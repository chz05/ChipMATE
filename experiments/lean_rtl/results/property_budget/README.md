# How many model calls help?

All rates use one selected circuit per question and all 297 tasks per model. The [main experiment](../property_all/README.md) is unchanged. We evaluate what would have been submitted if generation had stopped earlier. The scorer cannot choose between candidates using benchmark outcomes.

One or two calls produce the verification table. One more translates the specification. A build attempt includes generating the Lean body with the model. A repair call after a failed Lean check may produce another candidate, a failed build or a KEEP response. Lean compilation, simulation and deterministic checks cost no model calls.

The [selection rule](DECISION.md) was fixed in [commit 48cad07](https://github.com/chz05/ChipMATE/commit/48cad07) before benchmark scoring. The [recommendation data](recommendation.json) include actual calls, paired gains and losses, and the number of tasks that still use each successive call.

## Main findings

The extended policy improved on the original mathematical-specification agent for all three tested models. Only Goedel exceeded the tutorial run's pass@5 overall. Even for Goedel the margin was two tasks, or 0.67 percentage points. The earlier agent baselines each submit one design. Pass@5 uses the benchmark to accept any of five independent designs. The extended policy can spend up to twenty calls on a single submission. These comparisons use the same tasks but different inference and selection budgets.

| BF16 model | Agent A | Spec review | Original math agent | Tutorial pass@5 | Extended math agent |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 | 28.28% | 30.30% | 32.66% | 35.02% | **35.69%** |
| Pythagoras-Prover-32B | 18.86% | 21.21% | 17.85% | **23.91%** | 21.55% |
| Seed-Coder-8B-Instruct | 14.14% | 14.48% | 11.11% | **15.82%** | 13.80% |
| OProver-32B | 13.13% | **16.84%** | 11.45% | 15.49% | — |

[Agent A](../agent_a/README.md) · [Specification review](../agent_review/README.md) · [Sparkle tutorial pass@5](../sparkle_tutorial_8192/README.md)

### Extended functional rates

| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 | 50.00% | 24.24% | 16.67% | 19.23% | 35.69% |
| Pythagoras-Prover-32B | 32.69% | 9.09% | 3.33% | 11.54% | 21.55% |
| Seed-Coder-8B-Instruct | 23.08% | 3.03% | 3.33% | 3.85% | 13.80% |

Goedel's extended policy exceeded its tutorial pass@5 on RTLLM, ChipBench-SC and CVDP, while VerilogEval remained below 51.28%. Results here refer to these BF16 models on the Sparkle path. The paper's direct-Verilog experiments use different methods.

### Choosing a budget

- **Single total cap.** The extended policy reached the same observed rates as twenty calls by eleven calls for Goedel and Pythagoras, and thirteen for Seed-Coder. Thirteen calls averaged 9.80 actual requests across the three models. Later attempts still consumed resources, but only two of the 891 trajectories reached call twenty.
- **Prioritize the first build.** The predefined cost rule selects up to eight build attempts and four subsequent repairs, plus up to three preprocessing calls. This uses 8.29 calls per task on average and achieves 22.78% across the three models. The observed peak of 23.68% is attainable with eight builds and seven repairs, averaging 9.45 calls. The rule considers stage limits separately, so these are different policies from simply cutting off all trajectories at fifteen or eighteen.
- **Keep the existing total budget.** With ten calls, relaxing the initial three-build limit improves the aggregate rate from 20.54% to 23.12%. Increasing this flexible cap from ten to twenty adds 0.56 percentage points. The two ten-call policies use 6.00 and 8.61 actual calls per task on average, respectively.

Across the 297 matched questions per model, the extension gained nine passes for Goedel, eleven for Pythagoras and eight for Seed-Coder, with no losses against the original mathematical agent. Two-sided exact McNemar p-values are 0.0039, 0.0010 and 0.0078, respectively, for these within-model comparisons. These tests do not compare against pass@5. Both the selection rule and the apparent plateaus need validation on new tasks.

## Original policy

Up to three build attempts and four subsequent repair calls. With a lower total cap a task can run out of calls before its first build. If a circuit is available, a prefix uses the first build until a candidate passes every frozen check. All four models use the same original trajectories for these comparisons.

<!-- property-budget-original -->

| Call cap | Goedel-Prover-V3 | Pythagoras-Prover-32B | Seed-Coder-8B-Instruct | OProver-32B |
|---:|---:|---:|---:|---:|
| 3 | 9.43% | 10.77% | 6.06% | 2.36% |
| 4 | 24.92% | 15.49% | 9.76% | 7.74% |
| 5 | 29.63% | 17.85% | 10.77% | 10.44% |
| 6 | 31.31% | 17.51% | 11.11% | 11.45% |
| 7 | 31.99% | 17.85% | 11.11% | 11.45% |
| 8 | 32.66% | 17.85% | 11.11% | 11.45% |
| 9 | 32.66% | 17.85% | 11.11% | 11.45% |
| 10 | 32.66% | 17.85% | 11.11% | 11.45% |

<!-- property-budget-original -->

## Extended policy

We retained every initial response and continued only tasks that exhausted their build or repair allowance. The extension allows up to eight attempts to obtain the first build and up to nine repair calls. Tasks with no assertions, an inconclusive check, a successful check or KEEP still stop as soon as the original rules require. Successful and failed attempts both consume calls. The verifier, mathematical rewrite, feedback, compiler, temperature, model revisions and 8,192-token generation limit are unchanged.

The extension covers Goedel, Pythagoras and Seed-Coder, the three models with frozen main runs when the extension started. OProver was still generating its original trajectories. The two tables share the original responses, but the extended policy can spend a fourth attempt on a failed build even under a total cap of ten. Compare two rows within the extended table to isolate the total call cap. Compare the two ten-call rows to see the effect of reallocating calls.

<!-- property-budget-extended -->

| Call cap | Goedel-Prover-V3 | Pythagoras-Prover-32B | Seed-Coder-8B-Instruct |
|---:|---:|---:|---:|
| 3 | 9.43% | 10.77% | 6.06% |
| 4 | 24.92% | 15.49% | 9.76% |
| 5 | 29.63% | 17.85% | 10.77% |
| 6 | 31.31% | 17.51% | 11.45% |
| 7 | 32.32% | 18.86% | 11.78% |
| 8 | 33.33% | 19.87% | 12.12% |
| 9 | 34.01% | 20.54% | 12.46% |
| 10 | 35.02% | 21.21% | 13.13% |
| 11 | 35.69% | 21.55% | 13.13% |
| 12 | 35.69% | 21.55% | 13.47% |
| 13 | 35.69% | 21.55% | 13.80% |
| 14 | 35.69% | 21.55% | 13.80% |
| 15 | 35.69% | 21.55% | 13.80% |
| 16 | 35.69% | 21.55% | 13.80% |
| 17 | 35.69% | 21.55% | 13.80% |
| 18 | 35.69% | 21.55% | 13.80% |
| 19 | 35.69% | 21.55% | 13.80% |
| 20 | 35.69% | 21.55% | 13.80% |

<!-- property-budget-extended -->

## Which calls helped?

This comparison limits each stage separately. Max calls includes the maximum three preprocessing requests. With a zero repair allowance a task submits the first build. The two rows with a maximum of 15 calls allocate the same extra five calls to different stages. The effect of one extra call can be negative if a repair passes incorrect checks and replaces a correct initial build.

<!-- property-budget-stages -->

| Build cap | Repair cap | Max calls | Goedel-Prover-V3 | Pythagoras-Prover-32B | Seed-Coder-8B-Instruct |
|---:|---:|---:|---:|---:|---:|
| 3 | 0 | 6 | 29.97% | 17.85% | 10.44% |
| 3 | 4 | 10 | 32.66% | 17.85% | 11.11% |
| 3 | 9 | 15 | 33.33% | 18.52% | 12.46% |
| 8 | 0 | 11 | 32.32% | 20.88% | 11.78% |
| 8 | 4 | 15 | 35.02% | 20.88% | 12.46% |
| 8 | 9 | 20 | 35.69% | 21.55% | 13.80% |

<!-- property-budget-stages -->

[Per-task continuation records](tasks.json) · [Budget curves and actual cost](summary.json) · [Build and repair limits](allocation.json) · [Run and source digests](manifest.json)

Each cap is a prefix of one sampled trajectory per task. Adjacent points are highly correlated. The curves measure early stopping on these tasks and cannot predict the benefit of a different prompt, a restart, a second verifier or a new random seed. The 24 pilot questions also appear in VerilogEval. Treat any choice of budget based on this analysis as exploratory.

## Run checks

We matched all 3,717 added response files to successful requests at the serving endpoints. Offline replay reproduced all three extension digests before scoring. The scorer simulated 108 new designs, reusing unchanged verdicts from the original runs. Four additional CVDP submissions timed out. All 51 new VerilogEval designs reproduced their verdicts in a separate Icarus run, including two compile failures on the known incompatible tasks.

## Reproduction

From `experiments/lean_rtl`, recompute all tables from the published metadata without a model or simulator.

```sh
python3 -BS results/property_budget/scores.py --check
python3 -BS results/property_budget/allocation.py
python3 -BS results/property_budget/recommend.py
python3 -BS results/property_budget/test_scores.py
```

For a new run, follow the [main protocol](../property_all/README.md#reproduction). Complete and freeze the main trajectories of each model before extending it. Generate the continuations before starting any benchmark scoring. For each of `goedel`, `pythagoras` and `seed_coder` use the corresponding BF16 endpoint.

```sh
python3 -B property_budget.py generate "$model" --workers 56
python3 -B property_budget.py replay "$model" --workers 20
```

Extra build seeds are 10–14. The first four repair seeds are 3–6 even when the first build required extra calls. Extra repair seeds are 15–19. The call order follows execution order rather than numeric seed order.

After freezing all runs, score and export the original trial first. The extension scorer verifies those records, reuses all identical design verdicts, and runs the same benchmark functions only for new first and selected candidates. Use a fresh archive location for independent results.

```sh
python3 -B property_budget_score.py --workers 32
python3 -B property_budget_score.py --check
```
