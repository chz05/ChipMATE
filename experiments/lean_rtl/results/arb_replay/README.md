# When should Lean override the V+P choice?

Rechecking archived repairs recovered **two VerilogEval tasks**. The previous combined system passed 202 of 297 tasks. Letting any replayed counterexample trigger a fully proved replacement passed 203, with two gains and one loss. Requiring stronger evidence for a supplied register state passed **204 (68.69%)**, with two gains and no losses. The latter rule is exploratory. The three other suites were unchanged from the previous system.

**Where the gain came from.** The two successful alternatives were already written by ChipMATE-V-9B in earlier repair runs. Reranking the original V+P pool alone stayed at 200. This study reuses those earlier generation costs. No model was called, no prompt changed, and the original ChipMATE-V-9B and ChipMATE-P-9B workflow stayed fixed. The two Lean specifications and properties are from the frozen Inkling-2-Mini run.

## Proposed decision

1. Keep the V+P choice unless Lean proves that the two specifications agree, no checked property conflicts, and the original RTL reproduces a counterexample.
2. Check the distinct original candidates and archived repairs against Spec A. Require a complete proof and a native RTL replay that fixes the same discrepancy. Bounded checks cannot qualify.
3. A combinational counterexample or a trace starting at reset can justify replacement even when Python disagrees. When the witness supplies a previous output, additionally require a common external input sequence that reaches that state on both designs. Require a full law, a property covering the discrepancy, or at least two distinct Python programs supporting the specification on every recovered prefix.
4. Prefer qualified original-pool candidates over repairs. Within each group rank by agreement with the original Python partner, then stable archive order. Keep the original if none qualify.

A proof is relative to a generated specification and the imported circuit semantics. A second reading can make the same interpretive mistake. Replaying a discrepancy shows that the programs disagree in hardware simulation. It cannot identify the correct interpretation on its own.

## What changed

| Task | Evidence and result |
|---|---|
| VerilogEval 086, 5-bit Galois LFSR | The original repeated 1, 21, 1. A previously unused repair from `guarded_final` visited all 31 nonzero states and returned to 1. Its Python match rate fell from 3.3% to 0%. All three Python programs predicted something different from both RTL outputs at the witness. The proved repair passed. |
| VerilogEval 143, one-hot FSM | The original missed transitions from S7 and S8 back to S0 when the input was zero. A repair from `cegis` restored both. All three Python programs supported the corrected value at the Lean witness. The repair passed. |
| VerilogEval 063, shift counter | Both generated specs agreed on the opposite shift direction from the passing original. The initial prefix search missed the supplied state. A second search shifted in four zeros, counted down 15 times, then shifted in zero. Both designs reached 1 before the final edge. The original returned 2 and the proved alternative returned 0. All three Python programs supported the original. Unconditional replacement lost a pass. |
| RTLLM accu | The witness distinguished data values while the valid flag was low. Both designs failed black-box grading. The observed difference alone cannot explain either failure. |

The LFSR period and FSM transitions were checked separately on generated designs using the public requirements. These diagnostics never entered selection. No hidden implementation or testbench was inspected.

## How much authority should Python have?

On the same expanded set, enforcing a nondecreasing Python match rate passed 199 tasks. Requiring two supporting Python programs also passed 199. The exploratory rule changed nine V+P choices. Eight gained a pass and one remained incorrect. It selected four alternatives from the V+P pool and five from earlier repairs.

For each decisive witness we ran distinct Python source programs from the winning V+P round, deduplicated by exact source hash. They are samples from one model and may share errors. A program that cannot execute the trace abstains. A two-program rule always requires two positive votes. The unanimity veto requires at least two distinct programs and every program to support the original. The rate test uses the original 1,000 stimuli. Python votes never establish equivalence.

## Results

| Policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Original pool + proof priority | 84.62% | 78.79% | 43.33% | 37.18% | 67.34% |
| Previous combined system | 84.62% | 78.79% | 46.67% | 38.46% | 68.01% |
| Extend previous system | 85.26% | 78.79% | 46.67% | 38.46% | 68.35% |
| Extend + first prefix search | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| Extend + one supporting program or law | 85.26% | 78.79% | 46.67% | 38.46% | 68.35% |
| Extend + two supporting programs or law | 85.26% | 78.79% | 46.67% | 38.46% | 68.35% |
| Recheck every repair | 85.26% | 78.79% | 46.67% | 38.46% | 68.35% |
| Recheck + first prefix search | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| Require Python rate to hold | 83.97% | 78.79% | 43.33% | 37.18% | 67.00% |
| Require paired Python support | 83.97% | 78.79% | 40.00% | 38.46% | 67.00% |
| Require two Python programs | 83.97% | 78.79% | 40.00% | 38.46% | 67.00% |
| Reject unanimous Python objections | 85.26% | 78.79% | 43.33% | 38.46% | 68.01% |
| One supporting program or law | 84.62% | 78.79% | 40.00% | 38.46% | 67.34% |
| Two supporting programs or law | 84.62% | 78.79% | 40.00% | 38.46% | 67.34% |
| Original pool + first prefix search | 84.62% | 78.79% | 43.33% | 37.18% | 67.34% |
| Allow either prefix search* | 85.26% | 78.79% | 46.67% | 38.46% | 68.35% |
| Combinational or reset trace only* | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| Require corroboration for a supplied state* | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |

All rows use one functional verdict per task across 156, 33, 30 and 78 tasks. Asterisks mark analyses designed after scoring. The original pool rows exclude earlier repairs. The previous combined system retains five historical acceptances. Extension rows consult historical alternatives only where the previous system retained the original. All other expanded-pool rows recheck candidates under the current gates, including two earlier acceptances that now conflict with a property. The one- and two-program-or-law rules require a concrete replay and either a covering property, a complete law or the specified number of supporting programs.

**Sensitivity.** The first search alternates generic setup vectors with the witness vector. The follow-up tries two constant input blocks from a fresh simulation on small visible-state circuits. Both designs must reach the supplied state before the same distinguishing edge. A missed prefix leaves reachability unresolved. With the wider search, the simple reachability rule fell from 204 to 203. Requiring corroboration for supplied states picked exactly the same designs as disabling those replacements. No benefit of Python voting specifically on those states has been demonstrated. The two additional passes versus 202 correspond to a two-sided exact paired p-value of 0.50. These are repeated development-set comparisons with multiple policies and no held-out confirmation.

## Evidence and reproduction

The frozen run contains 25 refuted originals. Among 94 distinct alternatives from their original pools and 108 additional historical designs, 7 and 12 respectively had full proofs. One empty archived file did not constitute a design. Fifteen tasks had at least one fully proved alternative. Four of those tasks had a property conflict. Of the remaining eleven, two needed a supplied previous state. This left nine tasks with an ordinary combinational or reset-start witness.

The [verification archive](evidence.json) has no grades, code, test vectors or prompts. The [first decisions](freeze.json) cover all 297 tasks. Two verification runs matched before freezing. The isolated grader then evaluated the 14 distinct task and RTL digest pairs selected by any arm. Unchanged submissions reuse the original black-box verdict. The [outcomes](outcomes.json) are joined by task and RTL hash. The [second search](stress.json) and [exploratory decisions](exploratory.json) reuse only those outcomes. The [summary](summary.json) records gains and losses against both controls.

From `experiments/lean_rtl`, the first two commands below use the published records only.

```sh
python3 -B results/arb_replay/scores.py
python3 -B -m unittest -q test_arb_replay test_proof_priority
```

To repeat the checks with the private archives, pinned Lean tools and isolated grading environment, run the following in order. These commands verify existing exports. When producing the last two diagnostic files for the first time, add `--write` to the corresponding commands.

```sh
python3 -B arb_replay.py --workers 25
python3 -B arb_replay.py --workers 25 --replay
python3 -B arb_policy.py
python3 -B arb_grade.py
python3 -B arb_stress.py
python3 -B arb_decide.py
python3 -B results/arb_replay/scores.py
```
