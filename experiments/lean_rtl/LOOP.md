# Counterexample-guided three-agent loop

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
