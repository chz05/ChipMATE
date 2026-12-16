# Lean proof and counterexample feedback on VerilogEval V2

**No change in pass rate.** Both matched agents passed the same 19 of 24 tasks on each testbench. The proof policy used 309 logical model calls versus 240 for the control, an increase of 28.75%. This small pilot does not support replacing the previous agent.

| Final submission | ChipMATE | NVlabs |
|---|---:|---:|
| Previous Verilog + Lean agent, re-scored on this subset | 91.67% | 95.83% |
| BitVec reference with random testing | 79.17% | 79.17% |
| Same BitVec setup with proofs and counterexample feedback | 79.17% | 79.17% |

The previous agent used a different Lean prompt and reference representation. Its higher score cannot be attributed to removing proofs. The two BitVec arms had identical starting pairs. This comparison measures the effect of adding the proof policy, which includes the extra formalization and repair requests.

## What changed

Goedel produced a usable formalization for 21 tasks. On 13 tasks a Lean proof succeeded and the paired RTL passed all internal checks. All 13 passed both benchmarks. Lean established equality between two generated functions for all inputs. The RTL was still tested on finite vectors, and the formalization could misinterpret the requirements.

- Lean found 17 distinct counterexample inputs across 9 tasks. Three tasks had an input outside the random vectors for that round. Eight tasks received counterexample feedback and four final RTL files changed. No task flipped its benchmark verdict.
- After submission, we compared those inputs with ChipMATE's reference RTL. The model's formalization was right on 9 inputs and wrong on 8. The control RTL was right on 14, the proof arm on 15. The one improvement was on Prob150, which still failed both full testbenches.
- On Prob004, the chosen RTL and Lean reference agreed on all 1,000 random vectors and made the **same error** on a new counterexample. The separate formalization was right. Neither repair round produced a verified pair, so the fallback kept the faulty design. The first RTL candidate had passed in the [previous baseline](../agent_study/tasks.csv).
- On Prob029 and Prob030 the formalization failed. On Prob030 the all-zero fallback selected a candidate that exceeded the internal 30-second simulation limit in both arms. Both testbenches finished and scored it as a mismatch. Prob125 and Prob150 also exhausted repairs. These five tasks account for all failures.
- Of the fresh responses, 61 of 93 Qwen generations and 19 of 198 Goedel generations hit the output limit. All fresh Qwen calls were for later rounds. These counts describe the selected repair workload, not initial generation quality.

**Recommended next experiment.** Keep the previous reference agent. Test a second, independent check of disputed inputs before using them to rank candidates. If the check supports the counterexample, re-test earlier RTL candidates on it before falling back to the random score. A blanket veto based on the generated formalization could discard correct circuits.

## Separate boundary check

We deliberately seeded all first-round pairs with a wrapping increment instead of a saturating one and supplied a correct hand-written specification. The control stopped on a perfect random match. Lean found the missing case at 65,535, where both implementations returned zero. After the real agents received the witness, the second round produced a design with zero errors on all 65,536 inputs. This [synthetic check](boundary.json) exercises the repair path and is excluded from the benchmark figures.

## How the experiment works

We sampled 24 tasks with Python 3.11 and seed 42 from the sorted VerilogEval V2 IDs with no detected clock (82 tasks), excluding the level-sensitive latch Prob028. This is a combinational pilot with one trajectory per arm, so it cannot establish a change on the full suite or on sequential designs.

- **Models.** Qwen3.5-9B writes Verilog using the ChipMATE prompt. Goedel-Prover-V3 writes Lean functions. Both are BF16, with thinking disabled, temperature 1, top-p 0.95 and up to 4,096 output tokens. The Verilog agent uses the base model. No ChipMATE fine-tuned weights or training are involved.
- **Matched control.** A round compares three pairs of Verilog and Lean `BitVec` functions on 1,000 deterministic random vectors. Exact agreement stops the control. Otherwise the agents receive diagnostics from the pair with the highest agreement, for up to three rounds. Both arms share the three original RTL candidates, first-round Lean references, random vectors, and cached responses for identical requests.
- **Proof and feedback.** Before checking designs, a separate Goedel request formalizes only the public specification and ports. It has one retry for an invalid function. When both Lean functions compile, a fixed theorem checks equality on every input using Lean 4.36.0 `bv_decide` and its native LRAT checker. The solver may also return an explicit counterexample or an inconclusive result. The formalization stays fixed. The two Lean functions come from the same model and can share mistakes.
- **Selection.** A counterexample must reproduce in both Lean functions. Its input also goes through runnable RTL. Distinct examples remain tests in later rounds. If a further round is needed, the agents receive one disagreement when available. The proof arm prefers the first pair with a proved Lean equality and exact RTL agreement on the random vectors and all known counterexamples. An inconclusive proof with no witnesses can stop on a random match. Without a usable formalization, the control rule applies. If the budget expires, both arms fall back to best random agreement, even if a counterexample remains. The ChipMATE all-zero fallback keeps the last available winner.
- **Scoring.** A model-free replay checks request hashes, candidate choices and simulation results before freezing both submissions. Only then do separate processes load the reference RTL and testbenches. All three submissions are re-scored per task. The previous Lean agent used a different reference representation. Only the two matched arms isolate the change in policy, including its extra calls. The metric is the fraction of tasks whose single final submission passes, with missing submissions counted as failures.

## Reproduce

Start with the [paired base-model run](../../AGENT_STUDY.md), including the public input snapshots, first-turn responses and previous Lean submissions. These private artifacts are excluded from Git. Use the same local service and temporary directory settings, with both `Q_PORTS` and `L_PORTS` set for generation. Lean's bundled `cadical` must be installed next to `LEAN_BIN`. Run from `experiments/lean_rtl`.

```bash
python3 -B -m unittest test_proof_kernel test_proof_pilot test_proof_score test_proof_report test_proof_witness_audit
python3 -B proof_pilot.py prepare
python3 -Bu proof_pilot.py generate
python3 -Bu proof_pilot.py replay
python3 -Bu proof_score.py --dataset work/verilog-eval/dataset_spec-to-rtl
python3 -B proof_report.py
python3 -B proof_boundary.py
python3 -B proof_boundary.py --replay
```

`proof_report.py` checks the local run against the published CSV and summary. Use `--write` in a separate checkout to export a fresh run. A new sample of responses can differ even with the same request seeds. Counts for logical calls include the reused initial responses in each arm. The proof arm also pays for formalization. The physical request count excludes reused responses, the earlier run and the separate boundary check.

After exporting, `python3 -B proof_witness_audit.py --workers 6` checks the recorded evidence and compares the counterexample inputs with the ChipMATE reference offline. This diagnostic cannot change submissions or benchmarks. [Witness counts](witnesses.json) use one row per distinct input within a task for contracts and final designs. Discovery counts include all candidate occurrences, even when a witness repeats. In [tasks.csv](tasks.csv), `unseen` means a counterexample was outside the 1,000 random vectors of its discovery round. `accepted` means proof plus RTL checks. `changed` measures different RTL bytes, which can include formatting. `L` and `Q` count fresh Goedel and Qwen requests. A `_length` suffix counts responses that ended at the output limit. The [summary](summary.json) also records SHA-256 digests of the private run artifacts.
