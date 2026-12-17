# Can independent examples help Lean select a better circuit?

The [protocol](../../EXAMPLES.md) was committed before the outcome join. ChipMATE-V-9B supplied native Verilog and ChipMATE-P-9B supplied executable Python references. All conditions reuse their original outputs, feedback histories, candidate order and V+P decisions. Only the Lean verification and selection stages vary.

- **V+P** uses the original iterative choice, with up to three rounds of three pairs.
- **Original Lean** repeats the published [selection](../lean_select/README.md). On VerilogEval its two readings used Goedel-Prover-V3 and Inkling-2-Mini.
- **A** uses Inkling-2-Mini for both independent requests on every suite with the original byte-splitting demonstration. The 141 previously matched tasks reuse hash-checked replies. VerilogEval uses fresh replies.
- **B** replaces the demonstration with three independently written examples per prompt. A and B use the same model, sampling settings, seeds, 3,072-token cap, retry policy, proof machinery and switch conditions.
- **C** keeps B and adds two explicit-state readings on clocked interfaces. It uses additional inference. Each reading predicts the next internal state and all post-edge outputs. An eligible switch requires proved agreement between readings, a counterexample replayed on the native RTL with support from two frozen Python references, and a fully proved alternative. C protects fully proved incumbents.

The demonstration bank has 13 active examples, including four for explicit state. We checked for shared six-word phrases against all public requirements, reviewed related behaviors and checked the examples exhaustively in Lean against separate finite calculations. These precautions cannot establish semantic disjointness or rule out pretraining overlap.

## Functional pass rates

Each task contributes one frozen submission. Every denominator includes failures, timeouts and missing submissions. The first table uses all candidates from the original loop. The last two rows exclude VerilogEval, first for all 141 remaining tasks and then for their 109 clocked tasks.

| Suite | V+P | Original Lean | A | B | C |
|---|---:|---:|---:|---:|---:|
| VerilogEval V2 | 82.69% | 83.33% | 83.33% | 83.33% | 83.33% |
| RTLLM V2 | 78.79% | 78.79% | 78.79% | 78.79% | 78.79% |
| ChipBench-SC | 40.00% | 40.00% | 40.00% | 40.00% | 40.00% |
| CVDP | 37.18% | 37.18% | 37.18% | 37.18% | 37.18% |
| All suites | 65.99% | 66.33% | 66.33% | 66.33% | 66.33% |
| Other three suites | 47.52% | 47.52% | 47.52% | 47.52% | 47.52% |
| Clocked in other three | 37.61% | 37.61% | 37.61% | 37.61% | 37.61% |

**All three Lean conditions selected the same iterative submissions as the previous Lean run.** Each retained its one gain over V+P on VerilogEval, with no losses. Restricting selection to the first three candidates yielded **67.00%** overall and **43.97%** outside VerilogEval in every condition. These rates describe a single choice per task.

## What changed in verification?

| Suite | Arm | Specification | Agreement | Full proof | Full proof and pass | Bounded only | Changed |
|---|---|---:|---:|---:|---:|---:|---:|
| All suites | A | 44.11% | 40.40% | 25.59% | 25.25% | 0.00% | 1.01% |
| All suites | B | 45.79% | 41.08% | 25.59% | 25.25% | 0.00% | 1.01% |
| All suites | C | 49.83% | 41.75% | 28.28% | 27.95% | 0.00% | 1.01% |
| Other three suites | A | 18.44% | 14.18% | 7.80% | 7.80% | 0.00% | 1.42% |
| Other three suites | B | 21.99% | 17.73% | 9.22% | 9.22% | 0.00% | 1.42% |
| Other three suites | C | 23.40% | 17.73% | 12.77% | 12.77% | 0.00% | 1.42% |
| Clocked in other three | A | 9.17% | 7.34% | 0.00% | 0.00% | 0.00% | 1.83% |
| Clocked in other three | B | 11.93% | 9.17% | 0.00% | 0.00% | 0.00% | 1.83% |
| Clocked in other three | C | 13.76% | 9.17% | 4.59% | 4.59% | 0.00% | 1.83% |

B added 13 usable specifications and lost eight relative to A. Both had 76 selected designs with full proofs. With C, 42 of 183 clocked tasks produced at least one state specification, 27 produced two, and 20 met the agreement and initialization conditions. Fifteen selected circuits received state proofs, including one with hidden state. Seven already had a proof in B. **All eight newly certified designs were already passing V+P choices.**

Of the 42 tasks, two did not reach a candidate check. Among the other 40, the selected design had 15 state proofs, 19 unsupported imports, three inconclusive replays and three counterexamples. None of the counterexamples had two corroborating readings or a fully proved alternative. The selection stayed unchanged.

## Why more proofs did not increase functional accuracy

Only after freezing, we checked where an alternative could have improved the result. Across all four suites V+P missed 23 tasks with a passing option. The new verifier had a specification for eight and a proved passing option for one. That one was already recovered by the previous Lean run.

Outside VerilogEval, V+P failed 74 tasks. Of these, 63 had no passing option, one had an ungraded alternative and **ten had a known passing alternative**. None of the ten yielded a usable specification in A, B or C. Nine were clocked. On seven, every state request hit the token limit. On the other two every state request returned `UNSUPPORTED`. These counts describe the observed failures and do not feed back into generation.

## Separate output-limit check

Across C's 663 additional state reading requests, 567 reached the output limit. We repeated only the first request on a hash-selected subset of ten clocked tasks per suite. The protocol kept the prompt, model, seed and sampling settings fixed.

| Maximum output tokens | Reached limit | Type-checked state specification |
|---|---:|---:|
| 3,072 | 85.00% | 12.50% |
| 8,192 | 55.00% | 35.00% |

Nine additional readings type-checked and none were lost. The longer answers were excluded from the main run. This comparison measures the ability to produce a Lean expression. Its effect on functional pass rate remains unknown.

## Interpreting the evidence

A specification means that Lean accepted at least one mathematical description. Agreement means the verifier had corroborating readings or an explicit public law. A proof concerns the selected design relative to the available specification, including single readings for diagnostic coverage. Neither type checking nor a proof establishes that the specification captures the intended requirement. The proof-and-pass column uses all tasks in the group as its denominator.

C reports cumulative coverage, counting each task once. It includes B's evidence and additional state proofs. The state theorem covers all finite input traces from the same arbitrary packed starting state, with a separate initialization check when reset is declared. Four-edge reset proofs are bounded and cannot authorize a switch. The RTL importer is checked by replay on eight 16-edge traces. Its correspondence to the Verilog and behavior between sampled edges remain assumptions. Unsupported memory cells, multiple clocks and mixed reset controls limit coverage.

The verifier had access to public requirements, ports and model artifacts only. All decisions were frozen before attaching archived black-box outcomes for the same 1,097 distinct nonempty task/design pairs. The export verifies task IDs, indices, design digests, a pinned previous freeze and agreement between public and private outcomes. One ungraded compiler crash was never selected. No new official simulations or V/P generations were required. Reusing development tasks and single trajectories makes this an exploratory comparison.

## Recompute from the public archive

Run these commands in this folder with Python 3.10 or later. Keep the previous [per-design archive](../lean_select/tasks.csv) alongside it.

```sh
python3 -B scores.py --check
python3 -B diagnose.py
python3 -B opportunities.py
```

[Task outcomes](tasks.csv) and [diagnostics](diagnostics.csv) use identical task IDs. Diagnostics include choice indices, certificates, example labels and counts for the specification reading requests and retries only. They exclude separate public-law revision and proof calls. C's token counts cover only its additional readings. The [cap probe](limit.csv) is excluded from every selection. [Manifest](manifest.json) · [Summary](summary.json)
