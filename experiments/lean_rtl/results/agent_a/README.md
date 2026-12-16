# Sparkle Agent A across four benchmarks

Each BF16 model follows one trajectory per task. It has at most five rounds including the first answer. **Functional rate** is the percentage of tasks whose selected design passes the original benchmark. **RTL export rate** counts successful Sparkle export and port adaptation, regardless of the subsequent simulation result. A trajectory stops at its first RTL export. Unfinished tasks count as failures. There is no pass@5 selection in this experiment.

## Functional simulation

<!-- agent-a-results -->

| Model | Policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---|---:|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](goedel.csv) | First attempt | 34.62% | 12.12% | 6.67% | 7.69% | 22.22% |
|  | Resampling · up to 5 rounds | 40.38% | 15.15% | 6.67% | 11.54% | 26.60% |
|  | Agent A · up to 5 rounds | 40.38% | 15.15% | 10.00% | 16.67% | 28.28% |
| [Pythagoras-Prover-32B BF16](pythagoras.csv) | First attempt | 20.51% | 12.12% | 3.33% | 5.13% | 13.80% |
|  | Resampling · up to 5 rounds | 31.41% | 12.12% | 6.67% | 8.97% | 20.88% |
|  | Agent A · up to 5 rounds | 27.56% | 12.12% | 3.33% | 10.26% | 18.86% |
| [Seed-Coder-8B-Instruct BF16](seed_coder.csv) | First attempt | 18.59% | 3.03% | 3.33% | 1.28% | 10.77% |
|  | Resampling · up to 5 rounds | 22.44% | 3.03% | 3.33% | 3.85% | 13.47% |
|  | Agent A · up to 5 rounds | 23.08% | 6.06% | 3.33% | 3.85% | 14.14% |
| [OProver-32B BF16](oprover.csv) | First attempt | 9.62% | 0.00% | 3.33% | 2.56% | 6.06% |
|  | Resampling · up to 5 rounds | 21.15% | 3.03% | 3.33% | 6.41% | 13.47% |
|  | Agent A · up to 5 rounds | 21.79% | 0.00% | 3.33% | 5.13% | 13.13% |

<!-- agent-a-results -->

Each benchmark uses its full task count. The combined column gives equal weight to each of the 297 tasks. The [summary](summary.json) includes rates at every round, output token totals, calls, strict scores and the tasks gained and lost against resampling.

## What changed with feedback

Across all 1,188 model–task pairs, both five-round policies reached **18.60%** functional success, up from **13.22%** on the shared first attempt. Feedback gained 26 cases and lost 26 against resampling. Goedel and Seed-Coder gained overall, while Pythagoras and OProver lost ground. Each model followed one trajectory per task, so this run alone cannot establish a reliable ranking of repair policies.

The two policies used similar numbers of calls. Including the shared first attempts, feedback consumed 3,827 calls, 9.03 million input tokens and 2.35 million output tokens. Resampling consumed 3,801 calls, 7.29 million input tokens and 2.64 million output tokens. In the private responses, 8.87% of repairs repeated the immediately preceding answer verbatim after stripping outer whitespace, compared with 0.42% of resamples after the first attempt. Repeating a failed answer spends a round without changing the circuit.

Goedel illustrates why the comparison depends on the stopping rule. Its first answer passed on 22.22% of tasks. With up to five rounds, independent resampling until the first export reached 26.60% and compiler feedback reached 28.28%. The [independent pass@5](../sparkle_tutorial_8192/README.md) of 35.02% credits any passing answer, including later answers after an incorrect export. In 20 tasks a later sample passed after a first-round export that failed evaluation. Neither first-export policy revisited those tasks.

Goedel entered repair on 140 tasks. Of these, 95 reached RTL export, 18 passed simulation and 77 produced wrong outputs. Even perfect compilation would leave a separate problem of behavioral correctness. See [the XNOR example and the CktFormalizer comparison](CKTFORMALIZER.md) for a proposed follow-up using only the public specification. That follow-up is outside the results above.

## Why some simulations failed

As an offline check we ran `iverilog -g2012 -t null Design.sv` on every selected Agent A design without its testbench. All 661 passed this standalone check, including 411 with a functional mismatch. A standalone lint pass cannot detect a circuit that implements the wrong Boolean function or never asserts a required handshake.

All 15 CVDP simulation timeouts reached the [300-second evaluation limit](../../bench_cvdp.py#L125). The selected responses ended normally after 13 to 401 output tokens. The following counts refer to model–task pairs. The same problem can appear more than once.

- In 12 cases, generated RTL tied the required completion or handshake signals low. For example, OProver's sorter forwarded the input and never asserted `done`. The test waited for completion indefinitely.
- Goedel's clock divider selected a bit beyond the register width. The test waited for a rising edge on `clk_out`.
- Goedel and Pythagoras both reached the `perf_counters` overflow test. At its default width the test iterates 4,294,967,295 times, logging every cycle. Both runs were still advancing when stopped. A longer timeout could affect these cases, with no guarantee of a pass.

All timed-out designs remain failures. Output truncation has a separate `generation_limit` stage and happens before simulation.

## What the model sees

We use the same [questions, versions and evaluation protocols](../../DATA.md) as the [Sparkle tutorial run](../sparkle_tutorial_8192/README.md). Every trajectory starts with that run's saved seed-0 response. We recompile the initial answer and keep the four tutorial examples. The model can revise the answer only if the output was incomplete, the restricted expression check or Lean compilation failed, or Sparkle could not export and connect the RTL. The interface adapter connects the declared inputs, clock and packed outputs. Successful export says nothing about whether the circuit computes the required function.

Each [repair prompt](../../agent_a.py#L34) includes the original user prompt, the preceding attempt (shortened above 10,000 characters) and up to 1,800 characters of diagnostics. The parser includes named Lean errors such as `error(lean.synthInstanceFailed)`. All four models use the corrected parser, including the new Goedel VerilogEval run. No generated repair from the [pilot](../agent_a_vev2/README.md) was reused. No other agent, reference implementation, functional verdict, testbench trace or synthesis result supplies feedback.

Both policies use the same BF16 checkpoints, seeds 0–4, temperature 1.0, top-p 0.95, top-k 20 and 8,192 output tokens per call. Thinking is disabled in the request. The control reads the independent tutorial completions in seed order and stops at the first RTL export. Thus a later correct design cannot replace a selected incorrect one. Rates at earlier rounds follow from each trajectory's first export and the final simulation of that design. Both policies count all tasks at every round. Actual calls and token costs vary with early stopping.

OProver repair calls were distributed between two replicas of the same verified BF16 checkpoint. Each request ran once. The other models used one replica each. These runs measure correctness, without a controlled latency comparison.

## Verification

We checked every initial response against the tutorial run and reconstructed every repair prompt from the original prompt, prior response and diagnostic. Replaying the build checks on all 2,639 repair responses reproduced the recorded stages and RTL hashes. Repeat simulations agreed on all 646 Agent A and 663 control designs we retested. We checked the 15 Agent A and 17 control CVDP timeouts against elapsed time and the zero-output control instead of repeating those long tests.

The [manifest](manifest.json) records the model and toolchain information and hashes the archives. The CSVs contain only the task, round, build stage, token counts and separate functional and strict verdicts. The raw answers and compiler logs remain private. To recompute scores from both sets of CSVs, run these commands from the repository root with Python 3.11 or newer.

```bash
python3 -BS experiments/lean_rtl/results/agent_a/scores.py --check
python3 -BS experiments/lean_rtl/results/agent_a/test_scores.py
```

See the [model and evaluation instructions](../../README.md#agent-a-compiler-feedback) to generate and score a new run. With the matching private seed-0 responses, a scored five-round run can be checked and exported to a new file. For example, run this from `experiments/lean_rtl`.

```bash
python3 -B results/agent_a/export.py goedel runs/agent_a_all/goedel runs/agent_a_all/goedel-summary.csv
```

The [known Icarus and CVDP limitations](../sparkle/README.md#what-a-pass-means) apply here as well. Original verdicts are retained, including three VerilogEval tests with incompatible Icarus constructs. A separate [compatibility check](../../compat_audit.py) recovered only Seed-Coder's `Prob097_mux9to1v` in both policies. Nine CVDP tasks also pass with every output tied low. A benchmark pass only establishes that the supplied tests accepted the circuit.
