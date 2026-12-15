# Four RTL benchmarks across three model families

All checkpoints received the same 297 specification prompts with five independent samples per task. The evaluator parsed CKTLean bodies, compiled accepted expressions with NL2Chip and simulated designs that emitted usable RTL. There was no repair loop. Pythagoras and Seed-Coder used BF16. Goedel FP8 is included once, excluding its replay.

## Functional results

Pass@1 is the fraction of all 1,485 samples that passed. Pass@5 counts tasks with at least one pass. All failures and timeouts stay in the denominator. Combined rates weight tasks equally.

| Model | RTL emitted | Passed samples | Pass@1 | Tasks solved | Pass@5 | Strict @1 | Strict @5 |
|---|---:|---:|---:|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](bf16_all/summary.json) | 623 | 279 | 18.79% | 96 | 32.32% | 18.45% | 31.65% |
| [Pythagoras-Prover-32B](pythagoras_bf16/summary.json) | 193 | 94 | 6.33% | 48 | 16.16% | 6.26% | 15.82% |
| [Seed-Coder-8B-Instruct](seed_coder_bf16/summary.json) | 122 | 48 | 3.23% | 24 | 8.08% | 3.16% | 7.74% |
| [Goedel-Prover-V3 FP8](fp8_all/summary.json) | 603 | 268 | 18.05% | 100 | 33.67% | 17.85% | 33.00% |

Each cell below shows pass@1 / pass@5. Strict scoring adds eight source-level requirements on ChipBench-SC. The other three suites have identical functional and strict rates.

| Suite | Tasks | Goedel-Prover-V3 BF16 | Pythagoras-Prover-32B | Seed-Coder-8B-Instruct | Goedel-Prover-V3 FP8 |
|---|---:|---:|---:|---:|---:|
| VerilogEval V2 | 156 | 30.64% / 48.08% | 10.38% / 24.36% | 5.90% / 14.10% | 29.49% / 51.28% |
| RTLLM V2 | 33 | 10.30% / 21.21% | 1.82% / 9.09% | 0.61% / 3.03% | 9.70% / 21.21% |
| ChipBench-SC | 30 | 4.00% / 10.00% | 0.67% / 3.33% | 0.67% / 3.33% | 3.33% / 10.00% |
| ChipBench-SC strict | 30 | 0.67% / 3.33% | 0.00% / 0.00% | 0.00% / 0.00% | 1.33% / 3.33% |
| CVDP cid003 | 78 | 4.36% / 14.10% | 2.31% / 7.69% | 0.00% / 0.00% | 4.36% / 12.82% |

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
