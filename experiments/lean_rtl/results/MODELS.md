# Four RTL benchmarks across three model families

All checkpoints received the same 297 specification prompts with five independent samples per task. The evaluator parsed CKTLean bodies, compiled accepted expressions with NL2Chip and simulated designs that emitted usable RTL. There was no repair loop. Pythagoras and Seed-Coder used BF16. Goedel FP8 is included once, excluding its replay.

## Functional results

Pass@1 counts tasks solved on the first attempt (seed 0 only). Pass@5 counts tasks solved at least once across seeds 0–4. Each rate uses the task count for its suite, or 297 for the combined results. All failures and timeouts stay in the denominator. Combined rates weight tasks equally.

| Model | Pass@1 | Pass@5 | Strict pass@1 | Strict pass@5 |
|---|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](bf16_all/summary.json) | 20.20% | 32.32% | 19.87% | 31.65% |
| [Pythagoras-Prover-32B](pythagoras_bf16/summary.json) | 2.36% | 16.16% | 2.02% | 15.82% |
| [Seed-Coder-8B-Instruct](seed_coder_bf16/summary.json) | 2.69% | 8.08% | 2.36% | 7.74% |
| [Goedel-Prover-V3 FP8](fp8_all/summary.json) | 18.18% | 33.67% | 18.18% | 33.00% |

Each cell below shows pass@1 / pass@5. Strict scoring adds eight source-level requirements on ChipBench-SC. The other three suites have identical functional and strict rates.

| Suite | Goedel-Prover-V3 BF16 | Pythagoras-Prover-32B | Seed-Coder-8B-Instruct | Goedel-Prover-V3 FP8 |
|---|---:|---:|---:|---:|
| VerilogEval V2 | 31.41% / 48.08% | 3.85% / 24.36% | 4.49% / 14.10% | 29.49% / 51.28% |
| RTLLM V2 | 15.15% / 21.21% | 0.00% / 9.09% | 0.00% / 3.03% | 12.12% / 21.21% |
| ChipBench-SC | 3.33% / 10.00% | 3.33% / 3.33% | 3.33% / 3.33% | 0.00% / 10.00% |
| ChipBench-SC strict | 0.00% / 3.33% | 0.00% / 0.00% | 0.00% / 0.00% | 0.00% / 3.33% |
| CVDP cid003 | 6.41% / 14.10% | 0.00% / 7.69% | 0.00% / 0.00% | 5.13% / 12.82% |

## Where samples stopped

The prompt asks for a function body. The parser rejects tokens outside its restricted vocabulary before invoking Lean. The def column counts the specific diagnostic `Unknown name: def` and is a subset of DSL rejections. These samples were never simulated. This count does not tell us how many would pass with a different parser.

| Model | Output limit | DSL rejection | Of those, def | Lean compile failure | Simulation mismatch | Timeout |
|---|---:|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 BF16 | 32 | 393 | 21 | 434 | 325 | 10 |
| Pythagoras-Prover-32B | 5 | 1187 | 877 | 98 | 91 | 5 |
| Seed-Coder-8B-Instruct | 7 | 1089 | 379 | 264 | 67 | 1 |
| Goedel-Prover-V3 FP8 | 42 | 382 | 25 | 452 | 313 | 10 |

These are selected failure categories. Full outcome counts are in the linked summaries. The diagnostic count and time measurements were taken from the original run directories.

## End-to-end efficiency

The runs used a single H100 80 GB, vLLM 0.19.0, 40 server sequences and 48 client workers. Wall time runs from dispatch through the last scored sample. It includes compilation, simulation and timeout waits, and excludes model download, server startup and post-run audits. The memory column is vLLM’s model loading measurement, excluding the serving cache.

| Model | Loaded GiB | Output tokens | Last answer (s) | Batch time | Samples/min | Seconds per solved task |
|---|---:|---:|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](timings/bf16_all.json) | 51.10 | 716,791 | 745.9 | 12m 59s | 114.4 | 8.1 |
| [Pythagoras-Prover-32B](timings/pythagoras_bf16.json) | 61.03 | 428,865 | 400.9 | 8m 32s | 174.0 | 10.7 |
| [Seed-Coder-8B-Instruct](timings/seed_coder_bf16.json) | 15.38 | 492,278 | 153.1 | 6m 00s | 247.5 | 15.0 |
| [Goedel-Prover-V3 FP8](timings/fp8_all.json) | 28.51 | 789,333 | 806.9 | 13m 58s | 106.3 | 8.4 |

Last answer is elapsed time from the first prompt file to the final response file, estimated from file timestamps. The runner interleaves inference with compilation and scoring. This interval includes any queueing or backpressure. Seconds per solved task divides the entire batch time by the number of functionally solved tasks. It is a throughput measure. Tokenizers and native chat templates differ. Completion lengths, server memory limits, compiler workload, timeout tails and host load can all affect elapsed time. Each checkpoint ran once.

## Task overlap

Functional pass@5 against Goedel BF16 on the same 297 tasks. Each cell counts tasks.

| Comparison | Both solved | Only comparison model | Only Goedel BF16 | Neither |
|---|---:|---:|---:|---:|
| Pythagoras-Prover-32B | 41 | 7 | 55 | 194 |
| Seed-Coder-8B-Instruct | 23 | 1 | 73 | 200 |
| Goedel-Prover-V3 FP8 | 87 | 13 | 9 | 188 |

See the [evaluation protocol and limitations](README.md#protocol-and-limits). The 33 RTLLM tasks were reconstructed using the published eligibility rule. Passing a testbench does not establish equivalence for all inputs. The scores describe these checkpoints under one constrained prompt and compiler.
