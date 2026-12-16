# Adding Lean proofs to the original Verilog and Lean agents

**Functional pass rate stayed at 51.52% across 297 tasks.** The extra checks changed three submissions. One gained a pass, one lost a pass and one stayed correct. This run used 577 additional model calls on top of the original 3,630 (+15.90%). Every original verdict was reproduced in fresh simulation.

| Suite | Original Lean agent | With proofs and feedback |
|---|---:|---:|
| VerilogEval V2 | 67.95% | 67.95% |
| RTLLM V2 | 42.42% | 42.42% |
| ChipBench-SC | 30.00% | 30.00% |
| CVDP | 30.77% | 30.77% |
| All tasks | 51.52% | 51.52% |

## Where the changes came from

All three changes came from checking RTL against **two agreeing Lean functions**. Among 107 tasks with a successful Lean proof, the RTL disagreed with the predicted output on six. A separate Qwen request supported four discrepancies. Three replacements passed the internal checks.

- **Gained** · VerilogEval `Prob078_dualedge`. The original output lagged on a rising edge. An earlier candidate passed the simulation. Its two procedural blocks drive the same register. This benchmark result establishes neither synthesizability nor correct behavior under every clock transition.
- **Lost** · `Prob080_timer`. Before the first load, both Lean functions assumed zero while RTL reported an unknown value. The repair added `initial counter = 0;` without a stated power-up requirement. A post-scoring diagnostic removed that one line and recovered the pass. Adding it to the original produced the same failure. This diagnostic did not change the submitted result.
- **Unchanged pass** · `Prob056_ece241_2013_q7`. An earlier candidate initialized the JK flip-flop to zero. Both versions passed.

The **74 Lean counterexamples** were disagreements between two generated functions. Five replays agreed with the new specification, five produced RTL errors and 64 disagreed with the specification. Qwen supported the specification on 16 of those 64. None of their replacements cleared all checks. These counterexamples produced no benchmark gain.

Of the 297 tasks, 22 had no submission, six lacked a reference and two had unsupported timing. Another 84 produced no executable specification after two attempts. The final errors were 27 expression restrictions, 24 Lean type errors, 19 syntax errors and 14 output limits. Of the 183 tasks that reached Lean, 83 proved agreement over the full input domain at the chosen horizon, 24 over a subset, 74 disagreed and two were inconclusive.

**Next experiment.** Require a specified initial state or a reset or load before using an undefined RTL output as evidence for repair. Test this on a new run. The current comparison uses one trajectory per task and the policy was evaluated as a whole.

## What changed

We kept the [paired Lean agent](../../AGENT_STUDY.md) intact. Qwen3.5-9B uses ChipMATE prompts to write Verilog. Goedel-Prover-V3 writes a Lean `step` function over natural numbers and lists. The original agent compares three pairs on 1,000 random inputs per round, with at most three rounds. Both arms start with the same selected RTL, including missing submissions. We recovered all 1,815 candidate pairs from the original generation records, without using benchmark results.

1. **Formalize the public specification.** A separate Goedel request gets the public question, interface and modeling conventions. It writes a fixed-width Lean expression. It sees neither the candidate nor the old reference. One retry is available after an invalid expression.
2. **Compare the two Lean functions.** Lean 4.36.0 uses `native_decide` to prove equality of the visible outputs for every index in a fixed array. The generated theorem uses the original `Nat` function directly. We check the proof dependencies and independently evaluate a failing input before using it.
3. **Check the RTL.** Replay a disagreement in Icarus. If the Lean functions agree throughout the domain, probe the RTL against the old function as an extra check. A separate Qwen request predicts the expected output from the public requirements and input trace alone. It receives no proposed outputs, code or grades. The RTL author and verifier use the same model in separate requests, so they can share mistakes.
4. **Repair only a confirmed discrepancy.** First test earlier candidates in order of random agreement. If necessary, ask Qwen for three new RTL candidates. When the old Lean function disagreed with the specification, Goedel also generates three new references. A replacement must satisfy the witness, the 1,000-vector check, the Lean theorem and the extra RTL probes. Any unresolved case keeps the original submission.
5. **Replay and grade.** Rebuild every choice from saved requests, then freeze both answers. Only then load benchmark tests and grades. Run every distinct submitted RTL afresh, sharing one result for identical RTL on the same task. Each task contributes one functional verdict per arm. Missing submissions and timeouts count as failures. There is no synthesis or pass@k selection.

### Scope of the proof

For at most ten variable input bits, the array covers every possible value. Otherwise it contains 1,024 distinct deterministic patterns including boundary values. Combinational designs use one evaluation. Clocked designs use a fixed four-edge warmup, then two rising edges with reset inactive. Both data cycles count toward the ten bits. The specification has 1,024 bits of internal state. The proof covers the visible outputs on that domain only. It relies on Lean's native evaluator and the generated specification.

The RTL probes use every listed combinational input and up to twelve independently initialized two-cycle traces. They cannot establish arbitrary sequential behavior, multiple clock domains or asynchronous timing. The extra checks apply public active-low [reset annotations](../../proof_resets.json) where available. A replacement also has to pass the original reset convention. A latch and a free-running clock generator are outside the step model. All tasks stay in the denominator.

## Reproduction

[Task outcomes](tasks.csv) and [summary and hashes](summary.json) contain no private responses. Recompute the percentages from this directory with the Python standard library.

```bash
python3 - <<'PY'
import csv
with open('tasks.csv') as f:
    rows = list(csv.DictReader(f))
assert len(set(r['task'] for r in rows)) == len(rows) == 297
for suite in ['vev2', 'rtllm', 'chipbench', 'cvdp', 'combined']:
    group = [r for r in rows if suite == 'combined' or r['task'].startswith(suite+'/')]
    print(suite, *(format(sum(r[a] == 'pass' for r in group)/len(group), '.2%')
                   for a in ['baseline', 'proof']))
PY
```

For the full experiment, follow the [paired setup](../../AGENT_STUDY.md) from `experiments/lean_rtl`. Use the BF16 base endpoints `L_PORTS` and `Q_PORTS`, thinking disabled, temperature 1, top-p 0.95 and a 4,096-token limit. Preparation needs the original private `runs/paired_agents` generation records. The scoring step also validates the archived study against its published grades. A fresh independent run may produce different candidates and requires its own matching baseline archive. Only generation uses the model endpoints.

```bash
python3 -B -m unittest discover -p 'test_legacy*.py'
python3 -B legacy_proof.py prepare
python3 -Bu legacy_proof.py generate --workers 32
python3 -Bu legacy_proof.py replay --workers 40
python3 -Bu legacy_proof_score.py --resimulate --workers 32
python3 -B legacy_proof_report.py --write
python3 -B legacy_proof_report.py
```
