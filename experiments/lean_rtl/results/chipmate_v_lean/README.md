# ChipMATE-V-9B with the original name filter

The original adapter rejected the identifier `RefModule` even if the candidate defined that module itself. The Verilog and Lean pair had 186 missing submissions across 297 tasks. These rates include those failures.

| Suite | First candidate | With Lean reference |
|---|---:|---:|
| VerilogEval V2 | 0.00% | 0.00% |
| RTLLM V2 | 66.67% | 66.67% |
| ChipBench-SC | 0.00% | 0.00% |
| CVDP | 25.64% | 35.90% |
| All tasks | 14.14% | 16.84% |

See the [name compatibility run](../chipmate_v_compat/README.md) for the separate comparison, sampling settings, limitations and reproduction commands. Both sets of candidates were frozen before benchmark scoring. To verify this archive alone, run `python3 -B chipmate_v_report.py --public` from `experiments/lean_rtl`.
