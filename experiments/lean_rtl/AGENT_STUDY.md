# Plan and review, then paired reference agents

[Functional results](results/agent_study/RESULTS.md) · [Per-task verdicts](results/agent_study/tasks.csv) · [中文简报](../../report.md)

## Goedel-Prover-V3 BF16 as the designer

Use the [environment and VerilogEval instructions](README.md) for the first 156 tasks. The same planning, Sparkle implementation and joint Lean/RTL review policy applies to the other 141 tasks. The preparation step exports only the public requirements and interface. A complete replay rebuilds every decision from stored responses and freezes the chosen designs before offline evaluation.

```bash
python3 -B plan_review_more.py prepare
python3 -Bu plan_review_more.py generate --workers 48
python3 -Bu plan_review_more.py replay --workers 16
python3 -Bu study_score.py --out runs/plan_review_more/goedel --workers 32
python3 -B study_summary.py
```

To split generation over identical replicas, run one process per endpoint with its own `VLLM_PORT`, the same `--parts N` and a distinct `--rank` from 0 to N−1. Keep the partition count fixed when resuming.

## Goedel-Prover-V3 BF16 as an executable reference

The design agent writes Verilog directly. We compare ChipMATE's Python reference with a Lean 4 function that takes one row of inputs plus state, then returns updated state and outputs. Both references run over the same deterministic sequence. Lean needs no Sparkle compiler in this role. The reference agent sees the public specification, interface, its own previous code and discrepancy reports. The design agent gets its own code and feedback. Benchmark results stay outside the loop.

Each task has three shared initial RTL candidates. Both arms independently generate three references and pair by index. A turn ends after testing the pairs on 1,000 random inputs. The best pair supplies feedback to both agents in that arm. An exact match stops the trajectory. Otherwise up to two further turns are available. The highest agreement wins, with the earlier design retained on positive ties. ChipMATE's zero-score fallback uses the last pair and keeps its most recent usable RTL. The first shared candidate also goes to the offline scorer as a control.

The adapter uses parsed default widths, a common interface declaration, a single inferred clock and ChipMATE's reset heuristics. It gives **both** references the four warmup edges driven in the RTL harness, including in the absence of a reset. It compares post-edge unsigned output values. Unknowns and missing values cannot earn agreement. Checks cover only these stimuli and the chosen single-clock interpretation. Functional scoring uses the original benchmark harnesses.

### Reproduction

Run on Linux x86-64 with GCC, Landlock, seccomp, Icarus, Python 3.11+ and Lean 4.36.0. The isolation helper uses the distribution Python and standard library for generated Python. Set `LEAN_BIN` to the absolute Lean executable from `elan which lean` in the pinned Sparkle checkout. Use a private workspace and put `TMPDIR`, `TMP` and `TEMP` on a volume with sufficient free space. Isolation limits subprocess resources and file access. Use a dedicated machine or VM for untrusted workloads.

Use local, authenticated OpenAI-compatible vLLM services with the model names and BF16 revisions in [paired_agents.py](paired_agents.py), context length 32,768 or larger. Set `VLLM_KEY_FILE` to a private key file. Each port variable takes one localhost port or a comma-separated list of replicas. Set `L_PORTS` for Goedel. For fine-tuned agents set `V_PORTS` and `P_PORTS` and omit `--base`. For the shared Qwen3.5-9B base model set `Q_PORTS` and use `--base`. The latter setting keeps the ChipMATE prompts and selection rule. Goedel and base Qwen use the non-thinking template. The output limit is 4,096 tokens at temperature 1 and top-p 0.95. Each task has one trajectory per arm. These rates use a different protocol from the paper's repeated pass@k estimates.

```bash
python3 -B -m unittest isolated_test test_lean_reference test_paired_agents
python3 -Bu paired_agents.py --base
python3 -B paired_audit.py
for arm in first python lean; do
  python3 -Bu study_score.py --single --out "runs/paired_agents/$arm" \
    --dataset work/verilog-eval/dataset_spec-to-rtl
done
python3 -B study_summary.py --paired
python3 -B study_diagnostics.py
```

The two sets of generation commands use separate output directories. Within a paired run, a manifest binds the model identities, prompts, harness source and sampling settings. Resume only with the same configuration. Store any alternative experiment under a different `--out`. Keep all private questions, prompts and responses under `runs/`. The public summary contains task IDs and verdicts.
