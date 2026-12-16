# Functional pass rates

Each workflow makes one final submission per task. Missing submissions and timeouts count as failures. The combined rate weights each of the 297 tasks equally. ChipBench-SC uses the 30 self-contained tasks and functional checks only.

| Workflow | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 · extended math agent | 50.00% | 24.24% | 16.67% | 19.23% | 35.69% |
| Goedel-Prover-V3 · plan and review | 52.56% | 27.27% | 13.33% | 21.79% | 37.71% |
| Qwen3.5-9B · first candidate | 57.69% | 33.33% | 23.33% | 10.26% | 39.06% |
| Qwen3.5-9B + Qwen3.5-9B (Python) | 65.38% | 45.45% | 33.33% | 26.92% | 49.83% |
| Qwen3.5-9B + Goedel-Prover-V3 (Lean) | 67.95% | 42.42% | 30.00% | 30.77% | 51.52% |

The two Goedel-Prover-V3 BF16 design workflows compile Lean to RTL through Sparkle. The extended math agent uses the archived selections. Plan and review reuses the completed VerilogEval run and adds the other three suites.

## Changing the reference agent

The paired experiment used ChipMATE prompts and cross-verification policy with base Qwen3.5-9B for Verilog and Python because the fine-tuned ChipMATE weights were unavailable.

With Qwen3.5-9B generating Verilog, the Lean reference gained 15 tasks and lost 10 relative to Python. The combined change was +1.68 percentage points (two-sided exact McNemar p = 0.4244).

Both the reference language and model changed. This comparison measures their joint effect on a single run per task. Agreement between the two agents does not count as a benchmark pass.

## VerilogEval V2 cross-check

The main table uses ChipMATE simulation. These rates use the [NVlabs testbenches](https://github.com/NVlabs/verilog-eval/tree/c498220d0a52248f8e3fdffe279075215bde2da6/dataset_spec-to-rtl) on the same 156 tasks and selected designs. They are reported separately.

| Workflow | NVlabs VerilogEval V2 |
|---|---:|
| Goedel-Prover-V3 · plan and review | 51.28% |
| Qwen3.5-9B · first candidate | 57.05% |
| Qwen3.5-9B + Qwen3.5-9B (Python) | 67.95% |
| Qwen3.5-9B + Goedel-Prover-V3 (Lean) | 69.87% |

[Task-level verdicts](tasks.csv) use the suffix `_nvlabs` for supplemental scores.
