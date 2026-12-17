# Incremental formal verification on fixed ChipMATE candidates

This is a follow-up to the [independent-example experiment](EXAMPLES.md). Its 297 choices, public inputs, task order and all ChipMATE-V-9B and ChipMATE-P-9B artifacts are pinned. The verifier uses Inkling-2-Mini. No new Verilog or Python agents are called. We compare one native submission per task using the iterative candidate pool. The study is exploratory on previously evaluated tasks.

## Where feedback goes

```mermaid
flowchart TD
  Q["Public requirements and ports"]
  subgraph VP["V + P loop · previously run and now frozen"]
    V["Generate 3 pairs of Verilog and Python"] --> T{"Best pair agrees on all tests<br/>or third round reached?"}
    T -->|"No · return each side's own feedback"| V
    T -->|"Yes"| K["Keep the native RTL pool, Python references<br/>and previously selected design"]
  end
  Q --> V
  Q --> L["Lean writes two independent specifications"]
  L --> R["Retry each missing clipped reading once at 16k"]
  R --> S{"Still no state spec<br/>on a clocked task?"}
  S -->|Yes| D["Layout and reset → state update → outputs"]
  S -->|No| A["Type check Spec.lean and compare readings"]
  D --> A
  K --> I["Import Circuit.lean and replay on original RTL"]
  I -->|"Unsupported"| J["Try the guarded importer once"]
  I -->|"Replayed"| P{"Lean proof of equivalence"}
  J -->|"Replayed"| P
  A --> P
  J -->|"Unresolved"| H["Keep incumbent"]
  P -->|"Proved or inconclusive"| H
  P -->|"Counterexample"| X["Reproduce on native RTL and consult Python"]
  K -. "Frozen references" .-> X
  X -->|"At least two support the spec"| F{"Existing proved alternative<br/>and all switch conditions satisfied?"}
  X -->|"At least two support the RTL<br/>and revision is allowed"| M["Revise the spec once and get a blind second reading"]
  M -->|"Both agree · recheck current RTL once"| P
  M -->|"Disagree or budget exhausted"| H
  X -->|"Ambiguous or replay failed"| H
  F -->|Yes| N["Select the proved alternative"]
  F -->|No| H
  H --> Z["Freeze one native design per task"]
  N --> Z
  Z --> O["Match archived official outcomes by task and RTL hash"]
```

The first loop is historical. All later stages add evidence to the fixed selection. The diagram shows the path for one question; each applicable stage checks the original candidates and may retain the incumbent. A completed proof protects the incumbent. A missing specification, unresolved import or failed repair cannot force a change. The benchmark result has no return edge.

## Order of operations

1. **Longer specification requests.** When a mathematical reading is still missing and at least one earlier request for that reading ended at the 3,072-token cap, repeat its first clipped request once. Only the maximum changes to 16,384. Reuse successes. The 408 requests cover both visible and explicit-state formulations. Reject clipped rescues. The original budget for proposing a proof tactic remains unchanged.
2. **Decompose the remaining state specifications.** On every clocked task with no accepted explicit state reading after step 1, try two independent readings. Each has up to three calls of at most 16,384 tokens. Describe state fields and reset, express the transition, then express outputs as a function of the post-edge state and held inputs. The latter two requests see the same checked layout. They cannot see each other's code. The runner checks both types and assembles a single transition. Only the screened fictional examples are used.
3. **Extend import.** Keep the original importers and the prior evidence. On previously unresolved designs, try guarded case and selection operations in both the visible and explicit state importers, plus a separate sampled reset check. Reject ambiguous rewrites. Validate imported functions on native simulations, then ask Lean to check the same equivalence theorem. Reset-specific evidence may block a risky replacement but cannot promote one. Four sampled edges cannot authorize a switch.
4. **Attribute counterexamples.** Recover previously missed solver assignments and reproduce them on the original circuit. Consult only the already frozen Python reference models at a concrete discrepancy. A corroborated specification may support a switch to an existing proved candidate. When Python corroborates the current RTL instead, only the Lean side can revisit its interpretation. Require a second independent reading and renewed proof to count such a revision. Ambiguity keeps the previous choice. Never fit a specification by copying a Python or RTL program.

Decisions are cumulative. Each new decision needs a replayed refutation of the incumbent, corroborating readings, independent support from two Python references on the witness, and an unbounded Lean certificate for the replacement on that same obligation. Never trade away a fully proved choice. Do not promote a design based on tests alone. The candidate and specification remain separate trust boundaries. A proof covers equivalence of the two mathematical functions under the stated assumptions. Translation, reset semantics outside the sampled edges and interpretation of the prose remain limitations.

No scoring or benchmark feedback is available to generation or to the selection loop. Freeze the four stages before matching identical Verilog hashes to archived official black-box outcomes. Report each stage, including negative findings. Record total and incremental specifications, proofs, candidate switches, gains and losses. Increasing the output budget is an adaptive retry experiment and the later stages spend additional calls.

## What changed after verification

One final [layout check](upgrade_layout.py) preserved relative indentation in multiline Lean expressions during replay. The theorem used the original definitions verbatim. This recovered four more proofs on selected designs without changing any decision. [Results, limits and reproduction](results/lean_upgrade/README.md)
