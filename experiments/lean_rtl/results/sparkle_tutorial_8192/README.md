# Sparkle with tutorial examples and an 8,192-token output limit

The [main README](../../../../README.md#lean-results) reports each benchmark separately. The combined functional simulation rates below weight all 297 tasks equally. **Pass@1** counts only seed 0. **Pass@5** counts each task that passes on any seed from 0 through 4. All failed attempts and timeouts stay in the evaluation.

<!-- sparkle-tutorial-results -->

| Model | Baseline pass@1 | Tutorial pass@1 | Baseline pass@5 | Tutorial pass@5 |
|---|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](goedel.csv) | 17.17% | 22.22% | 28.28% | 35.02% |
| [Pythagoras-Prover-32B BF16](pythagoras.csv) | 12.12% | 13.80% | 20.54% | 23.91% |
| [Seed-Coder-8B-Instruct BF16](seed_coder.csv) | 3.03% | 10.77% | 11.11% | 15.82% |
| [OProver-32B BF16](oprover.csv) | 4.38% | 6.06% | 7.74% | 15.49% |

<!-- sparkle-tutorial-results -->

All four models improved on both combined metrics. Goedel had the highest rates. Seed-Coder gained the most on pass@1, and OProver gained the most on pass@5. The gains varied by benchmark. For example, Goedel's VerilogEval pass@5 rose from 42.95% to 51.28%, while its ChipBench-SC pass@5 stayed at 10.00%.

## What changed

The [baseline](../sparkle/README.md) used the Sparkle guide and allowed up to 4,096 output tokens. The new prompt keeps that guide and adds [four examples](../../sparkle_tutorial.py) adapted from the Sparkle tutorials. They show bit slicing and packing, a four-operation ALU, a pipelined multiply-add and an enabled counter. All four models generated fresh responses with a limit of 8,192 output tokens. This comparison measures the two changes together. Isolating the effect of either change requires a separate run.

The evaluation uses the same [tasks and dataset revisions](../../DATA.md), BF16 checkpoints, Sparkle 0.2.2, Lean 4.36.0, expression checks, interface adapter and simulation tests. The suites contain 156 VerilogEval V2, 33 RTLLM V2, 30 self-contained ChipBench and 78 CVDP cid003 tasks. Each model gets five independent attempts per task at temperature 1.0, top-p 0.95 and top-k 20. The model's chat template receives `enable_thinking=false`. There is no repair loop, retrieval or synthesis.

Each inference request ran on one H100 with vLLM 0.19.0 and a 32,768-token context. For OProver, we assigned tasks round-robin to three replicas of the same BF16 checkpoint, keeping all five attempts for a task on the same replica. The other models used one replica each. Batch runtimes therefore cover different amounts of parallel work.

The [baseline caveats](../sparkle/README.md#what-a-pass-means) apply to both runs. In particular, three VerilogEval tests have Icarus compatibility issues and nine CVDP tests accepted constant-zero outputs. Both runs use the original tests and verdicts. ChipBench-SC strict scores, which add source-level checks, are available separately in [summary.json](summary.json).

## Did successful answers need the extra tokens?

The longest passing answer used 3,318 tokens. Of the 210 answers longer than 4,096 tokens, 126 hit the new limit, 82 failed the expression checks, one failed Lean compilation and one produced a simulation mismatch. Counting all answers longer than 4,096 tokens as failures would leave every reported pass rate unchanged. This check uses the saved answers. It cannot tell us what a fresh run with the tutorial examples and a 4,096-token limit would generate.

Across the same 5,940 attempts per run, the number of truncated answers fell from 300 to 126. Rejections by the Sparkle expression checker fell from 3,263 to 2,829, still the most common failure. Each CSV records output length in `tokens` and the original verdict in `functional`.

## Simulation checks

We repeated all 1,753 simulations that finished within the time limit and reproduced every verdict. The four timeouts outside CVDP also recurred. We checked the original durations of the 48 CVDP timeouts. All occurred on tasks that also timed out with [constant-zero outputs](../sparkle/cvdp_zero.json).

The [Icarus compatibility check](../../compat_audit.py) changed three of the 13 VerilogEval compilation failures to passes, all on `Prob097`. They were Goedel seeds 1 and 2 and Seed-Coder seed 4. The published comparison retains the original failures in both runs. On CVDP, the nine tasks that also accepted zero outputs accounted for 21.43% of Goedel's pass@5 successes, 50.00% of Pythagoras's, 0.00% of Seed-Coder's and 80.00% of OProver's.

## Verify the results

The [manifest](manifest.json) pins the model revisions, sampling parameters, tutorial source hash and 297 user prompt hashes. The model links in the table open the new sample records. Reference code, generated circuits, model responses and machine logs stay outside this archive.

From the repository root, run the following checks with Python 3.11 or later.

```bash
python3 -BS experiments/lean_rtl/results/sparkle/scores.py --check
python3 -BS experiments/lean_rtl/results/sparkle_tutorial_8192/scores.py --check
```

The second command checks the task list, the five seeds per task, the token limits and the sampling settings. It verifies that every prompt hash changed and recomputes the summary and both tutorial tables. The two archives have separate CSVs and summaries.

With [the datasets and dependencies installed](../../README.md#prepare-a-fresh-run), the following command also rebuilds both sets of prompts, verifies their hashes and checks that removing the examples reproduces each original prompt. It requires no model server.

```bash
python3 -B experiments/lean_rtl/results/sparkle_tutorial_8192/scores.py --check --check-inputs
```

See the [run instructions](../../README.md#generate-and-score) for the commands to generate new responses and the flags to reproduce the baseline inputs.
