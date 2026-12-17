# Can Lean improve frozen Verilog and Python selections?

**The stronger baseline tied at 67.00%.** Adding Lean to the repository's existing three-round loop moved 65.99% to 66.33%. All of that difference came from one VerilogEval task. Neither comparison changed the rate on RTLLM, ChipBench-SC or CVDP.

[Protocol and flow](../../LOOP.md) · [Individual decisions](tasks.csv) · [Specification diagnostics](details.csv) · [Counts](summary.json) · [Run identities](manifest.json)

ChipMATE-V-9B produces RTL. ChipMATE-P-9B supplies executable reference predictions. New Lean calls use Inkling-2-Mini. VerilogEval reuses earlier, independently generated readings by Inkling and Goedel-Prover-V3. On the other suites two prompts to Inkling produce separate readings. These can share mistakes. Lean checks a fixed mathematical claim on the imported circuit. The Python source, Verilog source, agent prompts and the baseline's stopping rule remain unchanged. The verifier never requests a new candidate or feeds a message back to either generator.

## Paired functional rates

Each cell divides by every task in that suite. Each policy submits one design. A timeout or no submission contributes zero. The first comparison uses three candidates scored against three Python programs. The second uses the original trajectory of up to three rounds of three pairs, including early stops. Only differences within a row measure adding Lean.

| Candidates | Suite | V+P | V+P with Lean | Any passing candidate | Full proof | Proof and pass |
|---|---|---:|---:|---:|---:|---:|
| First three | VerilogEval V2 | 87.82% | 87.82% | 91.03% | 37.18% | 36.54% |
| First three | RTLLM V2 | 78.79% | 78.79% | 78.79% | 9.09% | 9.09% |
| First three | ChipBench-SC | 40.00% | 40.00% | 56.67% | 6.67% | 6.67% |
| First three | CVDP | 30.77% | 30.77% | 34.62% | 7.69% | 7.69% |
| First three | Other three suites | 43.97% | 43.97% | 49.65% | 7.80% | 7.80% |
| First three | All suites | 67.00% | 67.00% | 71.38% | 23.23% | 22.90% |
| Native pool | VerilogEval V2 | 82.69% | 83.33% | 91.03% | 36.54% | 35.90% |
| Native pool | RTLLM V2 | 78.79% | 78.79% | 81.82% | 9.09% | 9.09% |
| Native pool | ChipBench-SC | 40.00% | 40.00% | 56.67% | 6.67% | 6.67% |
| Native pool | CVDP | 37.18% | 37.18% | 42.31% | 7.69% | 7.69% |
| Native pool | Other three suites | 47.52% | 47.52% | 54.61% | 7.80% | 7.80% |
| Native pool | All suites | 65.99% | 66.33% | 73.74% | 22.90% | 22.56% |

**Any passing candidate** gives the fraction of tasks with a recorded pass somewhere in that pool. This retrospective diagnostic is unavailable to the selector. **Full proof** means a Lean theorem for the selected design against the formalized binary function or step, including single readings used only for diagnosis. **Proof and pass** requires that same design to pass the independent benchmark. Partial port, reset and finite waveform checks are excluded. An unproved baseline still goes to evaluation.

## Why the gain is small

- **Candidate availability.** On the 141 tasks outside VerilogEval, the three-round control failed 74. For 63, no design in its entire pool passed. One more task has an ungraded alternative. Selection alone can recover at most the ten confirmed opportunities plus that uncertain task. For the first three candidates, the corresponding partition is 70 with no recorded success and all candidates graded, one uncertain and eight confirmed opportunities.
- **Where proofs are missing.** All ten three-round opportunities lacked a usable specification. Nine were clocked. On eight, both attempts ended with an unsupported marker. One combined that marker with a length limit and one reached the length limit on both readings. All eight opportunities in the first three also lacked a usable specification. This limits the benefit of longer proof search on existing goals.
- **State modeling.** Among the 109 clocked tasks outside VerilogEval, 99 yielded no typed specification. Of the other ten, nine initial selections used multiple event signals outside the supported single-edge import. One received a full theorem. For the 32 remaining tasks, ten initial selections received one. Modeling internal state, reset events and memory updates would address this gap directly.
- **Specification fidelity.** The same VerilogEval mux candidate passed Lean and failed the independent evaluator in both comparisons. Lean proved the imported design met its generated equation. It cannot establish that the equation captures the benchmark author's intent. No reference design or hidden test was inspected to diagnose the mismatch.

## What actually changed

The first-three selector switched one CVDP design on a port mismatch. Both versions failed. The iterative selector changed two CVDP designs on port mismatches, with no gain, and one VerilogEval design on a full mathematical counterexample. For `Prob069_truthtable1`, Lean proved Inkling's specification equivalent to the explicit public table. The incumbent violated it. A previously generated candidate imported through LiveHD passed exhaustive import replay and a Lean equality proof. This recovered one pass that the first-three control already had. No previous pass was lost. With a single discordant task, this run does not establish a reliable improvement.

The role of reset and waveform checks was diagnostic in this run. No reset certificate changed a selection. The finite waveform checks were recorded separately and could never change the winner. The experiment is exploratory on previously used tasks. Requirements parsers were developed using public problem formats and disagreements before the black-box batch.

## Evaluation and audit

All four policies, all source bytes and all proof decisions were frozen together before scoring. The offline runner deduplicated 1,701 slots to 1,097 distinct nonempty task/design pairs. VerilogEval uses the NVlabs evaluator from the earlier study. The three other suites use the repository's functional evaluators at their default settings. Their tests need not cover every requirement. The reported rates include CVDP wall-clock timeouts, two chosen tasks in each first-three arm and three in each iterative arm.

One unselected CVDP alternative crashed Icarus during compilation. The strict runner stopped. The independent collection step validated the freeze and scoring hashes, completed outstanding jobs, and required identical outcomes for all 22 overlapping cache entries. Icarus also crashed compiling just that native module. Slang independently rejected it at elaboration. It is marked `compiler_crash` in [tasks.csv](tasks.csv). It never enters either pair of pass rates. For the candidate diagnostic the uncertainty is at most one task, 0.34 percentage points overall. The counts distinguish it from fully evaluated pools with no pass.

Recompute the published comparison with the Python standard library from this directory.

```sh
python3 -B scores.py --check
python3 -B diagnose.py
python3 -B test_scores.py
```

The four indices in each CSV row are zero-based. The vectors separated by `|` follow generation order including repeated designs. `full` records model equivalence or a witnessed disagreement. `no_spec` includes missing or conflicting interpretations. `unknown` includes unsupported verification copies and inconclusive proofs. `untranslated` indicates an unsuccessful import. `abi` covers the named port map. `reset` covers only the stated assertion-edge constants. In [details.csv](details.csv), `unsupported` denotes the marker in the final attempt, including any response containing the marker that hit the token limit. The two reading columns describe new Inkling calls only.

To reproduce from the original private inputs, start in `experiments/lean_rtl` with the pinned compiler tools, the prior frozen initial responses, the pre-separated public input files and the V, P and Inkling endpoints. The public tables require none of these. Never run the online stages on an evaluated directory.

```sh
python3 -B select_base.py
python3 -B select_spec.py
python3 -B select_verify.py
python3 -B select_freeze.py
python3 -B select_collect.py --out runs/lean_select --dataset "$VE_DATA"
python3 -B select_export.py
```

[select_collect.py](../../select_collect.py) can start with an empty cache or reuse the strict [loop_score.py](../../loop_score.py) cache. It never classifies a selected candidate as a compiler crash. The archive deliberately omits private prompts, model responses, raw RTL, proof files, tool logs and benchmark materials. The published scripts check selection evidence and recompute scores from categorical records. Full proof replay requires the private run.
