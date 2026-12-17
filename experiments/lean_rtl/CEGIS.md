# Repairing native RTL with Lean counterexamples

This experiment extends the [frozen V+P benchmark](LOOP.md). It preserves the two ChipMATE checkpoints and their original algorithm. A separate stage can ask the same Verilog model for new RTL. The earlier [verification-only experiment](UPGRADE.md) could only choose existing RTL.

The [four-suite follow-up](results/cegis/README.md) screens all 297 original decisions. It allows up to ten edits and uses 8,192 output tokens per Verilog call. The original pilot used a three-edit limit. [Conversion and proof failures](RTL_TO_LEAN_FAILURES.md) are documented separately.

## Repair loop

```mermaid
flowchart TD
  Q["Public requirements and interface"] --> VP["Run the original ChipMATE V+P algorithm"]
  Q --> A["Lean reading A"]
  Q --> B["Independent Lean reading B"]
  VP --> V["Keep original RTL and its exact Python partner"]
  A --> S["Freeze both specifications"]
  B --> S
  V --> T["Import current RTL as Circuit.lean and replay it"]
  S --> P{"Check circuit against each frozen spec in Lean"}
  T --> P
  P -->|"Counterexample from either reading"| R{"Reproduced on native RTL?"}
  R -->|"Yes, budget remains"| X["Run its Python partner and the other spec on the same inputs"]
  X --> F["Give V the requirement, current RTL, actual and expected outputs, and prior counterexamples"]
  F --> U["ChipMATE-V-9B revises RTL, up to ten edits"]
  U --> T
  P -->|"Two full proofs"| G{"Native replay passes old counterexamples and preserves V+P agreement?"}
  G -->|Yes| D["Keep proved native RTL"]
  G -->|No| H["Retain original V+P result"]
  P -->|"No proof and no confirmed counterexample"| H
  R -->|"No or budget exhausted"| H
  H --> E["Freeze choices before black-box grading"]
  D --> E
```

**One confirmed counterexample can trigger an edit.** Compare the original RTL output with the Lean prediction at the same input. For sequential logic, replay the exact sequence beginning with reset and compare the final post-edge output. Python can agree, disagree or be unable to answer. None of these outcomes prevents an edit. Divergent expectations are labeled and the model is told to resolve them from the public requirement. The original specification never follows the implementation.

**The original partner is identifiable.** Each round of V+P pairs three Verilog answers with three Python answers by index. Up to three rounds are available. The winner can come from any round. We retrieve its corresponding Python code by round and index, verify both hashes and reproduce the original per-output match rate on that round's 1,000 sampled inputs. Full sampled agreement was reached on 183 of 297 original tasks. It does not guarantee equivalence.

**Acceptance is separate.** A fresh design must have a full Lean theorem for each reading, with identical reset assumptions, and the native design must pass every accumulated counterexample. We also require the original pair's match rate not to decrease. This last condition is a conservative engineering guard and can block a correct repair when Python is wrong. It is not part of the mathematical proof. The proof applies to the translated two-state functions. Replay tests the trust boundary between the actual Verilog and those functions. For sequential circuits we check reset initialization and all sampled rising-edge steps. A short bounded trace, an unsupported import or the lack of a second valid specification cannot authorize replacement.

## What a counterexample looks like

Run [CounterexampleDemo.lean](CounterexampleDemo.lean) with Lean 4.36.0. A four-bit increment wraps at 15, while its specification saturates there. The file uses `#guard_msgs` to check this exact diagnostic from `bv_decide`.

```text
error: The prover found a counterexample, consider the following assignment:
x = 15#4
```

The assignment comes from the tactic. Two separate evaluations yield 0 for the circuit and 15 for the specification. After the edit, a new theorem establishes equivalence for every four-bit input. A solver timeout gives no such counterexample. For explicit state machines the runner can also discover a differing trace by execution, replay it on native RTL and certify the concrete discrepancy in Lean.

## Original eight-task pilot

The pilot was selected **before** adding matched-partner replay. It covers the eight tasks flagged as suspected RTL errors by the [previous experiment](results/lean_upgrade/README.md). That screen required support from two of three first-round Python programs. This limits the study to a preselected subset. The new trigger within that subset needs no Python vote. The original control is the iterative V+P submission on every task, including those without a repair attempt. No golden design, testbench, benchmark score, Python implementation or Lean implementation appears in a repair prompt.

[Reading preparation](cegis_readings.py) reuses frozen Inkling-2-Mini readings. Missing state readings get one independent layout / update / output attempt, then one direct retry on failure. For the combinational task with a public transition table, a fresh blind reading checks the earlier law-guided interpretation. The model sees no RTL, witness or other reading. A second typed reading can still disagree. Each edit uses the original ChipMATE-V-9B weights and sampling settings, with seeds 980–982. Three edits means up to four checked designs including the starting RTL. The model never gets benchmark feedback.

From the experiment directory, with the frozen earlier runs, tools and local inference endpoints available, use a new private `runs/cegis` directory.

```sh
python3 -B -m unittest -q test_cegis_loop test_cegis_partner test_cegis_state
python3 -B cegis_readings.py
python3 -B cegis_run.py
python3 -B cegis_run.py --replay
```

The [paired Python replay](cegis_partner.py), [repair loop](cegis_loop.py) and [state proof checker](cegis_state.py) are separate from grading. The final replay is an offline reproducibility audit using archived model replies. It does not spend extra model calls.
