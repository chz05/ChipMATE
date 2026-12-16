# Lean proofs and counterexamples on three RTL benchmarks

**Adding proof checks and feedback raised functional pass rate from 27.66% to 29.08% in the matched comparison.** The earlier Verilog + Lean agent reached 33.33% on the same 141 tasks. The earlier agent used different reference functions and prompts. To measure the incremental change due to this proof policy, compare the two right-hand columns.

| Suite | Earlier Lean agent | BitVec random checks | BitVec with proofs and feedback |
|---|---:|---:|---:|
| RTLLM V2 | 42.42% | 42.42% | **45.45%** |
| ChipBench-SC | **30.00%** | 26.67% | 26.67% |
| CVDP | **30.77%** | 21.79% | 23.08% |
| All 141 tasks | **33.33%** | 27.66% | 29.08% |

Relative to the matched control, three tasks gained a pass and one lost a pass. Logical calls rose from 2,298 to 2,563 (+11.53%). With only four discordant verdicts and a single trajectory per task, the gain is uncertain (two-sided exact McNemar p = 0.625). All three gains were also passes for the earlier Lean agent.

- RTLLM `multi_8bit` passed after receiving a counterexample. On CVDP `serial_in_parallel_out_0004`, the agents received positive equivalence feedback without a counterexample. On `fsm_seq_detector`, the first two winning RTL candidates had simulator errors. The repair messages included the two-cycle scope note and simulator diagnostics, with no explicit proof verdict or counterexample. The overall gain cannot be attributed to counterexamples alone.
- CVDP `data_bus_controller` went from passing to no submission. The proof arm received a witness but failed to retain usable RTL.
- The proof arm had 45 compile failures, 34 functional mismatches, 19 missing submissions and two timeouts. CVDP `factorial` and `perf_counters` reached 300 seconds. Both also timed out in the [prior zero-output control](../sparkle/cvdp_zero.json). Of the 25 tasks where submitted RTL changed, we independently repeated 44 simulations with completed non-timeout verdicts and obtained the same result every time.

We recommend retaining the earlier agent as the default and testing proof feedback as an additional check on its candidates. The biggest gaps in this run were compilation, missing submissions and the inability of short traces to exercise some reset and timing behavior.

## Which signals helped?

The proof arm accepted 18 designs on the combination of a Lean equivalence proof and matching RTL tests. Of these, 16 passed benchmark scoring. The two failures illustrate the difference between bounded output agreement and full circuit correctness.

- On RTLLM `pe`, a diagnostic pulse after selection raised reset between clock edges. The selected accumulator held its previous value of 6 until reset was released. The specification requires clearing on reset assertion. Testing only stable inputs at rising edges missed this case.
- On CVDP `digital_dice_roller`, the specification describes an active-low `reset_n` but the interface names the port `reset`. The naming heuristic left it low in all 1,000 data cycles. The selected RTL treats low as reset. Replaying those inputs returned zero every time. This check provided no evidence about rolling the die.

The fixed formalization was usable on 76 tasks. One free-running clock generator had no suitable proof obligation. For the remaining 64, we classified the last attempt. Twelve hit the output limit, 17 failed expression filtering, 18 produced Lean syntax errors, and 17 had type or operator errors. Increasing the output cap alone would leave most of these failures unresolved.

There were 50 distinct witnesses across 36 tasks. In 31 tasks, at least one witness reached a later repair round. Neither an internal disagreement nor a change to RTL bytes counts as a benchmark gain. Across the study, 700 of 927 fresh Qwen responses and 382 of 1,585 fresh Goedel responses ended at the output limit. Qwen's first-round responses were reused, so all its fresh responses were repair attempts.

## What the two matched arms share

- The 33 RTLLM V2, 30 ChipBench-SC and 78 CVDP tasks are the same as in [the paired-agent study](../../AGENT_STUDY.md). We kept the 141 tasks separate from the [24-task VerilogEval pilot](../proof_pilot/README.md). Each task contributes one final submission per arm. No submission, simulation failure and timeout all count as failures.
- Qwen3.5-9B uses the ChipMATE template to generate Verilog. Goedel-Prover-V3 generates Lean functions. Both run in BF16 with thinking disabled, temperature 1, top-p 0.95 and an output cap of 4,096 tokens. Both arms reuse the same three initial Verilog responses and first-round Lean functions. An identical prompt with the same seed and model within a task reuses the same response. We ran one trajectory per arm, using three pairs per round for up to three rounds.
- On each pair we compare RTL with its executable Lean model over 1,000 generated vectors or cycles. A disagreement can trigger another round. Truth about the benchmark stays outside the loop. The control stops on exact agreement. Both arms retain the highest positive agreement as fallback, using ChipMATE's last available winner if all pairs score zero.
- For internal checks on 20 tasks, we used the port description's explicit active-low polarity in place of a name heuristic, including cases where reset prose elsewhere is ambiguous. The [port list](../../proof_resets.json) applies to both arms. Benchmark testbenches are unchanged. The historical agent used a different Lean representation, different prompts and the old reset heuristic.

## What the proof arm adds

A separate Goedel request sees the public requirement and ports and writes a fixed formalization. One retry is allowed for invalid expressions. If that fails, both arms use the control policy. When a pair has a valid Lean reference, a program-generated theorem uses Lean 4.36.0 `bv_decide` and its native LRAT checker to compare the **visible outputs of two Lean functions**. It cannot establish that either function interpreted the specification correctly. RTL is checked by simulation only.

| Tasks | Internal proof obligation |
|---|---|
| 31 combinational | Equality over all assignments to the input ports. |
| 109 clocked | Start each function with its own zero-initialized 1,024-bit state, apply the same four warmup edges, then compare both output words for all pairs of data inputs. Resets are held inactive during the two data cycles. |
| One free-running clock generator | Use simulation only. It stays in the denominator. |

For the 14 clocked tasks without variable data after reset, the two-cycle obligation covers just one fixed trace. The abstraction uses a single rising clock. It does not cover later states, mid-run resets, interleavings of independent clocks or both edges of a clock. A secondary clock may be treated as a data input. All models use default parameter values.

The proof arm replays a counterexample in both Lean functions and in runnable RTL. A clocked witness replays from the same initial conditions, independently of other witnesses. Disagreements can be sent back for repair. The first pair with a successful proof and exact RTL agreement on both random data and all known counterexamples is accepted. If proof is inconclusive without witnesses, an exact random match can stop the loop. At the budget limit, the random-agreement fallback may retain a disputed pair. This preserves the pilot's selection rule.

## Reproduction

Use the environment, pinned checkpoints and private inputs from the [paired base-model run](../../AGENT_STUDY.md). Set `LEAN_BIN` to Lean 4.36.0 with adjacent `cadical`, and set `Q_PORTS`, `L_PORTS` and `VLLM_KEY_FILE` for local generation. Put `TMPDIR`, `TMP` and `TEMP` on a volume with enough space. Run from `experiments/lean_rtl`.

```bash
python3 -B -m unittest test_proof_more test_proof_temporal test_proof_more_score test_proof_more_report
python3 -B proof_more.py prepare
python3 -Bu proof_more.py generate --workers 32
python3 -Bu proof_more.py replay --workers 48
python3 -Bu proof_more_score.py --out runs/proof_more --workers 36
python3 -B proof_more_report.py
```

Replay rebuilds the trajectories using saved responses, checks the proof decisions and freezes both arms. Only then does grading open the benchmark data. Equivalent submissions with the same task and identical bytes share a verdict. Historical grades are reusable only when the archived files, public results and evaluation protocol agree. CVDP keeps its 300-second timeout. The score is functional pass rate, including for ChipBench-SC.

The last command verifies the [task table](tasks.csv) and [summary](summary.json) against the private run. Use `--write` in a separate checkout to export a new run. Archives exclude prompts, model responses, generated code and testbench logs. Logical calls count reused responses in each arm as well as the proof arm's formalizations. `L` and `Q` count fresh requests to Goedel and Qwen, respectively. The suffix `_length` counts those reaching the output cap. Candidate-level proof counts include repeated pairs. `witnesses` counts distinct inputs or two-cycle traces per task. `changed` compares the submitted RTL bytes.
