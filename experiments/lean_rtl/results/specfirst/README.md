# Prove specification agreement before checking RTL

**The new loop passed 199 of 297 tasks (67.00%).** Every black-box outcome matched the previous repair policy. Compared with the frozen V+P baseline, three tasks changed from failure to pass and none regressed.

| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Guarded repair with witness exception | 83.33% | 78.79% | 43.33% | 38.46% | 67.00% |
| Specification-first repair | 83.33% | 78.79% | 43.33% | 38.46% | 67.00% |

Of five accepted replacements, four reused existing candidates. VerilogEval 069, ChipBench-SC 002 and the CVDP convolutional encoder account for the three gains. The CVDP palindrome passed with both designs.

The only newly generated replacement, VerilogEval 099, corrected a one-hot bit-index error. Both submissions received `compile_fail` in the black-box evaluation. In a separate [post-run check](onehot_check.py) derived from the public state diagram, both compiled with Icarus 11.0. The original read `y[6]` outside a six-bit vector and matched six of twelve legal transitions. The repair matched all twelve. This check cannot identify the cause of the black-box compilation failure. We retained the original scores.

## Where the loop stopped

The archive started with 207 pairs, 42 single readings and 48 tasks with neither reading. Of the pairs, 177 were already provably equivalent, 22 had a certified conflict and eight were inconclusive. Re-derivation recovered four conflicted pairs and supplied six new agreements where one reading was previously missing.

| Specification check | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | All |
|---|---:|---:|---:|---:|---:|
| Agreement proved | 128 | 16 | 16 | 27 | 187 |
| Missing a usable pair | 13 | 12 | 7 | 40 | 72 |
| Conflicting outputs | 14 | 4 | 6 | 6 | 30 |
| Inconclusive | 1 | 1 | 1 | 5 | 8 |

Of the 187 agreements, 58 used identical definitions. The other 129 used different expressions. The 242 new Lean responses yielded 48 usable readings. The restricted expression parser or Lean rejected 185, five lacked a usable reset, two reported unsupported behavior and two reached the token cap.

One task lacked a usable paired Python reference. Of the remaining 186 initial designs, 110 passed the full circuit proof, 32 were unsupported, 13 were inconclusive, seven failed preliminary checks and one had only a bounded proof. **23 produced a reproducible counterexample.** Ten exhausted the repair budget. Eight reached a full proof but failed the Python or targeted checks. Five replacements were accepted. All five started with an already equivalent pair. None of the ten recovered agreements produced a replacement.

The run made 31 new Verilog calls across 11 tasks, down from 41 in the previous experiment. This measures new Verilog requests only. It excludes specification generation and the cost of proving agreement.

## What ran

```mermaid
flowchart TD
    Q[Specification] --> P[Original ChipMATE V+P]
    Q --> A[Spec A]
    Q --> B[Spec B]
    A --> G{Lean proves A ≡ B?}
    B --> G
    G -->|Conflict, budget left| R[Re-derive from requirement and disputed input]
    R --> G
    G -->|Unresolved| K[Keep V+P]
    G -->|Yes| C[Import selected RTL as Circuit.lean]
    P --> C
    C --> T{Lean proves Circuit ≡ A?}
    T -->|Reproduced counterexample| V[Try another RTL or request a repair]
    V -->|Within budget| C
    V -->|Exhausted| K
    T -->|Inconclusive| K
    T -->|Yes| D{Replay and Python checks pass?}
    D -->|Yes| S[Keep verified RTL]
    D -->|No| K
```

- **Freeze the control.** The ChipMATE-V-9B submissions, candidate pools, ChipMATE-P-9B reference programs and the V+P selection algorithm stay fixed. Each task contributes one submission. The four suite sizes are 156, 33, 30 and 78. Overall weights every task equally.
- **Verify the readings first.** Start with ungraded Lean artifacts from the earlier experiments. For missing readings, Inkling-2-Mini gets up to two requests per task. On conflict it gets up to two further attempts. A certified disagreement supplies only the disputed inputs or trace, withholding predictions, other answers and RTL. Use the first pair for which Lean proves agreement. An unresolved conflict, missing pair, reset mismatch or inconclusive proof preserves V+P.
- **Verify each candidate against A only.** The accepted pair stays fixed throughout repair. Under identical input, state and timing assumptions, `Circuit ≡ A` and `A ≡ B` imply `Circuit ≡ B` by transitivity. The runner checks that the definition of A matches the agreement certificate. Visible-state designs use equality for all modeled inputs and previous outputs. Explicit-state designs require matching reset conditions and equality of output traces for every modeled length after reset. A finite simulation or bounded proof alone cannot authorize a replacement.
- **Repair only after reproducing a counterexample.** Check an eligible earlier repair and unused V+P candidates before asking ChipMATE-V-9B for up to three revisions. Each new model response has an 8,192-token cap. A replacement needs a complete proof, successful replay of the accumulated examples on native RTL and no regression in targeted checks. As in the previous witness policy, aggregate Python agreement may drop only if Python supported the Lean prediction on the original counterexample. Python cannot confer proof status.
- **Score after replay.** Both stages are frozen and replayed before evaluation. Only the offline black-box evaluator handles benchmark judgments. Generation and selection use no golden reference, hidden tests or benchmark verdicts. Unchanged submissions reuse the historical V+P verdict keyed by task and RTL digest. Every change is independently simulated.

Agreement checks consistency. Two derivations can produce identical formulas or share a misunderstanding. The theorem concerns the imported binary circuit under the stated assumptions. The RTL importer and the interpretation of natural language are outside that theorem. These are repeated development tasks, and coverage and candidate eligibility also changed since the [previous study](../guarded_cegis/README.md). The comparison cannot isolate the effect of eliminating one proof.

## Reproduction

[Per-task decisions](tasks.csv) · [Transitions and totals](summary.json) · [Hashes](manifest.json) · [Score checker](scores.py)

Run `python3 -B scores.py` in this directory to recompute the table and compare it with the prior archive. In the CSV, `initial` and `gate` describe specification agreement before and after re-derivation. `attempts` counts new Verilog requests. `proofs` is the method for the last candidate examined, including vetoed candidates. Only `replaced=1` indicates a changed submission.

Full replay needs the private frozen inputs, historical model responses and the same toolchain. Fresh generation also needs authenticated local endpoints in `I_PORTS` and `V_PORTS`. From the experiment directory, run the stages in order. Use a separate workspace for a new run because the exporter checks existing archive bytes.

```sh
python3 -B specfirst_specs.py
python3 -B specfirst_specs.py --replay
python3 -B specfirst_run.py
python3 -B specfirst_run.py --replay
python3 -B specfirst_score.py
python3 -B results/specfirst/export.py
python3 -B results/specfirst/scores.py
```
