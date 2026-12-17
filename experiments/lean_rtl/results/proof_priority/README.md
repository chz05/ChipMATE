# Can a Lean proof outweigh a lower Python agreement rate?

**Yes on two development tasks.** For the same 297 tasks and frozen ChipMATE candidates, requiring a reproduced counterexample and a complete replacement proof recovered two passes with no losses. Selection from the original pool rose from 198 to 200 passes. Keeping the five historical repairs on their original tasks raised the combined result from 200 to 202 passes. We recommend keeping the counterexample requirement.

| Selection | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Previous pool arbitration | 83.97% | 78.79% | 40.00% | 37.18% | 66.67% |
| Pool with counterexample + proof | 84.62% | 78.79% | 43.33% | 37.18% | 67.34% |
| Pool with proof alone allowed | 84.62% | 78.79% | 43.33% | 37.18% | 67.34% |
| Previous arbitration + earlier repairs | 83.97% | 78.79% | 43.33% | 38.46% | 67.34% |
| Counterexample + proof with earlier repairs | 84.62% | 78.79% | 46.67% | 38.46% | 68.01% |
| Proof alone allowed with earlier repairs | 84.62% | 78.79% | 46.67% | 38.46% | 68.01% |

## Decision rule

```mermaid
flowchart TD
    A[Frozen V+P choice and candidates] --> B{Lean proves A = B and no property conflicts?}
    B -->|No| K[Keep original RTL]
    B -->|Yes| C{Reproduce a counterexample on the original RTL?}
    C -->|No| K
    C -->|Yes| D[Check every distinct alternative against Spec A]
    D --> E{Full proof and correct output on that same witness?}
    E -->|None| K
    E -->|One or more| F[Rank proved candidates by Python agreement, then original order]
    F --> G[Select existing RTL]
```

- **Python remains the executable reference.** The original V+P loop is unchanged. When choosing among fully proved alternatives, a drop in agreement with the original Python partner cannot veto replacement. The same rule applies to disagreement on a targeted probe.
- **Lean establishes equivalence within its model.** The [previous run](../arbitration/README.md) supplied the two formal specifications, additional property checks and all circuit proofs. A certified property conflict blocks replacement. An inconclusive or partial property never supplies a circuit proof. The stricter branch requires a real counterexample, with the original and replacement replayed on the same input or trace. Mere import failure, timeout or bounded agreement cannot trigger a change.
- **Combined selection** keeps the five earlier accepted repairs regardless of grade and applies the pool decision everywhere else. The original pool and combined comparisons each use one submission per task. Missing designs and timeouts count against the denominator.

## Which designs changed?

The primary rule switches five original pool choices. VerilogEval 069 and 113 had already switched under the previous arbitration rule. Three more now qualify.

| Task | Python agreement before → after | Evidence and black-box result |
|---|---:|---|
| ChipBench-SC 034, billing controller | 99.87% → 99.50% | After reset and a one-unit recharge, the registered warning lights must reflect the previous zero balance. Python and the original RTL showed yellow. The replacement showed red. Mismatch → pass. |
| VerilogEval 089, serial two's complement | 100.00% → 99.90% | The first bit after reset release was one. Python and the original RTL emitted zero. The replacement emitted one and passed an inductive proof. Mismatch → pass. |
| VerilogEval 104, multiplexer and flip-flop | 99.90% → 75.50% | The candidate fixed a one-step discrepancy from a supplied previous output. Both designs received a mismatch. This witness does not establish reachability from reset. |

Both gains had concrete traces starting at reset. The remaining mismatch shows why a proof against the generated specification cannot guarantee a benchmark pass. We did not inspect the hidden implementation or testbench to diagnose it.

Two sensitivity checks used the same frozen proofs. Allowing replacement without an original counterexample switched two more designs, both from pass to pass. Ranking proved candidates by earliest slot alone changed no choices. These results provide no evidence that removing either safeguard improves the functional rate on this pool.

## Reproduction and limitations

This is a retrospective policy comparison. The two potential gains had already been identified in the previous failure analysis. There were no new model requests and no new official simulations. We reran native witness checks and Lean verification, froze all three selection policies and replayed them before matching the choices to archived black-box grades by task and frozen slot. No benchmark verdict enters the selector. The prior pool archive binds slots to RTL hashes. The policy has no per-task exceptions.

Run `python3 -B results/proof_priority/scores.py` from `experiments/lean_rtl` to verify the published [choices](choices.csv), [freeze record](freeze.json) and [summary](summary.json) against the pinned controls. Slots are zero-based. `eligible` lists proved alternatives in ranking order whenever the original is unproved and the specification checks permit a switch. `witness` describes the actual replay for these alternatives. A blank eligible list implies no switch.

With the private archives and toolchain, reproduce the verification first.

```sh
python3 -B arbitration_run.py --workers 30 --replay
python3 -B proof_priority.py
python3 -B proof_priority.py --replay
python3 -B results/proof_priority/scores.py
python3 -B -m unittest -q test_proof_priority
```
