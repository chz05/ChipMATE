# Lean to RTL evaluation

[Math specifications and independent Lean checks](results/property_all/README.md) · [Specification review](results/agent_review/README.md) · [Agent A compiler feedback](results/agent_a/README.md) · [Tutorial results · 8,192 tokens](results/sparkle_tutorial_8192/README.md) · [Sparkle baseline · 4,096 tokens](results/sparkle/README.md) · [Dataset sources and revisions](DATA.md) · [Historical CKTLean results](results/MODELS.md)

Each model implements digital circuits from natural-language specifications. The evaluator gives the model the public task, port declaration, and a fixed guide to supported Sparkle operations. It withholds reference implementations and tests. [Sparkle 0.2.2](https://github.com/Verilean/sparkle/tree/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5) on Lean 4.36.0 exports the accepted circuits as SystemVerilog. A fixed adapter connects each exported module to the requested ports for simulation with Icarus Verilog.

There are 156 VerilogEval V2, 33 RTLLM V2, 30 ChipBench-SC and 78 CVDP cid003 tasks. The independent sampling runs generate five answers per task without feedback or synthesis. Agent A uses one trajectory, stops at the first RTL export and reports functional rates at fixed round limits. **Pass@1** uses seed 0 alone, regardless of completion order. **Pass@5** counts tasks solved by any of seeds 0–4. Both use the number of tasks in that suite as the denominator, including failures. The combined score weights all 297 tasks equally. ChipMATE paper Table 1 retains its original estimator.

Functional simulation is the primary metric. ChipBench-SC also has a separate strict score for source-level constraints. The restricted language uses a single implicit clock and supports a subset of Lean. Passing these tests does not establish formal equivalence.

### Tutorial examples and output budget

The [tutorial run](results/sparkle_tutorial_8192/README.md) allows 8,192 output tokens and includes [four worked examples](sparkle_tutorial.py). The [baseline](results/sparkle/README.md) used the original guide alone and a 4,096-token limit. To reproduce the baseline inputs, use `--no-tutorial --max-tokens 4096`.

We adapted the [slicing and packing operations](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/docs/Tutorial.md#L926-L940), [four-operation ALU](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/docs/tutorial/md/Ch04_Modules.md#L150-L165), [pipelined multiply-add](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/docs/Tutorial.md#L499-L511) and [enabled counter with an odd flag](https://github.com/Verilean/sparkle/blob/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5/docs/Tutorial.md#L84-L94) from Sparkle's [Apache-2.0](LICENSE.sparkle) tutorials. All four examples use the same restricted function-body format as the tasks. We packed record fields into a single bit vector and added an explicit synchronous reset to the counter. Each prompt includes the same examples, independently of the task. The tests compile and simulate each body against a separate RTL reference.

### Handling echoed signatures

The prompt asks for the expression after `:=`. If the Sparkle expression checker stops at `Unknown name: def`, it accepts one fenced block that begins with the exact supplied declaration, including the port names, types and `:=`. The declaration must occur exactly once. The evaluator removes that prefix and runs the same restricted expression checker again. This step never calls the model, changes the logic or consults test outcomes. The original completion remains in the private run directory.

## Verify the Sparkle archive without a GPU

From this directory, use Python 3.11 or newer.

```bash
python3 results/sparkle/scores.py --check
python3 results/sparkle_tutorial_8192/scores.py --check
```

Published files exclude weights, raw prompts, generated code, third-party test data, credentials and machine logs. Full local runs keep those experiment artifacts separate from the archive. In local summaries, `first_passed` counts tasks solved with seed 0 and `solved` counts tasks solved within five attempts. The diagnostic field `passed_samples` counts successful generations across all seeds.

## Prepare a fresh run

Use Linux with Git, a C toolchain, Icarus Verilog 11 (`iverilog` and `vvp`), `prlimit` and Elan. Review the [data terms and setup](DATA.md) first. Run downloaded test code and generated circuits in an isolated, disposable environment. The expression filter and process limits do not provide a sandbox. Keep credentials outside the checkout and inaccessible to test processes.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install -e ../.. pyslang==10.0.0 cocotb==2.0.1 pytest
python3 prepare_data.py
python3 prepare_data.py --check
./run.sh bf16 --check
git clone https://github.com/Verilean/sparkle.git sparkle
git -C sparkle checkout b50e1bbdd64a9a04795e3b9975c0ee7985616fa5
(cd sparkle && lake build Sparkle.Compiler.Elab)
python3 -B test_batch.py
```

The `--check` command parses all task interfaces and builds the prompts without generating or scoring any answers. The tests compile synthetic circuits. Set `SPARKLE` to an existing clean checkout to reuse it, and optionally set `CVDP_PYTHON` to a separate Python interpreter with cocotb and pytest. The evaluator resolves the Sparkle project's Lean binary and library paths through Elan and Lake.

## Serve one BF16 checkpoint

| Run key | Pinned checkpoint | Served name and model directory basename |
|---|---|---|
| `bf16` | [PrincetonPLI](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3/tree/a3c768ef80fa584bee63777bc68eecaf6c0858ca) | `Goedel-Prover-V3` |
| `pythagoras_bf16` | [Pythagoras-LM](https://huggingface.co/Pythagoras-LM/Pythagoras-Prover-32B/tree/de862fe8358461b5b90e95d25609929d4ff6ef9d) | `Pythagoras-Prover-32B` |
| `seed_coder_bf16` | [ByteDance-Seed](https://huggingface.co/ByteDance-Seed/Seed-Coder-8B-Instruct/tree/1c5af72afa21c22c9272a0b60a3a404195e88fcd) | `Seed-Coder-8B-Instruct` |
| `oprover_bf16` | [m-a-p](https://huggingface.co/m-a-p/OProver-32B/tree/81410928f35c5164ba3e5d565149f0d0a06ec5b9) | `OProver-32B` |

Use the model's own tokenizer and chat template. The requests use temperature 1.0, top-p 0.95, top-k 20 and `enable_thinking=false`. They include only the user message. Seed-Coder's template prepends its default programming-assistant system message.

In both the server and client shells, set `MODEL_ROOT` to the resolved absolute model directory, `VLLM_KEY_FILE` to a private key file and `VLLM_PORT` to the local port. The client checks the directory's precision settings and the model identifier and path returned by `/v1/models`. Verify the weight revision and runtime settings separately.

```bash
export VLLM_PORT=8173
export VLLM_KEY_FILE=/path/to/private/key-file
export MODEL_ROOT=/path/to/models/Goedel-Prover-V3
```

The example server uses vLLM 0.19.0 on one H100 80 GB. Keep its loopback endpoint isolated from other clients. The original deployment additionally used local authentication middleware for auxiliary routes and a private single-process distributed store.

```bash
case "${MODEL_ROOT##*/}" in
  Goedel-Prover-V3) opts=(--gpu-memory-utilization 0.90 --reasoning-parser qwen3
    --gdn-prefill-backend triton --enable-auto-tool-choice --tool-call-parser qwen3_coder) ;;
  Pythagoras-Prover-32B|OProver-32B) opts=(--gpu-memory-utilization 0.94 --reasoning-parser qwen3) ;;
  Seed-Coder-8B-Instruct) opts=(--gpu-memory-utilization 0.60) ;;
  *) echo 'Expected a pinned BF16 checkpoint' >&2; exit 2 ;;
esac
VLLM_API_KEY="$(cat "$VLLM_KEY_FILE")" vllm serve "$MODEL_ROOT" \
    --host 127.0.0.1 --port "$VLLM_PORT" --served-model-name "${MODEL_ROOT##*/}" \
    --dtype bfloat16 --tensor-parallel-size 1 --max-model-len 32768 \
    --max-num-seqs 40 --enable-prefix-caching "${opts[@]}"
```

## Generate and score

In the client shell, use the run key for the active server. For Goedel BF16, run the following.

```bash
./run.sh bf16 --workers 48
python3 report.py runs/sparkle/tutorial-8192/bf16_all --audit
```

For the other models, switch servers and update `MODEL_ROOT` before each corresponding command.

```bash
./run.sh pythagoras_bf16 --workers 48
./run.sh seed_coder_bf16 --workers 48
./run.sh oprover_bf16 --workers 48
```

These switches let you vary the two settings independently. Use `--check` to inspect the selected configuration and output path without calling the model.

| Sparkle configuration | Extra arguments | Directory under `runs/sparkle/` |
|---|---|---|
| Published inputs | `--no-tutorial --max-tokens 4096` | `guide-4096/` |
| Longer output only | `--no-tutorial` | `guide-8192/` |
| Tutorial only | `--max-tokens 4096` | `tutorial-4096/` |
| Both (default) | None | `tutorial-8192/` |

Each configuration has a subdirectory per run key, with `bf16_all` for Goedel. Rerun the same command to resume under a directory lock. If the evaluator, settings or prompts change, select a fresh directory with `--out`. To rescore your own saved answers without generation, use `--replay-from` with the same compiler, model, prompts and parameters, plus a distinct `--out` directory. This requires a complete private response cache. The post-run audits verify all seeds and report Icarus compatibility checks separately.

## Agent A compiler feedback

See [the results and protocol](results/agent_a/README.md). Use the matching private Sparkle tutorial run above as the source of seed-zero answers. Choose one model key from `goedel`, `pythagoras`, `seed_coder` and `oprover`. The active BF16 server must match the key during `repair`. For example, with the Goedel checkpoint, run the following.

```bash
python3 -B test_agent_a.py
python3 -B agent_a.py prepare --model goedel
python3 -B agent_a.py repair --model goedel --workers 40
python3 -B agent_a.py score --model goedel --workers 16
```

The optional `prepare` step checks the prompts and recompiles the first answers without model requests. The repair loop reuses cached responses on restart under the same manifest. The first answer counts toward `--rounds` (default 5). Use a separate `--out` for a fresh run or a different cap. Only `repair` needs the model endpoint. Score after the repair process has frozen the selection. Runs stay in `runs/agent_a_all/<model>` by default. The archived [first pilot](results/agent_a_vev2/README.md) used an earlier diagnostic parser and is excluded from these results.

## Agent with specification review

The [ten-call workflow](results/agent_a/CKTFORMALIZER.md#ten-call-single-model-workflow) uses the same private tutorial inputs and model keys as Agent A. It keeps its own results under `runs/agent_review/<model>`. The published five-call runs remain unchanged.

```bash
python3 -B test_agent_review.py
python3 -B agent_review.py check --model goedel
python3 -B agent_review.py run --model goedel --workers 12
python3 -B agent_review.py score --model goedel --workers 12
```

Only `run` needs a model endpoint. The saved first answer counts toward the ten-turn limit. After the first successful build, the same model spends one remaining turn on review. If the tenth turn is the first successful build, that candidate is frozen immediately. The `score` action reads the frozen selection and reports functional rates across all tasks. See `round_*/prompt.txt` in a private run for the actual prompt sent on each turn.

## Goedel architecture planning and joint Lean/RTL review

In the first run, 156 tasks used 943 model calls. Replaying the saved trajectories up to the first usable circuit takes 650 calls, including all failed build attempts. The reviewer replaced 18 circuits. It gained one pass and lost two on each testbench. A total of 76 tasks ended with a review outside the accepted format and retained the first build. These are single-run observations.

| Goedel-Prover-V3 BF16 | VerilogEval V2 upstream | ChipMATE differential |
|---|---:|---:|
| Before joint review | 51.92% | 53.21% |
| Final submission | 51.28% | 52.56% |

This experiment uses Goedel-Prover-V3 BF16 on the 156 reworded VerilogEval V2 tasks. The first two requests produce a mathematical description and a hardware plan. The designer receives the public specification along with each usable planning artifact. Up to eight calls can be used to obtain a first Sparkle design that compiles, exports RTL, matches the interface and passes standalone Icarus elaboration.

The reviewer gets the original requirements, compiled Lean source and actual SystemVerilog including the port adapter. It can propose a replacement Lean body with a concrete discrepancy. Each replacement must build and receive a fresh `KEEP` to replace the first design. Each failing proposal gets at most one compiler repair. A repeated design, uncertain review, invalid response, insufficient context or exhausted budget preserves the first design. Review and repair share up to ten more calls. No model-generated test vectors, benchmark feedback or synthesis are used. The restricted Sparkle clock and reset adapter is unchanged.

Use the Goedel service and environment above. Install `tokenizers` for long review prompts. The one-time input preparation strips the reference bodies. Generation uses only the resulting public inputs and pins their digests to the tutorial run. After freezing, replay uses cached responses to rebuild the circuits and verify the choices. Keep `MODEL_ROOT` available for the tokenizer.

```bash
python3 -B -m unittest test_plan_review test_plan_review_score
python3 -B plan_review.py prepare
python3 -B plan_review.py check
python3 -Bu plan_review.py generate --workers 56
python3 -Bu plan_review.py replay --workers 16
git clone https://github.com/NVlabs/verilog-eval.git work/verilog-eval
git -C work/verilog-eval checkout c498220d0a52248f8e3fdffe279075215bde2da6
python3 -Bu plan_review_score.py --dataset work/verilog-eval/dataset_spec-to-rtl
```

The offline scorer writes `scores.csv` and `scores.json` to `runs/plan_review_ve/goedel`. It evaluates the first and selected designs with both ChipMATE's differential harness and the upstream testbenches. The upstream run uses the NL2Chip waveform-only edit to remove a forward reference in the dump list. All tasks count, including missing submissions and simulator failures. Only the selected design counts towards the final rate.

## Historical CKTLean experiments

[Model comparison](results/MODELS.md) · [Goedel precision study](results/README.md)

Use the following commands for the historical archive. The `--readme` option here prints the old CKTLean table. The historical archive audit and `results/export_run.py` check evaluator hashes from the original runs. For new local runs use `report.py --audit` on the corresponding output directory.

```bash
python3 audit_results.py
python3 analysis/compare_models.py --readme
python3 analysis/compare_models.py | diff -u results/MODELS.md -
python3 analysis/compare_precision.py results/fp8_replay results/bf16_all --out work/precision
```

Select `--compiler cktlean` explicitly to use NL2Chip on Lean 4.28.0-rc1. Its original prompt, body-only parser and output paths under `runs/` are separate from Sparkle. Use the same pinned BF16 checkpoints as above for the three historical runs. Goedel [FP8](https://huggingface.co/PrincetonPLI/Goedel-Prover-V3-FP8/tree/88630c2b801302bd4f6528abb0963371ddd4dbff) is available only for this legacy workflow. It uses model directory `Goedel-Prover-V3-FP8`, served name `Goedel-Prover-V3` and its [historical runtime settings](results/bf16_all/runtime.json).

```bash
git clone https://github.com/menik1126/NL2Chip.git NL2Chip
git -C NL2Chip checkout 5f068aa54182642d5b2d7d89226ae2b37a795708
(cd NL2Chip && lake build Cktlean)
export NL2CHIP="$PWD/NL2Chip"
export LEAN_BIN="$(cd "$NL2CHIP" && elan which lean)"
./run.sh bf16 --compiler cktlean --check
./run.sh bf16 --compiler cktlean --workers 48
```

To reproduce the optional Goedel direct Verilog control, first generate the historical answers under `runs/fp8_all` and `runs/bf16_all` with the matching endpoints. Run the following with the FP8 endpoint active and repeat with `--precision bf16` on the BF16 endpoint.

```bash
python3 analysis/direct_control.py --precision fp8
python3 analysis/score_direct.py --precision fp8
```

The historical timing audit in `analysis/timing.py` takes the private run directory, stripped archive and uninterrupted batch log. It checks requests, verdicts, prompt hashes and evaluator hashes. The public archive alone cannot remeasure elapsed time. In the historical comparison, the `def` diagnostic counts a single exact parser error. Seed-Coder also produced 185 rejections for the name `leanCircuit`, already included in the total DSL rejections.

A previous cross-check matched all 2,970 saved CKTLean prompts from Pythagoras and Seed-Coder, 2,276 parser rejections, 682 Lean source files and 12 completions at the output cap. Rewrapping produced the same 315 RTL files and five interface rejections. Replaying those 315 designs reproduced all functional and strict verdicts, including 142 functional passes and six CVDP timeouts at 300 seconds.
