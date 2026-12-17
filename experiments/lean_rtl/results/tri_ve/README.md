# VerilogEval V2 with three agents

**Functional accuracy did not improve in this run.** ChipMATE-V-9B produced the RTL. ChipMATE-P-9B generated independent executable models. Each Lean arm started from the same RTL and Python pool. Goedel-Prover-V3 used BF16. Inkling-2-Mini used its native quantized weights. The [workflow](../../TRI_AGENT.md) describes all five iterations.

Each row represents one frozen submission per task on the full 156-task suite. **Proved** means Lean accepted the exact equivalence theorem against the generated specification. **Both** is the fraction of all tasks with a proof and a passing independent simulation. Unproved submissions still count toward the functional rate. A dash indicates that the policy did not use Lean.

| Attempt | Lean model | Functional pass | Proved | Both |
|---|---|---:|---:|---:|
| First Verilog response | — | 87.82% | — | — |
| 1 · Python ranking | — | 87.82% | — | — |
| 2 · Proof selection | Goedel-Prover-V3 | 87.82% | 34.62% | 33.97% |
| 2 · Proof selection | Inkling-2-Mini | 87.82% | 42.31% | 41.03% |
| 3 · Counterexample repair | Goedel-Prover-V3 | 87.82% | 35.26% | 34.62% |
| 3 · Counterexample repair | Inkling-2-Mini | 87.82% | 42.95% | 41.67% |
| 4 · Import rewrite | Goedel-Prover-V3 | 87.82% | 36.54% | 35.90% |
| 4 · Import rewrite | Inkling-2-Mini | 87.18% | 44.87% | 42.95% |
| 5 · Python repair | Goedel-Prover-V3 | 87.82% | 36.54% | 35.90% |
| 5 · Python repair | Inkling-2-Mini | 87.18% | 44.87% | 42.95% |

## What changed

1. Python ranking changed eight submissions, gaining one pass and losing one. Each task used three V and three P responses with all nine pairings. The agent inputs were rebuilt offline from public text, ports and the permitted diagnostic history. There were 468 requests for each ChipMATE model, 214 Goedel specification requests and 178 Inkling specification requests. Of the latter two, 25 and 24 hit the 8,192-token cap.
2. Proof selection changed no submissions. Only seven tasks offered multiple distinct importable implementations. A candidate matching two whole Python traces already wins the row-count ranking against any candidate producing different outputs on those rows. Under that rule a proof can break a behavioral tie.
3. Goedel found 11 disagreements on the selected designs and Inkling found eight. The agents attributed five and one, respectively, to a specification. They abstained on the others. Each arm accepted one revised specification for an unchanged RTL. Neither arm established an RTL fault under the attribution rule.
4. Portable rewrites added two certificates for Goedel and three for Inkling. Inkling lost one previously passing task, `Prob034_dff8`. Its revision removed an explicit initial value. A separate local probe of our own two candidates observed `00` versus `xx` before the first edge and identical outputs after two successive rising edges. The theorem assumes equal starting states. The probe shows a difference the theorem excludes. We did not inspect the benchmark reference or testbench to diagnose the mismatch.
5. Each arm tried 34 proposals on 17 tasks. Goedel's arm repeated 17 designs and failed the first trace on the other 17. Inkling's repeated 18 and failed on 16. No proposal reached the second trace. These attempts provide no estimate of how effective the held-out check would be.

## Proof coverage and limits

The audit reimported and checked 127 selected proof bundles across both models, including 22 finite-sequence theorems for visible-state circuits. Goedel supplied the accepted tactic for all 57 of its final proofs. Inkling supplied 19 of 70. The deterministic solver fallback supplied 51. Both arms proved the same RTL on 55 tasks, of which 54 passed the external evaluation. One Goedel certificate and three Inkling certificates accompanied a failing submission. A specification can misinterpret the text. Conversion and binary-state assumptions can also leave behavior outside the theorem.

Import remained the largest gap. The final Goedel arm had 74 untranslated designs and the Inkling arm had 73. The experiment used one suite and one sampled pool. The one-task difference gives little evidence for ranking the models. For a conservative next run, retain the original design when only the importer fails and test startup semantics separately.

## Recompute the rates

Run `python3 -B scores.py --check` here using Python 3.10 or later. This checks the 1,560 [task and policy rows](tasks.csv) and regenerates the [summary](summary.json) in memory. The [evidence counts](evidence.json) contain model revisions, selection diagnostics and freeze digests. They came from private runs. No private responses or benchmark answers are included.

In the CSV, `g` and `i` denote Goedel and Inkling. The suffixes `select`, `repair`, `import` and `trace` refer to attempts 2 through 5. Changes compare submitted bytes with the preceding policy within the same arm. Both selection policies use `vp` as their parent. The two control rows use zero for the unused proof and specification fields. The scorer simulated 167 distinct task and RTL pairs once each. No waveform workaround or simulator timeout occurred.
