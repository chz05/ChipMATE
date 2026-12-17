# Formal verification with fixed Verilog and Python agents

## Revised protocol before evaluation

The only experimental change is the **Lean verifier**. Use the same 297 public requirements from VerilogEval V2 (156), RTLLM V2 (33), ChipBench-SC (30) and CVDP cid003 (78). No edits to the two generators, their calls, the simulation protocol or submitted RTL. Output choices must point into the baseline's own frozen candidate list. No model can access benchmark references, tests or verdicts.

```mermaid
flowchart TD
  S[Public specification] --> V[Unchanged ChipMATE-V-9B]
  S --> P[Unchanged ChipMATE-P-9B reference]
  V --> A[Original V+P simulation and selection]
  P --> A
  A --> B[Freeze all original candidates and choices]
  B --> C[Baseline submission]
  S --> L[Lean agent formalizes obligations]
  B --> D[Import original candidates into Lean]
  L --> F[Prove or find a counterexample]
  D --> F
  F -->|Replayed violation| R[Check next existing candidate]
  R --> F
  F -->|Certified alternative| G[Select among original candidates]
  F -->|Inconclusive| K[Keep original choice]
  C --> Z[Freeze and score all policies together]
  G --> Z
  K --> Z
```

1. **Original V+P.** Reuse the first study's 156 frozen V+P selections, byte for byte, and apply its same three-by-three comparison to the other suites. No new Verilog responses in this comparison. The Python models generate test predictions.
2. **Original V+P with Lean.** The verifier can only choose among the same three submissions. The incumbent wins in the absence of evidence. Require a concrete, replayed violation of an independently fixed obligation and a proof for a replacement. A port declaration mismatch is a structural violation. Never replace a design for being hard to import. Preserve startup behavior.
3. **Existing iterative V+P.** As a separate control, call the repository's unchanged Python trajectory routine. It can stop early or run three rounds of three pairs. Reuse identical first responses. Its built-in feedback is exclusively from the unmodified simulation routine. It never receives anything from Lean.
4. **Existing iterative V+P with Lean.** Apply the same verifier to the already frozen trajectory. No extra model call to V or P is allowed. This measures how candidate diversity limits the verifier.

For diagnosis, score every distinct native candidate in the same black-box batch after freezing all policies. Report the fraction of tasks with at least one passing candidate as a hindsight upper bound only. Split losses into missing correct candidates and selection errors. Report formal coverage separately. This is an exploratory experiment on previously used tasks. The complete VerilogEval study used the NVlabs evaluator, so we retain that evaluator for continuity. Other suites use the existing ChipMATE functional evaluators.

## Implementation of the fixed-pool comparison

**6. First three candidates.** [Freeze V+P](select_base.py) once. The first comparison uses the 3×3 Python agreement scores. [Build requirements](select_spec.py) from the question and ports alone. On VerilogEval use the archived Inkling-2-Mini and Goedel-Prover-V3 readings. Elsewhere use two independent prompts to Inkling-2-Mini, with separate seeds, no shared history and at most one syntax retry each. They can have correlated errors. Use a checked whole-domain equality between the readings or a complete explicit table, bit equation or transition relation parsed from the public text. A single typed reading is diagnostic only.

**7. Existing trajectory.** Run the same [verifier](select_verify.py) on every distinct original RTL in the unmodified three-round trajectory. Both comparisons use the same verification evidence. A response repeated verbatim in one task is checked and scored once. The two comparisons use different baseline selectors. Compare each with its own control.

For each candidate, check the declared port names, directions and widths at default parameters. A private copy may rename the top or specialize simple parameter declarations, subject to matching simulation on the original stimulus. Import the binary function or visible output-state transition and have Lean check universal equality. A proved step is lifted to all finite traces starting at a common arbitrary state. These claims assume correct translation and a faithful formal specification. Replay is exhaustive up to eight input and state bits and sampled above that. No claim covers X/Z behavior, hidden state, initial values or general asynchronous logic.

A full switch needs both a witnessed violation and a proved replacement. A prose-only disagreement additionally needs two Python references agreeing with the formal specification at the witness. For structural ports and explicit asynchronous reset values only, check the corresponding narrower theorem on both candidates. The reset check extracts directly wired reset constants from process lowering, without logic synthesis, and replays the assertion edge. These local certificates are never counted as full equivalence. Avoid changes involving explicit initialization or a proved incumbent. Break ties by full certificate, original Python predictions and then candidate order. Reject alternatives that fail to run on the baseline stimulus.

**8. Diagnostic waveform check.** For fully specified consecutive transitions in public waveform tables, check the finite conjunction in Lean and replay it on native RTL. This check cannot trigger a switch. The [freeze](select_freeze.py) records these diagnostics and commits to the original candidate bytes, four selections, fixed tools and all proof records before any [black-box scoring](loop_score.py).

## Superseded pilot, excluded from every comparison below

The following protocol preceded the decision to leave both original agents untouched. The four additional Verilog retries and the proposed feedback to V are **excluded**. They have no effect on task selection, formal feedback, rankings, scores or upper bounds. The pilot was never graded.

## Decision rules before grading

Use the 156 public VerilogEval V2 tasks and the same three ChipMATE-V-9B responses and three ChipMATE-P-9B responses per task as the [first study](TRI_AGENT.md). Start every branch from the frozen V+P selection. Do not load the previous grades. This is an exploratory follow-up on a familiar suite. We developed the obligation parsers after inspecting public requirement formats and model disagreements. Do not interpret the result as a held-out estimate.

```mermaid
flowchart TD
  T[Public text and ports] --> P[ChipMATE-P · executable Python references]
  T --> V[ChipMATE-V · native RTL]
  T --> L[Lean agent · independent specification and explicit requirements]
  P --> S[Simulate and rank candidates]
  V --> S
  S --> C[Translate selected RTL]
  C --> F[Lean checks universal equivalence]
  L --> F
  F -->|Concrete violation on native RTL| R[Give Verilog agent the obligation and witness]
  R --> N[New native RTL]
  N --> B[Run Python checks and reprove]
  B -->|New witness and budget left| R
  B -->|Proved| A[Rank admissible designs with Python]
  B -->|No certificate| K[Keep incumbent]
  F -->|No actionable violation| K
  A --> Z[Freeze policies together]
  K --> Z
  Z --> Q[Isolated benchmark evaluation]
```

**6 · Stronger V+P control.** Compare every original V with all three Python references. When the incumbent lacks even one full trace match or its port declarations disagree, give V up to four new attempts with Python diagnostics. Require an improved score and a complete matching Python reference on both the original trace and a fresh trace. Preserve initialization, restrict unsupported interfaces and keep the old design on a tie. The unchanged original V+P submission is also scored.

**7 · Formal selection.** Use the same V candidates, with no extra V calls. Keep a proved incumbent. A replacement for an observed violation must satisfy the complete Lean goal. Rank certified candidates using Python. Retain the incumbent if proof search or importing fails. For tasks without actionable formal evidence, retain the control with Python retries.

**8 · Formal feedback.** On actionable disagreements, give V up to four targeted revisions *instead of* the four Python-only retries. Include explicit mathematical requirements and a concrete counterexample. Retry on a new counterexample or a build diagnostic. Require a fresh universal certificate. Otherwise follow the same fallback and ranking rules as attempt 7. No changes just to make a design easier to import.

Python models stay frozen and serve exclusively as executable references. Lean proves equality on all modeled binary inputs or visible-state transitions. It can refute a proposed circuit or a proposed mathematical interpretation. A failing tactic gives no evidence of a bug. Where public text specifies an unambiguous table, transition relation or bit equation, independently normalize that obligation before looking at the design. For free-form text, require a proof of agreement between the two independently generated interpretations plus Python corroboration at a reproduced witness. A contradiction between Python and an explicit public law is recorded. A Python vote cannot create a proof. Do not expose benchmark tests, golden designs or scores to any model. Submit native RTL only after all choices are locked.
