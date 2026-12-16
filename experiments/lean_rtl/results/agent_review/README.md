# Sparkle with public-specification review

The four BF16 models each handle all 297 tasks. The policy allows at most ten model turns per task, including the saved first attempt and at most one self-review. The benchmark evaluates one final choice. Each suite includes tasks without a design, invalid answers, simulation failures and timeouts. The combined column weights each task equally.

<!-- agent-review-results -->

| BF16 model | Policy | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---|---:|---:|---:|---:|---:|
| [Goedel-Prover-V3](goedel.csv) | Agent A · up to 5 calls | 40.38% | 15.15% | 10.00% | 16.67% | 28.28% |
|  | Before review | 41.67% | 15.15% | 10.00% | 17.95% | 29.29% |
|  | After review | 42.95% | 15.15% | 13.33% | 17.95% | 30.30% |
| [Pythagoras-Prover-32B](pythagoras.csv) | Agent A · up to 5 calls | 27.56% | 12.12% | 3.33% | 10.26% | 18.86% |
|  | Before review | 30.77% | 15.15% | 6.67% | 11.54% | 21.55% |
|  | After review | 30.77% | 12.12% | 6.67% | 11.54% | 21.21% |
| [Seed-Coder-8B-Instruct](seed_coder.csv) | Agent A · up to 5 calls | 23.08% | 6.06% | 3.33% | 3.85% | 14.14% |
|  | Before review | 23.72% | 9.09% | 3.33% | 2.56% | 14.48% |
|  | After review | 23.72% | 9.09% | 3.33% | 2.56% | 14.48% |
| [OProver-32B](oprover.csv) | Agent A · up to 5 calls | 21.79% | 0.00% | 3.33% | 5.13% | 13.13% |
|  | Before review | 27.56% | 3.03% | 3.33% | 7.69% | 17.17% |
|  | After review | 26.92% | 3.03% | 3.33% | 7.69% | 16.84% |

<!-- agent-review-results -->

## How to compare the rows

Across 1,188 model–task pairs, the previous policy passed **18.60%**, the new candidates passed **20.62%** before review and the final designs passed **20.71%**. Of the 25 additional passing cases over the old run, 24 net gains were already present before review. Review corrected 13 failures and broke 12 previously passing designs. Goedel gained three cases in review, Pythagoras and OProver each lost one, and Seed-Coder was unchanged.

- **Agent A** uses the [archived five-call results](../agent_a/README.md) on the same questions. That policy stops at the first export.
- **Before review** scores the first buildable candidate from the new trajectory. This row includes the new retry budget, restart policy and Icarus check. It is a diagnostic measurement on the same trajectory.
- **After review** scores the frozen final selection. If the first candidate builds on the tenth turn, it is selected without review. When review is possible, a valid fix must rebuild successfully to replace that candidate.

The difference between the last two rows measures what changed during review on these runs. Comparing the first and last rows also includes the larger turn budget, different handling of repeated failures, standalone lint and generation variability. Each model ran a single trajectory per task.

All 13 gains started as output mismatches. Of the 12 losses, 11 ended in mismatches and one in a CVDP testbench error. For that last case, Goedel's `reverse_bits`, the testbench raised a formatting error while reporting a failed assertion. An independent Icarus check confirmed the regression. For input `0x00000001`, the original circuit returned the expected `0x80000000` and its replacement returned `0x00000001`. We kept the archived `tb_incompat` label. No timeout contributed to a gain or loss during review.

## Protocol

[Runner](../../agent_review.py) · [Setup](../../README.md#agent-with-specification-review) · [Design and references](../agent_a/CKTFORMALIZER.md) · [Dataset versions](../../DATA.md)

Every model starts with its own first answer from [the four-example Sparkle run](../sparkle_tutorial_8192/README.md). A failed build triggers a repair request with the last answer and compiler diagnostic. If that repair repeats the same answer or primary diagnostic, the next turn starts from the original public request. A build must pass the restricted Lean expression checks, Sparkle export, port adaptation and standalone Icarus elaboration.

The same model reviews the first buildable candidate using only the initial public request and the candidate Lean. Its checklist includes control logic, bit widths, reset, latency and whether required events can occur. A fix must include a trace, distinct expected and predicted results, and a complete Lean body. These checks establish format and buildability. The model can be wrong about either the requirement or the proposed repair. The script retains the original candidate on KEEP, UNKNOWN, malformed output or failed rebuild.

All models use BF16, temperature 1.0, top-p 0.95, top-k 20, up to 8,192 output tokens per turn, a 32,768-token context and seeds 0 through 9 in order. The request disables thinking. An archived first turn counts toward token and call totals. Models receive text only. Neither hidden tests nor reference implementations, simulation outcomes or synthesis metrics are available during generation.

## What the reviewer returned

There were 798 reviews, one per eligible trajectory. The parser retained the saved candidate on 356 invalid reviews. Only 29 of these reached the 8,192-token generation limit. Another 152 reviews explicitly chose KEEP, and none returned UNKNOWN. Of 290 structured FIX responses, 224 replacements passed all build checks. The rest reverted to the saved designs.

OProver had particularly poor format compliance. Of its 166 reviews, 164 were invalid, 15 of them truncated. One proposed correction failed the expression check and one was accepted. A low rate of accepted changes therefore tells us little about this model's ability to find logic errors when given a different response format.

The parser accepts one trace line, one expected result, one different predicted result and one fenced replacement body. Additional prose or a multi-line trace can invalidate a review. A replacement must contain the Lean body alone. Three structured fixes echoed a declaration and failed to build. The longest prompt used 12,573 tokens, leaving room for the full output allowance.

## Run verification

Seed-Coder and Pythagoras started with a parser that rejected a blank line between the ACTUAL line and the Lean block. Before scoring, we replayed every saved prompt and response from those two runs offline under the corrected parser. All 3,701 prompt and response pairs matched byte for byte. This changed the handling of one Seed-Coder response and 138 Pythagoras responses. Review is terminal, so this change could not affect any subsequent prompt. All four reported runs use the same final parser.

OProver used three replicas of the same verified BF16 checkpoint. Each of the other models used one. The number of live replicas changed as GPUs became available, so these runs do not provide a controlled latency comparison. Server completion counts matched the new responses on disk. Every first response matched its archived source. Prompt reconstruction and rechecking were performed offline.

Across 6,791 model turns, 1,188 first answers came from the tutorial run and 5,603 were new. We replayed 5,095 build checks on new answers, including attempted replacements. All reproduced the recorded stages and RTL hashes. All 795 repeated simulations of selected candidates agreed. We retained 21 CVDP timeouts on tests where the zero-output control also timed out. For the pre-review comparison we scored 218 replaced candidates separately and used six matching archived first-turn timeouts.

A follow-up replay checked both versions of all 224 accepted changes, including 90 cases where the first build succeeded on turn two or later. It also checked the 15 timeouts outside those pairs. All 463 simulations reproduced the archived verdicts. Eight pairs timed out on both sides. Across the replay, all 30 CVDP timeouts reached 300 seconds and the one ChipBench timeout reached 60 seconds.

We isolated two simulation timeouts in Seed-Coder designs. In separate Icarus probes, the CVDP dice roller and ChipBench vending machine both advanced normally with the input inactive. Asserting the button or coin input at 30 ns caused repeated internal changes at that same simulation time. Both circuits fed the updated value back into combinational logic without a register. Both model responses ended normally. This diagnosis applies to those two designs only.

## Recompute the results

The [manifest](manifest.json) records versions, settings, model identities, file hashes and validation counts. The [summary](summary.json) lists calls, tokens, decisions, failed fixes, functional verdicts, and the tasks gained or lost during review. Each CSV has one row per turn. The selected flag identifies the official submission. An unselected RTL row with a verdict is a saved candidate scored separately after choices were frozen. Raw answers and logs stay private.

From the repository root with Python 3.11 or newer, run the following offline.

```bash
python3 -BS experiments/lean_rtl/results/agent_review/scores.py --check
python3 -BS experiments/lean_rtl/results/agent_review/test_scores.py
```

The [Icarus and CVDP limitations](../sparkle/README.md#what-a-pass-means) still apply. All scores use the original benchmark verdicts. Functional success does not establish formal equivalence.
