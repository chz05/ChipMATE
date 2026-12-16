# VerilogEval pilot with independent Lean checks

This exploratory run uses Goedel-Prover-V3 BF16 on 24 hand-picked VerilogEval V2 questions. We chose 12 combinational tasks and 12 clocked tasks before generating any new answers. The set includes bit manipulation, arithmetic, multiplexers, counters, shift registers and state machines. We used public descriptions to cover different functions with a single rising-edge, registered-output timing convention for clocked tasks. We did not select by earlier pass or fail labels. This small subset does not represent all 156 questions. Each question contributes one outcome per policy, including questions with no submission.

<!-- bounded-checks -->

| Policy | Combinational | Clocked | Overall |
|---|---:|---:|---:|
| Original | 50.00% | 41.67% | 45.83% |
| Original + Lean checks | 50.00% | 33.33% | 41.67% |
| Language instructions removed | 66.67% | 41.67% | 54.17% |
| Mathematical rewrite | 75.00% | 58.33% | 66.67% |
| Mathematical rewrite + Lean checks | 58.33% | 41.67% | 50.00% |
| Original + checks with fallback | 58.33% | 41.67% | 50.00% |
| Rewrite + checks with fallback | 83.33% | 66.67% | 75.00% |

<!-- bounded-checks -->

## What changed

On these 24 questions, removing the Verilog output instruction gained two passes over the original. Rewriting the requirements as mathematical relations gained five over the original and lost none. All 24 rewrites passed format validation. Rewriting includes an extra model call, and each format has a single sampled trajectory per question. A difference of one task moves the overall rate by 4.17 percentage points.

**Requiring all assertions to pass rejected correct designs.** With the original wording, feedback fixed one failure and the requirement excluded two initial passes. After rewriting, feedback fixed two failures and the requirement excluded six initial passes. All six of those initial circuits matched the reference on all 50 checked points across the six tasks. Each had at least one incorrect target from the property writer. With the fallback policy the two fixes survived and the six initial passes were retained. We defined both submission rules before benchmark scoring.

**The weak point was the predicted output.** Of 199 asserted rows across 21 tasks, the reference confirmed 163, contradicted 35 and had an unknown value for one. Eight tasks had at least one contradicted target. Three tasks lacked usable assertions after two requests. We kept all three in the denominator. The independent Lean check can detect disagreements, but it cannot establish that the expectation is right.

The offline [feedback audit](../../property_feedback_audit.py) reconstructed 65 repair prompts containing 112 discrepancies, including repeated discrepancies across attempts and formats. The exported candidate RTL reproduced all 112 observed Lean values. Only 34 of the proposed targets matched the reference, 73 disagreed and five had unknown reference outputs. Disagreements are deliberately overrepresented in feedback, so this breakdown describes what the designer saw, not the overall accuracy of the property writer.

## What the comparison measures

- **Original** uses ChipMATE's reworded question, including its Verilog output request, with the usual Sparkle guide and four examples. The designer gets up to three attempts to produce its first buildable circuit. All three specification formats share this rule.
- **Language instructions removed** changes only the target-language wording in the public question. The port declaration and behavioral requirements stay in place.
- **Mathematical rewrite** asks the model in a separate context to translate the cleaned question into timing, state, outputs and uncertainties. The designer sees those fields in place of the prose. A malformed rewrite falls back to the cleaned text. Format validation cannot guarantee that all requirements survived.
- **Lean checks** uses the exact same initial candidate as the associated row without checks. Only a candidate satisfying every frozen assertion qualifies. A missing check, unresolved failure or unsuccessful build counts as a failed submission. The benchmark remains the final judge.
- **Fallback** is a diagnostic computed from the same runs. When no candidate clears the checks it uses the initial build. This policy helps distinguish the effects of repair from rejection.

## How the feedback works

An independent request to the same model uses just the public question and the interface. It produces concrete input sequences with predicted output values. We freeze these claims for the entire pilot before generating any circuit. The original and rewritten arms share them. The model can retry once for malformed assertions. The checker requires at least three distinct input histories with known target values. For combinational designs it checks up to 12 individual rows. For clocked designs it checks one sequence of up to 19 edges. Each row pairs inputs before the edge with outputs after the edge. The Lean adapter skips the initial state, shifts the targets one cycle forward and holds the final input for observation. Unspecified targets are skipped.

The compiler emits temporary RTL to check buildability, port matching and Icarus elaboration, and to preserve the control candidate. The functional check runs the validated Sparkle body in Lean using numeric traces and a fixed equality predicate. A mismatch sends at most two failing prefixes, measured outputs and proposed expectations back to the designer. It can repair up to four times. A later failed build consumes one of those attempts. Every successful build must satisfy the entire original check set. KEEP ends repairs without a verified submission. Passing finite checks gives no guarantee outside the sampled inputs. The two agents use independent prompts but share weights and can make the same mistake.

The design uses seeds 0–2 for initial builds and 3–6 for feedback, the property writer uses 7–8, and the spec writer uses 9. Each policy costs at most ten calls per question, including preprocessing. The raw number of calls varies. All requests use temperature 1.0, top-p 0.95, top-k 20 and up to 8,192 output tokens with thinking disabled. Only one trajectory per task and format was generated.

We stopped an initial formatting trial after 38 assertion-generation responses and before any circuit generation or benchmark scoring. The initial prompt requested nested traces, and the model often returned a flat table. The reported run uses a common two-dimensional row format and fresh requests. For the final experiment we matched all 238 inference responses to service requests and replayed the saved answers offline, reproducing selection, builds, checks and scores. These totals exclude the formatting trial. We recorded hashes of the offline scoring code at export.

The design loop receives no testbench, reference implementation, synthesis results or benchmark feedback. Once selections across all arms are frozen, ChipMATE scores the submissions and initial control circuits. A second offline simulation then checks the proposed expectations against the reference, using fresh state for every trace. Any X or Z in the reference output makes that observation inconclusive. The audit never changes the frozen checks or selections.

## Reproduction

[Task records](tasks.json) contain outcomes, seeds, token counts, checks and hashes. [Summary](summary.json) includes paired gains and losses. Prompts, model replies and generated hardware stay in the local run directory.

Recompute the table from the repository root without a GPU.

```sh
python3 -BS experiments/lean_rtl/results/property_pilot/scores.py --check
python3 -BS experiments/lean_rtl/results/property_pilot/test_scores.py
```

For fresh generation follow the [Sparkle setup and BF16 service instructions](../../README.md#serve-one-bf16-checkpoint). The pinned Sparkle build must include the shared libraries for Core.Signal, Core.Domain, IR.Type and Data.BitPack. Run from `experiments/lean_rtl` with sufficient temporary space.

```sh
python3 -B -m unittest test_property_pilot test_property_lean test_property_audit test_spec_variants
python3 -B property_pilot.py pilot
python3 -B property_pilot.py variants
python3 -B property_pilot.py score
python3 -B property_pilot.py replay
python3 -B property_feedback_audit.py
```

The replay command uses cached responses to reconstruct both phases, check hashes and selections, and repeat both kinds of simulation. The final audit checks the feedback against the reference after scoring. The runner and final audit accept the same `--out` for a separate run. Reproduction from new model calls may vary with batching.
