# Lean repair with targeted checks

On the same 297 tasks, **the strict policy gained two passes over V+P and lost none**. A second policy gained three and lost none. All the gains came from selecting better candidates already produced in the [previous repair study](../cegis/README.md). No new Verilog completion was selected.

| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Previous Lean repair | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Guarded repair | 83.33% | 78.79% | 43.33% | 37.18% | 66.67% |
| Guarded repair with witness exception | 83.33% | 78.79% | 43.33% | 38.46% | 67.00% |

Each rate counts one final native Verilog submission per task. The four denominators are 156, 33, 30 and 78. Overall is weighted by task count. The two original methods each passed 196 tasks, with different failures. The strict policy passed 198 and the exception policy passed 199. These are exploratory comparisons on the development set. The design was informed by its [earlier failures](../../CEGIS_DIAGNOSIS.md), including the prior state-relation experiment. A separate test set is needed to estimate generalization.

## What changed

1. Keep the original ChipMATE-V-9B and ChipMATE-P-9B histories, selection algorithm and weights fixed. The Lean agent uses Inkling-2-Mini to fill missing formal specifications using only the public question and interface. The two readings use separate requests but can repeat the same mistake.
2. Reproduce counterexamples on native RTL. If the specifications predict different outputs at a checked input, retain V+P. Otherwise recheck a previously certified or partially certified repair first. Then try other V+P candidates that clear all known examples. If needed, ask the unchanged Verilog model for up to three additional proposals, with distinct counterexamples and different derivation instructions. Skip repeated RTL.
3. Require **two full Lean proofs**, the same reset assumptions and successful native replay of all accumulated counterexamples. When the initial proof covers only four cycles, infer a possible state correspondence and ask Lean to prove initialization, preservation and equality for every finite input trace from reset. A bounded result alone cannot authorize a change.
4. For combinational designs, probe discrepancies and public numeric literals, their neighbours and low-byte truncations. Reject any change that loses a previously matching complete output on these probes. For clocked designs, use the native trace replays and the paired simulation check.
5. **Strict** requires no decrease in the original Python partner's agreement on 1,000 samples. **Witness exception** additionally permits a decrease only if the Python partner and both Lean specifications agree on the expected output at every original counterexample. All proof and replay requirements remain in force. A failed gate retains the original. Both policies were fixed before scoring.

## Where the difference came from

| Task | Decision |
|---|---|
| VerilogEval 069 | Keep the earlier Boolean truth-table repair. Both specifications prove it and all eight inputs match the table. |
| VerilogEval 106 | Retain the original. Both formalizations dropped a high byte of the key code. The original 1,000 samples missed the error, but 8 of 13 directed inputs exposed a regression against Python. This prevents a loss relative to the previous loop. |
| ChipBench-SC 002 | Accept a repair that eliminates an extra cycle of detection latency. The state correspondence proof covers arbitrary trace lengths. |
| CVDP convolutional encoder | Only the exception policy accepts this repair. Python and both readings agree on the reset counterexample. Aggregate agreement falls from 75.9% to 74.3%. The repaired output passes the independent evaluation. |
| CVDP three-bit palindrome | A new second reading enables the previous repair to pass both proofs. Both the original and the replacement pass the external evaluation. |

The strict policy keeps the original aggregate check. The exception changed only one decision in this run. A single favorable observation does not establish that relaxing the check is generally safe.

## Coverage and limits

The parent screened all 297 submissions. We revisited its 31 repair trajectories and 54 further tasks without a usable specification. The remaining 212 submissions stayed fixed. Of the 54, eight now had two usable readings, five had one and 41 still had none. Among those eight, two original designs proved against both readings, three checks were inconclusive, two failed import and one failed initial validation. None supplied a new confirmed counterexample.

There were 110 missing reading slots, including two missing second readings. We tried the normal chat interface and a text-prefilled completion independently. Each sent 108 requests and skipped two for context length. For each slot we preferred a well-typed chat result, then the text result. A narrow formatting repair can add fences or restore a unique reset name explicitly referenced in the expression, preserving the supplied polarity. The chat path hit its token limit 77 times. The text path hit it once but produced 86 initially invalid answers. Three readings became usable after formatting. The two methods used 784,710 completion tokens in total.

The new repair branch made 41 Verilog requests across 14 tasks, using 29,758 tokens beyond the historical run. Thirteen alternatives reached both complete proofs, including three from the original candidate pool and one new completion. Python and targeted checks rejected all four of those pool or new alternatives. All replacements were previously generated repairs. The next priority is improving formalizations and conversion coverage before spending more on repeated edits.

A theorem relates the imported binary circuit and the supplied mathematical specification. It does not certify the natural-language interpretation, the importer, or behavior outside the modeled clock, reset and input assumptions. Python is an executable reference and supplies no proof.

## Reproduction and audit

[Decisions](tasks.csv) · [Counts and changed tasks](summary.json) · [Run hashes and requests](manifest.json) · [Public recomputation](scores.py)

Run `python3 -B scores.py` here to verify the public archive against the previous CSV. The `reason` column refers to the strict policy. The separate replacement flags record each policy's decision. The source and proofs columns describe a fully proved alternative, even when rejected. Blank spec counts indicate unchanged tasks outside the 85 rechecks. Requests, source code generated by models, raw witnesses and private paths are excluded.

Full reproduction requires the previous private runs, the same local tools and checkpoints, and separate authenticated endpoints in `I_PORTS` and `V_PORTS`. Run these commands from the experiment directory. The generation path reads the public question and header files and ungraded model artifacts. The scorer requires a successful replay of all 297 decisions. It reuses baseline grades only for unchanged submissions and sends all four distinct replacements to the existing black-box evaluator. No benchmark reference, testbench or verdict enters generation or candidate selection.

```sh
python3 -B cegis_all_run.py --replay
python3 -B guarded_specs.py
python3 -B guarded_direct.py
python3 -B guarded_run.py
python3 -B guarded_run.py --replay
python3 -B guarded_score.py
python3 -B results/guarded_cegis/export.py
python3 -B results/guarded_cegis/scores.py
```

The exporter checks this archived run byte-for-byte. Fresh inference may differ and requires a separate archive. The public CSV supports rate recomputation without executing the private proofs.
