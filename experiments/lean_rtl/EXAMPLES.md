# Independent examples and explicit state for Lean verification

## Question and scope

Can better specification examples and a stateful formalization change the functional pass rate **without generating any new Verilog or Python**? Reuse the [four-suite study](LOOP.md) and all its original candidate hashes. The primary comparison uses the existing V+P feedback loop, up to three rounds of three pairs. The secondary comparison uses the first three candidates only. No benchmark implementation, official test, or scoring verdict is available to the generation or verification stages.

```mermaid
flowchart TD
  Q[Public requirements and ports] --> A[A · original syntax demonstration]
  Q --> B[B · three independent teaching examples]
  B --> C[C · add explicit state on clocked tasks]
  Q --> C
  V[Fixed V+P candidates] --> I[Import to Lean and replay on native RTL]
  I --> F[Check the same obligation on each candidate]
  A --> F
  B --> F
  C --> F
  F -->|Replayed counterexample and proved replacement| S[Select an existing candidate]
  F -->|Insufficient evidence| K[Keep previous selection]
  S --> Z[Freeze all selections]
  K --> Z
  Z --> E[Join identical designs to the previous black-box batch]
```

### 9. Matched control A

Use Inkling-2-Mini for both mathematical readings with distinct prompts, two seeds, a 3,072-token limit per request and one format or type retry. Use the original syntax guide and byte-split demonstration. Replay the prior 141 tasks only after matching the complete request and response hash. Generate fresh Inkling controls on VerilogEval V2. Its prior experiment used Inkling-2-Mini plus Goedel-Prover-V3. Report that historical selection separately. Preserve the original public-law normalization, proof search, replay and decision rules.

### 10. Example replacement B

Keep A's setup and replace the one worked demonstration with three selected by interface type and vocabulary. The [lesson bank](examples_bank.py) was written independently for this experiment. Each lesson combines several operations under a fictional requirement. Exclude matched public behavior even with changed port names, constants or widths. Check all descriptions against the 297 public questions for shared six-word phrases and review the nearest functional families. Check each example exhaustively in Lean against an independently written finite calculation. These precautions cannot guarantee semantic disjointness from arbitrary natural language or establish what a model saw during training.

### 11. Examples plus state C

Retain B's selections and add an independent transition check on each clocked interface. Reuse B unchanged on combinational tasks. Each of two extra readings maps a packed private state and inputs to the next state and post-edge outputs. Use three [state lessons](examples_state.py) per question. The prism task replaces an initial bell draft because one visible bit of the draft reduces to a common toggle. No bell prompt is submitted. Retain the same per-call settings and one retry. C uses more inference than B.

The [new importer](examples_import.py) reads supported single-clock register transitions using the existing process frontend and LiveHD expression primitives. It can represent a register bank, including small memories encoded as registers, and one consistent asynchronous reset. It abstains on unsupported RAM cells, multiple clocks and mixed reset controls. No synthesis, timing or area optimization is performed. Validate a translation on native RTL over eight 16-edge traces. Count only a Lean proof as a mathematical certificate.

- An **unbounded** proof establishes equality of the entire transition and all finite output traces from the same arbitrary packed starting state. When a reset is specified, separately check independence from prior state at its assertion. A reset-free comparison requires directly observable state for replay.
- A **bounded** proof covers every input sequence of four rising edges starting with reset asserted, from independent arbitrary initial states. An asserted asynchronous reset is replayed on the original RTL. The trace theorem covers sampled edges only. Bounded proofs never authorize a switch.
- Require two mutually proved specification readings with a consistent reset, a Lean refutation reproduced on native RTL, and an unbounded certificate on the replacement. For prose-only state obligations require at least two frozen Python references to corroborate the witness. Never change a fully proved incumbent, trade explicit initialization, or select on a translation failure. Retain B if no replacement qualifies. Python remains the executable reference and tie-breaker.

## Evaluation

The [old pool](results/lean_select/README.md) has 297 questions and 1,097 distinct nonempty task/design pairs. Freeze decisions and their evidence before joining to the previous categorical black-box results by task, index and original design digest. No new benchmark stimuli are needed for unchanged submissions. Reject incomplete archives and any selection of the one ungraded compiler crash. The same tasks were used in development, so the comparison is exploratory. Results are paired single-submission rates, with all tasks in each denominator.

## Separate limit check

High truncation was visible while the initial clocked jobs were running. Before joining any scores, preselect the first ten clocked IDs per suite sorted by SHA-256 of `state-cap-v1/` plus the ID. Reissue C's first reading, seed 830, with exactly one request field changed from 3,072 to 8,192 maximum tokens. Measure output truncation and type checking on these 40 questions. Never use the longer answers for proof selection or functional rates.

## Running the comparisons

Run the following once in `experiments/lean_rtl` with the previous private trajectory, public-only inputs, local Lean tools and pinned Inkling endpoint. Each stage retains a private manifest. Do not overwrite the previous run or use a scored folder for generation. The three generation jobs can run on separate endpoints with `I_PORTS` set per process. The proof stages for A and B also require an endpoint to request tactics. C uses deterministic Lean proof templates for its additional checks.

```sh
python3 -B examples_run.py A
python3 -B examples_run.py B
python3 -B examples_run.py C
python3 -B examples_limit.py
python3 -B examples_fixed.py A
python3 -B examples_fixed.py B
python3 -B examples_temporal.py
python3 -B examples_freeze.py
python3 -B examples_export.py
python3 -B results/lean_examples/scores.py --write
```

The [public archive](results/lean_examples/README.md) supports independent score recomputation without a GPU, model outputs or benchmark files.
