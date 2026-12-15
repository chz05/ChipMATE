# Benchmark data

Run the following commands from `experiments/lean_rtl` in a ChipMATE checkout with Python 3.10 or newer. Data preparation uses the standard library and makes no model calls.

```bash
python3 prepare_data.py
python3 prepare_data.py --check
```

The first command checks installed files, then looks for missing files in `~/LeanRTL/data`. For anything still missing it downloads the pinned upstream versions. It verifies all hashes before creating any data files. Existing files with different hashes cause an error. The second command only reads the installed files and fails if any required file is absent or changed.

To reuse an existing local data tree without downloading anything, use the following command. Pass the directory containing `rtllm/`, `chipbench/`, and `cvdp/`.

```bash
python3 prepare_data.py --offline --local /path/to/LeanRTL/data
```

Add `--dry-run` to validate sources without installing them. Only metadata belongs in version control. Keep downloaded prompts, reference implementations, testbenches and harnesses local. Upstream license files are restored alongside the datasets. Scores reflect the following 297 problems.

## VerilogEval V2

All 156 problems come from the repository's existing `examples/verilogeval_v2.jsonl`. The evaluation applies the ChipMATE rewording function when it builds a prompt. The [ChipMATE version used for the experiment](https://github.com/zhongkaiyu/ChipMATE/tree/d94087b5159aea482648b26398a2ffb164246671) supplies the four scoring modules and rewording code. Their digests and the input digest are in `data/lock.json`.

## RTLLM V2

The [RTLLM v2.0 source](https://github.com/hkust-zhiyao/RTLLM/tree/41b26896e33b536940116a975626455eed3de65e) supplies 50 specification and reference pairs. The private ChipMATE task list is unavailable. The selected 33 are a reconstruction using the released testbench generator's eligibility check on unmodified upstream references. The other 17 appear as a separate list in `data/rtllm/manifest.json` and do not contribute to the score. Each digest covers the raw description bytes, one zero byte and the raw reference bytes. The script restores the required files under `data/rtllm/source/`.

## ChipBench-SC

The [pinned ChipBench revision](https://github.com/zhongkaiyu/ChipBench/tree/d9354fb0d73390eeb5c98c3d40056ea8a43d17f7/Verilog%20Gen/dataset_self_contain) supplies the 30 self-contained tasks. The script verifies the 90 prompt, reference and test files and the problem list against `data/chipbench/version.json`. It records the revision in `data/chipbench/REVISION` and installs these files under `data/chipbench/Verilog Gen/dataset_self_contain/`. The experiment uses the public testbenches at that revision. The authors' private enhanced testbenches were unavailable.

## CVDP cid003

The [NVIDIA dataset](https://huggingface.co/datasets/nvidia/cvdp-benchmark-dataset/tree/5b807d945f6a99aa645f7e43a64a2115e281b4bf) provides the v1.1.0 nonagentic code-generation JSONL for open-source simulators. The adapter selects the 78 cid003 rows at runtime. These rows provide cocotb tests in place of golden RTL. The metadata in `data/cvdp/interfaces.txt` records top names, directions, bit widths and integer defaults transcribed from the specifications and cross-checked against the tests. It contains no implementation logic. Each test uses a single configuration. Where unspecified, the adapter assumes an error threshold of 1 for the QAM demapper, width 8 and depth 16 for the asynchronous FIFO, and a 32-bit performance counter. Some tests require specific internal signal names. Incompatibilities count as unsuccessful evaluations.
