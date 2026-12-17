# Counterexample-guided RTL repair on four suites

[Loop](../../CEGIS.md) · [Diagnosis of all 297 tasks (中文)](../../CEGIS_DIAGNOSIS.md) · [Failure analysis in Chinese](../../RTL_TO_LEAN_FAILURES.md) · [Full decisions](full.csv) · [Pilot](pilot.csv) · [Public summary](summary.json)

**Allowing ten edits gave the same functional rate as allowing three.** The high-budget loop fixed VerilogEval 069 and broke VerilogEval 106. Relative to the original iterative ChipMATE-V-9B and ChipMATE-P-9B control, the net change was zero. Unchanged submissions reuse their original grades by task and RTL digest. Only frozen replacements without a matching grade require a fresh black-box evaluation. No benchmark verdict is used to propose or select a repair.

| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original iterative V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| CEGIS, 3 edits | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| CEGIS, 5 edits | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| CEGIS, 10 edits | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |

Each row counts one final native submission per task across 156, 33, 30 and 78 tasks. The three caps use prefixes of the same trajectories. Both accepted edits occurred within two calls. With caps of 3, 5 and 10 the total number of Verilog requests was 74, 108 and 171 respectively. The last 97 calls brought no additional accepted repair in this run. This single set of trajectories cannot establish an optimal budget across models.

## What happened

- We screened all 297 original decisions against previously frozen Lean evidence. We rechecked the 31 designs with counterexamples on their original native RTL. No Python majority was required. Of the 101 baseline failures, 79 had no triggering counterexample. A lack of counterexamples includes tasks with no usable specification or no supported import.
- We reused existing independent readings and gave missing second readings up to 24,576 output tokens per request with Inkling-2-Mini. The 31 extra Lean requests completed without hitting this limit. Two tasks still had only one usable reading. Some original specifications also used equations extracted from public requirement tables. Two readings by one model can share the same error.
- The Verilog agent had 8,192 output tokens per edit. Only one of 171 edits reached the cap. Ten tasks used the full ten edits and ended with a recurring counterexample. Each of these tasks repeated at least one earlier RTL design. Repeated output and unresolved logic both matter.
- Of 31 repair trajectories, four ended with two full proofs. Two were accepted, two lost agreement with the original paired Python program, one other task had only one proved reading, ten exhausted the budget and sixteen were inconclusive. Four of the inconclusive tasks had two bounded proofs.
- The paired Python program backed the first Lean expectation on 13 tasks and the native RTL on 14. On two it returned a third value. Two visible-register transitions could not be injected into a stateful Python program. Python was an executable reference throughout. The trigger required a native discrepancy certified in Lean.
- All 31 repair trajectories were replayed from the recorded model outputs, including the exact prompts, imports, proofs, native checks and stopping decisions. We kept the original control frozen. The study is exploratory on previously evaluated benchmarks.

The earlier pilot examined eight preselected disagreements, with a three-edit cap and 4,096 tokens per edit. It improved from 65.99% to 66.33% over the same 297-task denominator with the other 289 designs unchanged. The main run changed the screen, missing readings, sampling budget and trajectories, so the difference cannot be attributed to output length alone.

## Post-hoc checks

We tested two additional decisions after the main choices were fixed. First, allow an inductive relation between different internal state encodings. Second, remove the veto when a proved repair loses sampled agreement with its paired Python program. The [four sets of decisions](sensitivity.json) were fixed before grading the extra candidates.

| Proof method and acceptance policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original proof, keep Python veto | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Original proof, remove Python veto | 81.41% | 78.79% | 40.00% | 37.18% | 65.32% |
| State relation, keep Python veto | 82.69% | 78.79% | 43.33% | 37.18% | 66.33% |
| State relation, remove Python veto | 82.05% | 78.79% | 43.33% | 38.46% | 66.33% |

All eight previously bounded obligations on the four final designs were proved by induction, using the unchanged Lean definitions. Three of the four designs passed the external tests. Retaining the veto recovered one additional ChipBench task. Removing it allowed two more successful repairs and broke two other tasks. The matching totals conceal different failures. A net change of one task is too small to claim a reliable advantage.

## Reproduction

Public records omit RTL, model text, hidden tests, full witnesses and credentials. To recompute the published results from this directory, run the following.

```sh
python3 -B scores.py --check
python3 -B diagnose.py
python3 -B sensitivity.py
python3 -B -m unittest -q test_scores test_diagnose
```

The [task annotations](diagnostics.csv) distinguish public evidence about the submitted design from the point at which verification stopped. The [reset sensitivity check](reset_probe.csv) uses only generated artifacts. To replay it with the private V+P archive, run `python3 -B results/cegis/replay_reset.py` from the experiment directory. No scores or submissions change.

The full private reproduction requires the original frozen [V+P](../lean_select/README.md) and [Lean verification](../lean_upgrade/README.md) runs, matching tools, local endpoints and a clean output directory. Use the experiment directory. The pilot uses the [previously documented commands](../../CEGIS.md), followed by the same scoring command with `--out runs/cegis`. The high-budget run uses the commands below. Its specification and repair jobs may overlap across tasks. Each repair starts only after that task's specifications have been written and pinned. The final freeze verifies every specification digest against the sealed stage manifest.

```sh
python3 -B cegis_all_specs.py
python3 -B cegis_all_run.py
python3 -B cegis_all_run.py --replay
python3 -B cegis_score.py --out runs/cegis_all --dataset "$VE_DATA"
python3 -B cegis_diagnose.py
python3 -B cegis_ablation.py
python3 -B cegis_export.py
python3 -B results/cegis/sensitivity.py --export
```

The [main verifier](../../cegis_all_run.py) never imports the grader. Functional scoring uses [cegis_score.py](../../cegis_score.py) only after all choices are locked. The [state relation search](../../cegis_diagnose.py) and [sensitivity checks](../../cegis_ablation.py) are separate from primary selection. New samples can differ even at a fixed seed.
