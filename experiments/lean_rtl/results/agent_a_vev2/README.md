# Superseded VerilogEval pilot

**Historical run only.** In this pilot the parser missed some named Lean errors such as `error(lean.synthInstanceFailed)` and returned a later diagnostic. This affected nine initial Goedel compilation failures. The [four-model experiment](../agent_a/README.md) reran every repair with the corrected parser. The commands below refer to the original pilot checkout at commit `b23a796`.

Goedel-Prover-V3 BF16 ran one trajectory per task on all 156 VerilogEval V2 tasks. A trajectory stops at the **first successful RTL export** or after five total attempts. We freeze the selection before running any golden simulation. The functional rate counts tasks whose selected design passes the original ChipMATE tests. Both rates use all 156 tasks as the denominator, including unfinished designs. Early stops carry forward.

| Total rounds allowed | Resampling RTL export | Agent A RTL export | Resampling functional | Agent A functional |
|---:|---:|---:|---:|---:|
| 1 | 66.67% | 66.67% | 34.62% | 34.62% |
| 2 | 80.13% | 84.62% | 38.46% | 39.10% |
| 3 | 85.90% | 87.18% | 40.38% | 39.74% |
| 4 | 88.46% | 91.03% | 40.38% | 39.74% |
| 5 | 89.10% | 91.67% | 40.38% | 39.74% |

At five rounds, Agent A exported four more designs and passed one fewer task than resampling. One task passed only with feedback, two only with resampling. A single run cannot establish a reliable functional advantage for either approach. Rounds four and five added seven exports and no functional successes. The longest passing Agent A answer used 439 output tokens.

## How the comparison works

Both policies start with the same 156 saved seed-0 answers from the [tutorial run](../sparkle_tutorial_8192/README.md). Agent A recompiles these answers and makes up to four additional model calls per task. Each repair receives the original prompt with all four tutorial examples, the preceding answer (shortened if necessary) and diagnostics from the expression checker, Lean compiler or port adapter. A truncated answer receives a request for a shorter implementation. There is no Python model or functional feedback. The reference body, testbench and verdicts stay out of the prompts. All decisions to stop use only the candidate build.

The control reads the [independent samples](../sparkle_tutorial_8192/goedel.csv) in order, stopping at the first emitted RTL even when that design later fails simulation. This differs from pass@5, which counts any successful sample. Both policies use seeds 0–4, temperature 1.0, top-p 0.95, top-k 20, thinking disabled and an 8,192-token output limit per call. Agent A used 266 calls including the saved first round, with 111,480 output tokens. The control used 279 calls and 176,802 output tokens. These figures exclude input costs, which include the extra feedback context for Agent A.

The fixed adapter connects the generated signals to the declared ports, handles the implicit clock and splits the packed result in the requested order. Functional simulation checks circuit behavior separately. Of 52 initially unexportable answers, 39 reached RTL after repair. Eight passed and 31 produced mismatches. All eight new passes began as expression-check failures. Of the 20 initial Lean compilation failures, 13 reached RTL and none passed. The [three known Icarus incompatibilities](../sparkle/README.md#verilogeval-v2-compatibility) remain failures. All 110 repair attempts were independently rechecked and all 143 selected designs were simulated again with identical verdicts.

## Reproduction

From `experiments/lean_rtl`, use Python 3.11 or later for the offline [record](attempts.csv) and [summary](summary.json) check.

```bash
python3 -BS agent_a_report.py
```

To run a new experiment, use the [Sparkle setup](../../README.md#prepare-a-fresh-run) and a complete private Goedel BF16 tutorial run at `runs/sparkle/tutorial-8192/bf16_all`. Keep the same checkout and model configuration. The first step only recompiles initial answers. Only the repair step needs the model endpoint. The score step runs the original VerilogEval testbenches after all trajectories are frozen.

```bash
python3 -B test_agent_a.py
python3 -B agent_a.py prepare
python3 -B agent_a.py repair --workers 36
python3 -B agent_a.py score --workers 10
python3 -BS agent_a_report.py --export runs/agent_a/goedel_vev2 --dir runs/agent_a/offline_report
```

Use a separate `--out` for a different round limit or a fresh run. The comparison script expects the five-round protocol. Generated answers, local paths, model weights and compiler logs stay in private storage.
