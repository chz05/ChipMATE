# Three agents for RTL design and verification

We separate three questions. What does the text require? Does the submitted design satisfy that mathematical interpretation? Does the design work in an independent simulation?

```mermaid
flowchart TD
    T[Public text and ports] --> V[ChipMATE-V-9B · Verilog]
    T --> P[ChipMATE-P-9B · Python model]
    T --> L[Lean prover · Spec.lean]
    V --> S[Simulation with Python]
    P --> S
    V --> C[RTL importer · Circuit.lean]
    C --> K[Lean checks Proof.lean]
    L --> K
    S --> R[Rank native RTL candidates]
    K -->|Proved or unknown| R
    K -->|Replayed counterexample| A[Revisit the text and replay in Python]
    A -->|RTL fault| V
    A -->|Specification fault| L
    A -->|Unclear| R
    R --> F[Freeze all submissions and proof status]
    F --> E[Independent black-box scoring]
```

## Protocol recorded before the first measurement

Start with the full VerilogEval V2 suite of 156 public descriptions. Use Goedel-Prover-V3 BF16 and Inkling-2-Mini in **separate** Lean arms with the same Verilog and Python candidates. Keep proof coverage, functional pass rate and the fraction passing both checks separate. An unproved design can enter the functional comparison but never counts as verified. Each policy submits at most one native design per task. Missing submissions stay in the denominator.

Only the public description and interface enter initial generation. No agent has tools, a benchmark testbench, reference RTL or grading feedback. Finish all policy decisions before invoking the separate evaluator. Never use its verdicts to change a submission. Preserve each revision and its decision rule.

### Attempt 1 · Verilog and Python control

Generate three Verilog implementations and three independent Python models per task. Reuse the exact ChipMATE-V-9B first responses from the earlier experiment after checking their requests. Compare every pair on the same 1,000 input rows after warmup. Count a row only when every output agrees. The most matches win, with earlier candidates breaking ties. Record the first Verilog candidate separately.

### Attempt 2 · Prove and select

Formalize the public text as a fixed-width Lean function before exposing any candidate to the prover. Retry malformed specifications with syntax or type diagnostics only. Import each distinct candidate with LiveHD or the Sparkle fallback. Replay the import against the original RTL. Ask the Lean agent for a proof of a fixed theorem quantifying **all** inputs. Check it with Lean and allow deterministic proof tactics as a fallback. A theorem cannot be edited by the model.

Keep the control choice when it is proved. Otherwise prefer a proved candidate supported by at least two complete Python traces. Rank eligible candidates by the control score. If none qualifies, retain the control and its actual proof status.

### Attempt 3 · Repair on evidence

A failed tactic is inconclusive. Require a concrete disagreement reproduced on the native RTL. Replay the witness in Python and ask the agents to derive the output again from the public text. Abstain on insufficient or conflicting evidence. Revisit the responsible artifact only. A revised RTL must satisfy the frozen specification and pass the simulation checks before replacement. A corrected specification gets a new version and does not count as fixing the RTL. Bound retries and preserve the previous selection on failure.

## Limits

For combinational logic the goal covers every bit-vector input. For a supported synchronous circuit it covers one step for every input and every prior visible state. Hidden state, unsupported clocks and failed imports remain outside the proof claim. The import is cross-checked exhaustively up to eight total input and state bits and sampled above that. This is a proof about the imported function and generated specification. Translation fidelity and interpretation of the text are separate questions.

### Attempt 4 · Request a design that the importer can represent

**Decision before grading.** Only 7 of 156 initial pools contain more than one distinct importable design. Re-ranking alone has little room to act. If a typed specification exists but the selected RTL could not be imported, the Verilog agent may propose up to two alternative implementations of the same public requirement. It receives its previous RTL and an import diagnostic, without the specification source or another agent's code. Unsupported internal state must not be silently discarded.

Re-import each alternative. Adopt it only with a new universal proof, two complete Python traces in support and no loss in the simulation score. Otherwise retain the prior choice. This arm measures the cost and benefit of obtaining an additional certificate. It cannot turn an unproved submission into a proof by changing its label.

### Attempt 5 · Let Python diagnose disagreements outside the proof coverage

**Decision before grading.** In the Inkling arm, 18 unproved, low-support selections have a disagreement with two Python models that agree throughout the first trace. A formal counterexample requires a successful import and a typed specification, so an import failure can leave the agents without any repair signal. Try a separate dynamic fallback in both arms.

Keep every proved RTL and abstain on unresolved Lean counterexamples. For the other unproved choices, if two valid Python models agree on the entire trace and disagree with the chosen RTL, show the Verilog agent the first mismatch and a short input history. Allow two attempts. Require the same two models to agree with the replacement on every output in the original 1,000 rows **and** a second 1,000-row trace generated with seed 4242. Reject a new Lean counterexample. If the original typed specification exists and import works, try the fixed theorem again. A dynamic repair without a proof stays unproved.

This is an exploratory policy. The decision used coverage and agreement statistics, without any benchmark verdicts. Report all policies, including unchanged selections.

### Attribution and safeguards

In attempt 3 both the Verilog and Lean agents must independently give the same diagnosis, a derivation and an expected value consistent with the witness. At least two executable Python models must agree with that value. For clocked circuits, use only observed transitions with matching prior outputs. Disagreement, missing evidence or an unobserved state leads to abstention. Try at most two revisions of the responsible artifact. An RTL replacement needs a proof, two complete Python matches and a nondecreasing total simulation score. A spec revision must reproduce the independently supported witness value, prove equality to the unchanged RTL and have two complete Python matches. Record its dependency on feedback.

For all attempts, a proof requires a Lean check of the original quantified goal. Agreement among simulations, diagnosis by a model and sampled replay alone cannot establish that claim.
