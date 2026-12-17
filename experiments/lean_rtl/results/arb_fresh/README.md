# Can proof priority or fresh Verilog repairs improve guarded arbitration?

**No increase on this run.** Both branches separately and together matched the [guarded control](../arb_replay/README.md) on every task, **204/297 (68.69%)**. Keep the guarded control for now. A verified alternative can increase the number of submitted designs with a proof. It did not improve functional accuracy here.

| Selection | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Guarded arbitration | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| Promote proved alternatives without a counterexample | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| New RTL, up to 1 call | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| New RTL, up to 3 calls | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| New RTL, up to 5 calls | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| Both changes, up to 5 calls | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| New RTL with detailed feedback, up to 10 calls | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |
| Both changes with detailed feedback | 85.90% | 78.79% | 46.67% | 38.46% | 68.69% |

The four suites contain 156, 33, 30 and 78 tasks. Each row uses one submission per task. Two disjoint branches evaluated the same frozen control. The experiment is retrospective, with no held-out confirmation.

## Why the rate stayed flat

- **Two promotions, both pass to pass.** VerilogEval 117 and CVDP serial-in parallel-out each gained a proved replacement for a passing original. The other 51 eligible unproved originals had no fully proved alternative.
- **Eleven repair triggers, only five failing originals.** Six originals already passed the independent benchmark. The counterexample is evidence of disagreement with a model-written specification. It does not settle which design implements the public requirement.
- **Four full proofs, no acceptable replacements.** All four corrected the supplied-state example but lacked sufficient independent support. When graded separately after freezing, the proved alternative for VerilogEval 063 failed where the original passed. For 104, the original and all three proved alternatives failed. Removing the safeguard on these proposals would have cost one pass.
- **One confirmed specification error.** On RTLLM `div_16bit`, the public description requires a quotient and remainder. Lean checked `∀ a b, spec a b = 0#32` by reflexivity for each of the two generated functions. Even 8 divided by 2 would return zero for both fields. The original passed official grading. The two specifications stayed frozen during this experiment.

| Verification outcome per generation | First five calls per task | Additional calls | Total |
|---|---:|---:|---:|
| Counterexample | 28 | 32 | 60 |
| Duplicate RTL | 12 | 7 | 19 |
| Inconclusive | 5 | 4 | 9 |
| Unsupported | 4 | 2 | 6 |
| Invalid | 2 | 0 | 2 |
| Proved, withheld by state checks | 4 | 0 | 4 |
| **All requests** | **55** | **45** | **100** |

The model returned 66,427 completion tokens. No response hit the token limit. The five additional calls were exploratory and introduced more detailed feedback. They yielded no new proof. Before increasing this budget again, check simple behavioral requirements on the generated specifications, such as whether an arithmetic output responds to its operands.

## Two changes to the same baseline

The control is [guarded arbitration](../arb_replay/README.md) on the same 297 development tasks. The V+P generation algorithm, pairing, samples, Python programs, Inkling-2-Mini specifications and property checks stayed fixed. Only the second branch makes new model requests. Both require Lean to prove the two specifications equivalent and no conflict with a checked property.

```mermaid
flowchart TD
    A[Guarded arbitration] --> B{Still using the V+P original?}
    B -->|No| K[Keep the control choice]
    B -->|Yes| C{Agreed specs and no property conflict?}
    C -->|No| K
    C -->|Yes| D{Evidence about the original}
    D -->|Already proved| K
    D -->|Neither proof nor counterexample| E{Existing fully proved alternative?}
    E -->|Yes| F[Promote the best proved candidate]
    E -->|No| K
    D -->|Reproduced counterexample| G[ChipMATE-V-9B proposes new RTL]
    G --> H[Reimport and check against the same Spec A]
    H --> I{Full proof, replays and state checks pass?}
    I -->|Yes| J[Accept the first qualifying repair]
    I -->|No, budget left| G
    I -->|Exhausted or insufficient state evidence| K
```

**Promote a proved candidate.** Among 53 eligible originals without either proof or refutation, 32 were unsupported, 11 inconclusive, nine invalid and one only bounded. Only two tasks had proved alternatives, four candidates altogether. Both originals contained an `initial` block and the importer excluded them. This says nothing about whether their outputs were wrong. The runner rechecked the spec agreement and candidate proofs, then ranked by existing Python agreement and slot. There was no original counterexample to replay. No additional candidates from the four historical repair archives existed for these 53 tasks.

**Ask the Verilog Agent to repair the design.** Eleven tasks had a reproduced discrepancy and no eligible replacement. Nine lacked any fully proved alternative, and two had proofs without the extra evidence required for a supplied state. Each request used ChipMATE-V-9B in BF16 at temperature 1.0, top-p 0.95, with an 8,192-token output ceiling. The first prompt includes the public requirement, original code, concrete counterexample and paired Python observation when available. Starting at call two the prompt includes the frozen Lean function. Each newly refuted proposal supplies the next diagnostic. Byte-identical RTL is skipped. Every approved candidate must have a full proof and reproduce the expected output on every accumulated witness. A supplied-state witness also needs the [previous corroboration checks](../arb_replay/README.md).

**Detailed feedback.** After five calls we continued only the nine tasks without a full new proof. A further five calls start from the original RTL with earlier counterexamples, differing bit positions and, as applicable, the Lean predictions after each edge or the truth table of a small combinational specification. A new candidate must also fix the first batch's discrepancies. The original submissions and specifications never change. The 1/3/5/10 comparison measures this schedule, including the prompt changes. The second batch was designed after examining verification failures and before black-box grading.

## Audit

The [first batch](choices.json) and [continuation](trace.json) were replayed offline with the same requests, generated artifacts and decisions before grading. An initial replay omitted temporary parent directories. After fixing directory creation, rerunning from the 55 cached responses reproduced all 371 file hashes and all 297 decisions. No responses were resampled. All unchanged submissions reuse their frozen control verdicts. The separate evaluator regraded the two promoted candidates and scored each new fully proved, replay-correct design by task and RTL digest. The [diagnostic verdicts](outcomes.json) for withheld designs cannot select a candidate. No agent received a golden implementation, benchmark testbench or official verdict.

The [summary](summary.json) and all rates can be recomputed from the sanitized archives. From `experiments/lean_rtl` run the following commands.

```sh
python3 -B results/arb_fresh/scores.py
python3 -B -m unittest -q test_arb_fresh test_arb_replay test_proof_priority
```

With the private frozen V+P and formal verification archives and the original toolchain, the sequence to generate, replay and grade is below. Only generation requires the model server. Use a new private run directory and separate result paths for a new sample.

```sh
python3 -B arb_fresh.py
python3 -B arb_fresh.py --replay
python3 -B arb_trace.py
python3 -B arb_trace.py --replay
python3 -B arb_fresh_grade.py
python3 -B results/arb_fresh/scores.py --write
```
