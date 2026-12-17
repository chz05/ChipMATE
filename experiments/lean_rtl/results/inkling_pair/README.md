# ChipMATE-V-9B with Inkling-2-Mini

**Inkling reached 66.67% on the 297 tasks.** It finished 0.67 percentage points behind Goedel and 2.02 points above taking the first Verilog candidate.

| Suite | First Verilog | With Goedel | With Inkling |
|---|---:|---:|---:|
| VerilogEval V2 | 87.18% | 85.90% | 86.54% |
| RTLLM V2 | 66.67% | 66.67% | 72.73% |
| ChipBench-SC | 46.67% | 53.33% | 43.33% |
| CVDP cid003 | 25.64% | 35.90% | 33.33% |
| All tasks | 64.65% | 67.34% | 66.67% |

Compared with Goedel, nine tasks gained a pass and eleven lost one. The two-sided exact McNemar p-value was 0.824. This single run gives little evidence of an overall advantage for either model. The 164 tasks with identical RTL received identical verdicts. Three CVDP simulations hit the 300-second timeout and counted as failures.

## What changed

We reused the same 891 first-round Verilog responses from [ChipMATE-V-9B + Goedel](../chipmate_v_compat/README.md). Inkling wrote an executable Lean model for each candidate. Its first-round user messages, seeds and sampling parameters matched Goedel's. Subsequent responses from both agents were generated with the new feedback. Each round compared three pairs on 1,000 shared inputs. Exact agreement stopped the loop. Otherwise the highest positive agreement across at most three rounds selected one native Verilog submission, with the original fallback when none scored above zero. Benchmark scores and reference RTL were unavailable to the agents.

The primary comparison uses the ChipMATE functional harness across all 297 tasks. VerilogEval uses ChipMATE's generated testbench. Each task contributes one verdict. This measures the full selection and repair process, including the different model templates and serving stacks. It does not measure theorem proving or independent pass@5 sampling.

- [ChipMATE-V-9B](https://huggingface.co/core12345/ChipMATE-V-9B/tree/3f3b66e96077801d8420058b407bccb6bf522eb8) ran in BF16 on vLLM 0.19.0.
- [Inkling-2-Mini](https://huggingface.co/thinkingmachines/Inkling-2-Mini/tree/5703cc202c340ac1bfcaa761345d5fd4cfc1d21c) used the original NVFP4/MXFP8 checkpoint on H100 with vLLM 0.35.0, the Inkling parser, a 32,768-token context and no speculative decoding. FlashInfer sampling failed its startup check, so we used the native sampler throughout. Requests used temperature 1.0, top-p 0.95 and at most 4,096 completion tokens. Inkling's minimum effort setting still allows reasoning tokens.
- Icarus 11 crashed compiling the frozen CVDP `sync_lifo` candidate. The unmodified CVDP harness returned `compile_fail` on repeat, and pyslang 10.0.0 independently found three calls to `$bits` without an argument. The [compiler check](../../inkling_compile_check.py) verifies that exact candidate and preserves the failure. The RTL, testbench and denominator stayed unchanged.

## Output budget

On the 891 matched starting prompts, Inkling reached the output cap 40.85% of the time, compared with 23.01% for Goedel. Across all rounds, 1,074 of 1,734 Inkling responses hit the cap. None of those yielded an extractable Lean function. The two programs produced comparable traces for 609 pairs. On 91 tasks the selector never saw positive agreement and used its fallback, versus 20 with Goedel. In [first_round.csv](first_round.csv), length and empty count first-round responses per task. The fallback flag covers the entire trajectory.

We separately regenerated only the first Inkling reference per CVDP task with seed 51 and an 8,192-token limit. A runnable reference returned the required outputs on every test input. We did not check those outputs for correctness or use them to select Verilog.

| CVDP first reference | 4,096 tokens | 8,192 tokens |
|---|---:|---:|
| Reached the token limit | 67.95% | 47.44% |
| Empty response body | 66.67% | 44.87% |
| Ran successfully | 29.49% | 52.56% |

All references that ran at 4,096 also ran at 8,192. This [separate diagnostic](cvdp_limit.csv) cannot establish a change in benchmark pass rate.

## Verification

From `experiments/lean_rtl`, run `python3 -B inkling_report.py` to recompute the archived summary without model access. [Task verdicts](tasks.csv) and [summary](summary.json) contain no generated source or private responses.

The generation commands require the original private first-round cache and paired evaluation environment. Set `V_PORTS` and `L_PORTS` for the respective servers. The CVDP diagnostic expects a single Inkling port. Run the compiler check only when the scoring guard stops at the documented candidate, then resume scoring with the same command.

```bash
python3 -B inkling_pair.py check
python3 -Bu inkling_pair.py generate --workers 96
python3 -B inkling_pair.py audit
python3 -Bu inkling_limit.py generate
python3 -B inkling_limit.py compare
python3 -Bu study_score.py --single --out runs/inkling_pair/lean --workers 48
# Only for the reproducible sync_lifo interruption
python3 -B inkling_compile_check.py
python3 -Bu study_score.py --single --out runs/inkling_pair/lean --workers 32
python3 -B inkling_report.py --export
```
