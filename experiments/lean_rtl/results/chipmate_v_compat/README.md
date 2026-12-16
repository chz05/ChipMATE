# ChipMATE-V-9B with Goedel-Prover-V3

**The pair passed 67.34% of all tasks after normalizing top-level names.** Taking the first Verilog candidate passed 64.65%. The earlier Qwen3.5-9B and Goedel pair passed 51.52%. The unchanged input filter produced 16.84% because it rejected many module declarations. Both evaluations are archived separately.

| Suite | Qwen + Lean | V-9B first | V-9B + Lean |
|---|---:|---:|---:|
| VerilogEval V2 | 67.95% | 87.18% | 85.90% |
| RTLLM V2 | 42.42% | 66.67% | 66.67% |
| ChipBench-SC | 30.00% | 46.67% | 53.33% |
| CVDP | 30.77% | 25.64% | 35.90% |
| All tasks | 51.52% | 64.65% | 67.34% |

Relative to the first candidate, cross-checking, selection and repair gained 18 passes and lost 10. The net difference was +2.69 percentage points. This control also changes the number of candidates. A paired two-sided exact McNemar test gives p = 0.185. Relative to Qwen + Lean the difference was +15.82 points, with 58 gains and 11 losses. This comparison includes a change of Verilog model.

## What does agreement measure?

Goedel wrote an executable Lean reference. Each output port contributes one comparison per vector, regardless of width. Undefined outputs never earn a match. The two generated programs agreed on every comparison for 189 tasks. Of those, 17 failed benchmark scoring. Thirteen had output mismatches, three failed compilation and one encountered a testbench incompatibility. Another 28 passed without perfect internal agreement.

Only 870 of 1,659 pairs produced two comparable traces. The generation limit affected 542 Lean responses and one Verilog response. Truncation and simulation failures can overlap. The measured gain includes candidate selection and retries, so this run cannot isolate the effect of the reference language.

We reranked the same candidate pool by counting a row as correct only when every output matched. There was only one output port on 164 tasks. An exact winner or an all-zero trajectory cannot change the final selection under this rule either. Of the remaining tasks, [11 selected different RTL](joint_outputs.csv). We simulated all 11 alternatives. None passed under either selection, so the aggregate rate stayed at 67.34%. This analysis held prior feedback fixed. Regenerating the feedback and candidates could give a different result.

A better test of Lean's proof capabilities would check an explicit property against a faithful model of the submitted RTL. This experiment used executable checks only.

## How the two runs differ

The [original adapter](../../mate_sim.py) rejects the reserved name `RefModule` anywhere in a candidate. The requested top name was `TopModule` on VerilogEval and ChipBench. All 468 first-turn VerilogEval responses and all 90 first-turn ChipBench responses declared their own `RefModule`. The name did not occur in their first-turn prompts. This observation alone cannot establish what the models saw during training.

ChipMATE itself [normalizes a candidate's module name before simulation](../../../../chipmate/cross_verify.py#L317). We therefore kept the [original results](../chipmate_v_lean/README.md) and added a separate compatibility run. We decided on the change during generation and froze both sets of choices before benchmark scoring. The change only accepts a single self-declared top and an optional matching end label. It renames that declaration to the requested top and applies the original checks again. An external reference, ambiguous declaration or additional use of the reserved name still fails. We changed no circuit equations or testbenches.

- The compatibility run re-evaluated 187 tasks. It shared all first-round responses with the original run. Later requests were shared only if the complete prompt, settings, seed and model matched. In total 2,676 requests were reused and 642 required new responses.
- Running the same name check over the 1,815 saved Qwen Verilog candidates would change none of them. Their benchmark verdicts come from the [earlier study](../agent_study/tasks.csv). The original Qwen setup disabled thinking. ChipMATE-V uses its default generation template, so the comparison includes the template setting.
- The fine-tuned Verilog agent and the Lean agent receive the public requirements, interface, their own previous attempt and a short discrepancy report. Each round tests three pairs on 1,000 common input vectors. For a clocked circuit there are four warmup edges before scoring outputs. An exact match ends the loop. Otherwise the best pair feeds the next round, up to three rounds. The highest positive agreement wins, with the original fallback for ties and zero agreement.
- The first-candidate control takes the first Verilog answer before filtering by cross-check score or receiving feedback. Both controls use the same name handling as their paired run. We do not invoke a Python reference agent, a theorem prover or synthesis. Only the selected Verilog enters the benchmark harness. We report functional verdicts with one submission per task and count missing submissions and timeouts as failures.

## How to verify

From `experiments/lean_rtl`, recompute both result summaries from the public CSVs without loading model weights.

```bash
python3 -B chipmate_v_report.py --public
python3 -B chipmate_v_report.py --public --compat
```

The generation archive and service credentials remain private. To reproduce the experiment, use the [paired setup](../../AGENT_STUDY.md) with local V and L endpoints as specified below. A new model run may produce different answers. Both arms need their own fresh directories.

| Role | BF16 checkpoint | Revision |
|---|---|---|
| Verilog | [core12345/ChipMATE-V-9B](https://huggingface.co/core12345/ChipMATE-V-9B) | `3f3b66e96077801d8420058b407bccb6bf522eb8` |
| Lean | [PrincetonPLI/Goedel-Prover-V3](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3) | `a3c768ef80fa584bee63777bc68eecaf6c0858ca` |

Use `V_PORTS` and `L_PORTS` with vLLM 0.19.0, context 32,768, temperature 1, top-p 0.95 and at most 4,096 generated tokens per call. Goedel thinking is disabled. For text-only ChipMATE-V inference, our installed loader did not recognize the serialized class `TokenizersBackend`. In a separate tokenizer directory, we used the original files and changed only the class label in `tokenizer_config.json` to `PreTrainedTokenizerFast`. Both serving replicas produced exactly the same token IDs as the checkpoint's tokenizer on all 297 first-round prompts. Neither the weights nor the chat template changed.

```bash
set -e
python3 -B chipmate_v_lean.py check
python3 -Bu chipmate_v_lean.py generate --workers 96
python3 -Bu chipmate_v_compat.py generate
for variant in chipmate_v_lean chipmate_v_compat; do
  for arm in first lean; do
    python3 -Bu study_score.py --single --out "runs/$variant/$arm" --workers 22
  done
done
python3 -B chipmate_v_report.py --write
python3 -B chipmate_v_compat.py export
python3 -B paired_agreement.py chipmate
python3 -B chipmate_v_compat.py agreement
python3 -B score_joint_outputs.py evaluate
python3 -B score_joint_outputs.py export
python3 -B score_joint_outputs.py check
```

We used `--wait-for-source` to start compatibility work as each original task completed. A sequential run can omit that flag. The checks reconstruct prompts, response identities, choices and scoring hashes. The agreement diagnostic re-simulates positive candidate pairs on multi-output tasks without a perfect match. The old Qwen diagnostic also needs its private paired generation archive.
