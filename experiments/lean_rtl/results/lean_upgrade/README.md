# Incremental Lean verification on frozen ChipMATE designs

**The extra checks increased proof coverage without changing any submissions.** The previous Lean selector improved on iterative V+P by one VerilogEval task. Each later stage retained all its choices. The first five percentage columns measure benchmark pass rate. The final column measures the share of all 297 submitted designs with a full Lean proof at that stage.

| Stage | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | All | Full proof |
|---|---:|---:|---:|---:|---:|---:|
| V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% | — |
| Previous Lean | 83.33% | 78.79% | 40.00% | 37.18% | 66.33% | 28.28% |
| 16k retry | 83.33% | 78.79% | 40.00% | 37.18% | 66.33% | 31.99% |
| Split state | 83.33% | 78.79% | 40.00% | 37.18% | 66.33% | 31.99% |
| Extended import | 83.33% | 78.79% | 40.00% | 37.18% | 66.33% | 35.69% |
| Counterexamples | 83.33% | 78.79% | 40.00% | 37.18% | 66.33% | 35.69% |

The share of tasks with a typed specification rose from 49.83% to 77.44% with longer retries and to 81.82% with state decomposition. The counterexample stage flagged 8 suspected RTL errors, 10 disputed specifications and 12 ambiguous cases. No existing alternative met every replacement condition. This run allowed specification repair only. It could not generate a fresh Verilog design.

The supplementary replay below resolved 24 previously blocked checks across candidates, with 10 proofs and 14 counterexamples. Four additional submitted designs had a proof, bringing combined coverage to **37.04%**. Of those 110 proved designs, 109 passed the benchmark. That conditional accuracy depends on which designs could be formalized. On the 141 tasks outside VerilogEval, 29 had proofs and all 29 passed. Among the 10 tasks there where V+P failed and a passing candidate was available, none of the selected designs had a proof.

## Verification boundaries

The [flowchart](../../UPGRADE.md#where-feedback-goes) distinguishes the existing three-round simulation loop from the current formal checks. All new methods use the same four suites, 297 tasks and frozen ChipMATE-V-9B / ChipMATE-P-9B histories. Inkling-2-Mini reads the public problem independently. Candidate code, runner-generated diagnostics and Python observations enter verification only after the initial interpretations. No official references or testbenches are exposed to an agent. One task contributes one submission to each rate. A missing submission counts as a failure.

- **16k retry** revisits only missing readings that previously hit the cap. It retains accepted readings. An earlier success is protected and a failed 16k attempt costs one additional call. This measures an adaptive retry policy, with extra inference, on the same development tasks.
- **Split state** adds two fresh independent interpretations only where the explicit-state description is still absent. The next state and outputs depend on a validated layout. The outcome tests the complete procedure, including its structured format and intermediate checks.
- **Extended import** preserves all native submissions. The frontend reads SystemVerilog and expands processes using Yosys, without synthesis or mapping. The added LiveHD-based route checks mutually exclusive case arms before lowering selection logic, verifies dynamic slices stay in range and handles a restricted set of signed operations. A separate reset path checks both asynchronous assertion and behavior at sampled rising edges. A sampled-reset certificate can block a replacement but never promotes an alternative by itself.
- **Counterexamples** are reproduced on the native design. For a disputed obligation the verifier consults the already generated Python references. Python support can veto or corroborate, never certify a circuit. A new selection requires an independently corroborated specification, at least two Python votes for that specification at the witness, and an existing alternative proved against the same specification. The veto checks still apply. A disagreement with an explicit public law cannot be resolved by rewriting that law. The Lean repair branch permits one revision and an independent blind reading when two references support the RTL.

A full proof is an unrestricted Lean equality theorem over the represented binary domain. State proofs use a common packed starting state and all finite traces of the modeled rising edges. Four-step bounded results are recorded separately. A proof does not guarantee the English requirement was understood or that the RTL translation is faithful. Raw replay checks cannot guarantee equivalence under every input. Single-reading certificates count for diagnostic coverage and cannot authorize a replacement. Different mathematical interpretations can disagree about a candidate. The summary counts both signals if present.

### Supplementary replay

Some multiline Lean expressions failed the finite replay screen because the extractor removed indentation only from the first line. The [supplementary check](../../upgrade_layout.py) removes the shared left margin while preserving relative indentation. It reuses the exact circuit and specification definitions in the theorem and leaves every selection unchanged. The freeze step rechecks successful certificates before any verdicts are attached.

The `layout_checks`, `layout_proved` and `layout_cex` columns count attempted checks, proofs and counterexamples across candidates. The binary `layout_selected` and `layout_selected_cex` flags concern only the submitted RTL, matched by digest. The `combined_proof` statistic counts a submitted design once when either the main run or this replay has a proof. `combined_proof_pass` counts how many of those submissions also passed the benchmark.

## Reproduction

The public [decisions](tasks.csv) contain candidate indices, binary outcomes and stage-level evidence. [Request records](requests.csv) count specification and repair readings, excluding tactic proposals. The [manifest](manifest.json) pins sources and [summary](summary.json) is computed from the public files. To recompute from this directory, keep the previous [candidate verdicts](../lean_select/tasks.csv) and [Lean selections](../lean_examples/tasks.csv) alongside it.

```sh
python3 -B scores.py --check
python3 -B -m unittest -q test_scores
```

The full run needs the earlier private trajectories, exact public prompts, toolchain and local model endpoints configured in `I_PORTS`. From `experiments/lean_rtl`, start with an unused `runs/lean_upgrade` folder and execute in order.

```sh
python3 -B upgrade_specs.py --width 16
python3 -B upgrade_obligations.py long
python3 -B upgrade_prove.py long
python3 -B upgrade_obligations.py split --width 30
python3 -B upgrade_obligations.py decomp
python3 -B upgrade_prove.py decomp
python3 -B upgrade_obligations.py replay
python3 -B upgrade_routes.py
python3 -B upgrade_feedback.py
python3 -B upgrade_layout.py
python3 -B upgrade_freeze.py
python3 -B upgrade_export.py
python3 -B results/lean_upgrade/scores.py --write
```

The export checks every selected design against the previously evaluated task, index and source digest. It also rejects any selection of the one ungraded compiler crash. Archived black-box verdicts are reused only after freezing. No new official simulations are needed for identical RTL. Publication intentionally excludes generated programs, raw prompts, responses, secrets and private paths.
