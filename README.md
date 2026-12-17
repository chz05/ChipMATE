# ChipMATE

Multi-agent inference framework for RTL code generation with LLM cross-verification.

- **Website:** [https://chipmate.picasso-lab.com](https://chipmate.picasso-lab.com)
- **Models:** [core12345/ChipMATE-V-4B](https://huggingface.co/core12345/ChipMATE-V-4B) · [core12345/ChipMATE-P-4B](https://huggingface.co/core12345/ChipMATE-P-4B) · [core12345/ChipMATE-V-9B](https://huggingface.co/core12345/ChipMATE-V-9B) · [core12345/ChipMATE-P-9B](https://huggingface.co/core12345/ChipMATE-P-9B)
- [Lean results](#lean-results) · [Lean agent study · 中文简报](report.md) · [Lean-to-RTL scripts and archived runs](experiments/lean_rtl/README.md)

ChipMATE pairs a **Verilog-generating agent** with a **Python reference-model agent** that mutually verify each other's outputs on random stimuli. The two agents iteratively refine their code through cross-verification feedback until they agree. No golden testbench, no human spec annotations, no API dependency at deployment time.

**No golden testbench.** Many prior RTL generation workflows rely on a pre-written golden testbench for iterative self-correction, which is rarely available in real chip design workflows. ChipMATE never uses golden testbenches when generating codes, making the framework directly applicable to industry settings where only a natural-language specification exists.

**Interface I/O signals.** In real chip design, port names and bit-widths are formally specified before RTL implementation begins. To reflect this, ChipMATE conditions its prompts on a structured interface specification. Since benchmarks do not provide one, we extract the module port declaration from the golden Verilog file. No implementation logic is ever read to guarantee fairness.

## Benchmark results

Pass@1 / pass@5 (%) for Verilog generation, taken from Table 1 of our paper:

| Model | Size | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid03 |
|---|---:|---:|---:|---:|---:|
| GPT-4o | – | 64.1 / 73.7 | 56.5 / 70.3 | 20.0 / 33.3 | 39.0 / 40.4 |
| GPT-5.5 | – | 84.7 / 90.4 | 63.2 / 68.0 | 30.7 / 36.7 | 44.0 / 48.7 |
| Claude Opus 4.7 | – | 86.9 / 90.4 | 64.8 / 68.0 | 31.3 / 46.7 | 42.8 / 47.9 |
| DeepSeek Coder | 236B | 68.5 / 80.8 | 57.6 / 70.0 | 16.7 / 30.0 | 22.3 / 37.2 |
| DeepSeek V4 | 1.6T | 67.3 / 80.1 | 58.8 / 66.0 | 18.0 / 36.7 | 21.5 / 34.6 |
| DeepSeek R1 | 671B | 77.5 / 84.7 | 64.7 / 75.8 | 26.7 / 40.0 | 27.7 / 42.1 |
| CodeV-R1 (distill) | 7B | 65.2 / 75.2 | 57.2 / 71.9 | 13.3 / 26.7 | 26.2 / 42.1 |
| CodeV-R1 | 7B | 68.8 / 78.2 | 68.0 / **78.2** | 30.0 / 40.0 | 26.8 / 43.3 |
| Qwen3.5-4B (base) | 4B | 41.7 / 60.9 | 34.3 / 49.7 | 6.7 / 10.0 | 11.8 / 13.9 |
| Qwen3.5-9B (base) | 9B | 48.5 / 66.6 | 36.1 / 57.8 | 13.3 / 20.0 | 13.3 / 21.5 |
| **ChipMATE-Agents-4B** | 4B | 75.0 / 76.3 | 74.6 / 77.3 | 33.3 / 43.3 | 32.1 / 41.3 |
| **ChipMATE-Agents-9B** | 9B | 80.1 / 82.4 | 75.8 / 77.3 | 36.7 / 43.3 | 40.4 / 44.6 |

`ChipMATE-Agents-X` is the full multi-agent system you get when you run this repo — Verilog and Python agents cooperating via cross-verification.

## Paper protocol (Table 1)

One configuration produces every agentic row in Table 1. To reproduce a Table 1 number, use exactly these settings — they are what the commands in this README pass:

| Setting | Value | CLI flag |
|---|---|---|
| Candidate (V, P) pairs per turn | **N = 3** (Best-of-3) | `-n 3` |
| Max cross-verification turns | **T = 3** | `-t 3` |
| Random stimuli per cross-verify call | **1000** | `--num-verify-tests 1000` |
| Sampling temperature | **1.0** | `--temperature 1.0` |
| Responses per problem (pass@k scoring) | 10 independent workflow runs, unbiased pass@k estimator | run the CLI 10× with distinct `--seed` |

The API baseline rows in Table 1 (GPT/Claude/DeepSeek/CodeV-R1) are **single-pass generations** — one sampled response per query per run under the same 10-run pass@k protocol — not the multi-agent workflow.

## Lean results

### Proof priority and fresh Verilog repairs

[Two follow-up tests](experiments/lean_rtl/results/arb_fresh/README.md) both matched guarded arbitration at **68.69%**. Two fully proved alternatives replaced already passing originals. Across 11 tasks, 100 new ChipMATE-V-9B requests yielded four complete proofs. All four withheld designs failed independent grading. Six of the 11 original designs already passed, including a divider whose two generated specifications both returned zero for every input.

### Arbitration with archived repairs

[Rechecking earlier RTL repairs](experiments/lean_rtl/results/arb_replay/README.md) recovered two VerilogEval tasks. The previous combined system passed **68.01%**. Accepting any replayed counterexample with a complete proof passed **68.35%**. An exploratory rule that requires stronger evidence for a supplied register state reached **68.69%**. Both gains came from archived repairs. Reranking the original V+P pool alone stayed at **67.34%**. The other three suites did not improve over the previous combined system.

### Lean counterexamples can override Python disagreement

[Counterexample and proof selection](experiments/lean_rtl/results/proof_priority/README.md) reached **67.34%** on the original V+P pool and **68.01%** with earlier repairs retained. On the same 297 development tasks, both comparisons gained two passes over the previous arbitration rule and lost none. Python ranks proved alternatives. A lower Python match rate no longer blocks a candidate that corrects a reproduced counterexample and passes full Lean verification. [Frozen choices](experiments/lean_rtl/results/proof_priority/choices.csv)

### Lean selection from existing V+P candidates

[Lean arbitration](experiments/lean_rtl/results/arbitration/README.md) improved the original V+P selection from **65.99% to 66.67%** on 297 tasks, with no new Verilog or Python model calls. Keeping previously accepted repairs and applying selection to the remaining tasks reached **67.34%**, one additional pass over the previous loop. The gain came from a public Karnaugh map where the proved RTL disagreed with Python. [Four-suite results and limitations](experiments/lean_rtl/results/arbitration/README.md) · [Task decisions](experiments/lean_rtl/results/arbitration/tasks.csv)

### Prove the two Lean specifications agree first

[Specification-first repair](experiments/lean_rtl/results/specfirst/README.md) first proves that A and B agree, then checks each imported circuit against A alone. It reached **67.00%**, matching the previous repair loop on every task and gaining three passes over the original V+P control (**65.99%**). The two specifications were provably equivalent on 187 of 297 tasks. [Decisions](experiments/lean_rtl/results/specfirst/tasks.csv)

### Lean counterexamples and native Verilog repair

The [previous repair loop](experiments/lean_rtl/results/guarded_cegis/README.md) reached **66.67%** with the original Python agreement check and **67.00%** with an exception for counterexamples where Python and both Lean specifications agree. That is two and three additional passes over V+P, respectively, with no losses on these 297 development tasks. All gains came from rechecking earlier candidates. [Task decisions](experiments/lean_rtl/results/guarded_cegis/tasks.csv)

With ChipMATE-V-9B, ChipMATE-P-9B and Inkling-2-Mini, allowing 3, 5 or 10 repairs yielded **65.99%** on 297 tasks, tied with the original iterative V+P control. A separate post-hoc state relation proof raised the rate to **66.33%**, a one-task difference. [Loop](experiments/lean_rtl/CEGIS.md) · [Four-suite comparison](experiments/lean_rtl/results/cegis/README.md) · [Diagnosis of all 297 tasks (中文)](experiments/lean_rtl/CEGIS_DIAGNOSIS.md) · [Conversion and proof failures](experiments/lean_rtl/RTL_TO_LEAN_FAILURES.md) · [Lean example](experiments/lean_rtl/CounterexampleDemo.lean)

### Extending Lean verification on fixed RTL

Longer specification retries, decomposed state transitions, additional import routes and a multiline replay fix raised full proof coverage from **28.28% to 37.04%**. The functional pass rate stayed at **66.33%** against **65.99%** for the original iterative V+P control. Lean and at least two Python references implicated the current RTL on eight tasks. The selector could only choose existing designs and found no eligible replacement. [Verification flow](experiments/lean_rtl/UPGRADE.md) · [Four-suite results](experiments/lean_rtl/results/lean_upgrade/README.md)

### Independent examples and explicit state in Lean

We kept ChipMATE-V-9B and ChipMATE-P-9B fixed across all 297 tasks. Inkling-2-Mini formalized public requirements in Lean. Replacing the original demonstration with three independent examples per prompt and then adding explicit state raised full proof coverage from **25.59% to 28.28%**. The functional pass rate stayed at **66.33%**. All eight additional proofs covered designs the original V+P loop already got right.

| Iterative selection | Functional pass | Usable specification | Full proof |
|---|---:|---:|---:|
| V+P | 65.99% | — | — |
| V+P with Lean, original demonstration | 66.33% | 44.11% | 25.59% |
| V+P with Lean, independent examples | 66.33% | 45.79% | 25.59% |
| V+P with Lean, examples and explicit state | 66.33% | 49.83% | 28.28% |

The first-three selection stayed at **67.00%** in all conditions. All choices were frozen before joining unchanged Verilog designs to their archived black-box grades. [Protocol](experiments/lean_rtl/EXAMPLES.md) · [Four-suite results and output-limit check](experiments/lean_rtl/results/lean_examples/README.md) · [Chinese report](report.md)

### Formal verification with frozen Verilog and Python agents

ChipMATE-V-9B generates RTL and ChipMATE-P-9B predicts behavior. Only the Lean verifier can change the selection within each pair. The initial comparison uses the same first three designs. The iterative comparison uses all candidates from the original loop of up to three rounds. All percentages are functional pass rates for one frozen submission per task.

| Suite | Initial V+P | Initial + Lean | Iterative V+P | Iterative + Lean |
|---|---:|---:|---:|---:|
| VerilogEval V2 | 87.82% | 87.82% | 82.69% | 83.33% |
| RTLLM V2 | 78.79% | 78.79% | 78.79% | 78.79% |
| ChipBench-SC | 40.00% | 40.00% | 40.00% | 40.00% |
| CVDP | 30.77% | 30.77% | 37.18% | 37.18% |
| Other three suites | 43.97% | 43.97% | 47.52% | 47.52% |
| All suites | 67.00% | 67.00% | 65.99% | 66.33% |

Lean recovered one VerilogEval task in the iterative comparison. The strongest overall rate here remained **67.00%**. Across the other three suites, the iterative baseline missed ten tasks with a passing alternative. All ten lacked a usable Lean specification. [Selection rules](experiments/lean_rtl/LOOP.md) · [Proof coverage and failure analysis](experiments/lean_rtl/results/lean_select/README.md) · [Chinese report](report.md)


### ChipMATE-V, ChipMATE-P and Lean on VerilogEval V2

ChipMATE-V-9B writes Verilog. ChipMATE-P-9B supplies executable Python predictions. The Lean agent independently formalizes the public description. Lean checks the imported RTL against that specification for every represented binary input and state. We evaluated one frozen submission per policy on each of the 156 NVlabs tasks. All columns use the full suite as their denominator.

| Policy | Functional pass | Lean proof | Both |
|---|---:|---:|---:|
| ChipMATE-V-9B first answer | 87.82% | — | — |
| ChipMATE-V-9B + ChipMATE-P-9B | 87.82% | — | — |
| Both + Goedel-Prover-V3, final | 87.82% | 36.54% | 35.90% |
| Both + Inkling-2-Mini, final | 87.18% | 44.87% | 42.95% |

Neither Lean arm improved the functional rate. Before the optional rewrite for importer compatibility, Inkling reached **87.82%** functional pass and **42.95%** proof coverage. That rewrite cost one previously passing task. [Five workflow iterations](experiments/lean_rtl/TRI_AGENT.md) · [All results and limitations](experiments/lean_rtl/results/tri_ve/README.md)

### Earlier Sparkle experiments

Each BF16 model generated Lean from the hardware specification using [Sparkle 0.2.2](https://github.com/Verilean/sparkle/tree/b50e1bbdd64a9a04795e3b9975c0ee7985616fa5). Sparkle exported SystemVerilog for functional simulation. The following experiments use the same four suites and the original functional tests.

### Mathematical specifications and independent Lean checks

The design agent rewrites the public specification and generates a Sparkle circuit. A separate context proposes bounded checks from the original question. A repair replaces the first build only if it compiles and passes all frozen checks. Benchmark scoring starts after design selection.

[![Design and verification workflow with a ten-call budget and fallback to the first build](experiments/lean_rtl/docs/math_spec_agent.png)](experiments/lean_rtl/docs/math_spec_agent.png)

[Full-size diagram](experiments/lean_rtl/docs/math_spec_agent.png) · [SVG](experiments/lean_rtl/docs/math_spec_agent.svg) · [Responsive HTML](experiments/lean_rtl/docs/math_spec_agent.html)

Each model has up to ten calls per task across both roles. The table shows one final submission per task, with missing submissions counted as failures. The combined rate gives equal weight to every task.

<!-- property-all-results -->

| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 | 47.44% | 24.24% | 16.67% | 12.82% | 32.66% |
| Pythagoras-Prover-32B | 28.21% | 3.03% | 3.33% | 8.97% | 17.85% |
| Seed-Coder-8B-Instruct | 18.59% | 0.00% | 3.33% | 3.85% | 11.11% |
| OProver-32B | 18.59% | 3.03% | 3.33% | 3.85% | 11.45% |

<!-- property-all-results -->

[Selection rules, rewrite coverage and paired results](experiments/lean_rtl/results/property_all/README.md) show how often the mathematical rewrite was used and whether accepting a repair helped or hurt. See the [call budget experiment](experiments/lean_rtl/results/property_budget/README.md) for limits of 3–20 calls and the tradeoff between build retries and logic repairs.

### Extended call budget · up to twenty calls

The [extended experiment](experiments/lean_rtl/results/property_budget/README.md) continues exhausted trajectories for the three models that finished first. It allows up to eight initial build attempts and nine repairs, with up to three additional calls for the verifier and specification writer. OProver only ran the original policy.

| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| Goedel-Prover-V3 | 50.00% | 24.24% | 16.67% | 19.23% | 35.69% |
| Pythagoras-Prover-32B | 32.69% | 9.09% | 3.33% | 11.54% | 21.55% |
| Seed-Coder-8B-Instruct | 23.08% | 3.03% | 3.33% | 3.85% | 13.80% |

The three models matched their twenty-call results by a total cap of thirteen. Only Goedel exceeded its earlier tutorial pass@5 overall. The [budget curves and comparisons](experiments/lean_rtl/results/property_budget/README.md#main-findings) distinguish extra build attempts from additional logic repairs.

### VerilogEval pilot · 24 tasks

[Independent Lean checks and specification rewrites](experiments/lean_rtl/results/property_pilot/README.md) compare Goedel-Prover-V3 BF16 on 12 combinational and 12 clocked tasks. The pilot uses a separate subset and scoring protocol.

### Agent with specification review · up to ten calls

Each model starts with its own saved first answer. It can repair failed builds or restart after a repeated error. If budget remains after the first successful build, the model reviews the Lean circuit against the public specification once. Only a complete correction that passes the build checks can replace the original candidate. Each task contributes at most one final design to the functional score.

<!-- agent-review-results -->

| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| [Goedel-Prover-V3](experiments/lean_rtl/results/agent_review/goedel.csv) | 42.95% | 15.15% | 13.33% | 17.95% | 30.30% |
| [Pythagoras-Prover-32B](experiments/lean_rtl/results/agent_review/pythagoras.csv) | 30.77% | 12.12% | 6.67% | 11.54% | 21.21% |
| [Seed-Coder-8B-Instruct](experiments/lean_rtl/results/agent_review/seed_coder.csv) | 23.72% | 9.09% | 3.33% | 2.56% | 14.48% |
| [OProver-32B](experiments/lean_rtl/results/agent_review/oprover.csv) | 26.92% | 3.03% | 3.33% | 7.69% | 16.84% |

<!-- agent-review-results -->

See the [before-and-after results](experiments/lean_rtl/results/agent_review/README.md) to separate the effect of self-review from changes in the call budget and retry policy. All choices are frozen before benchmark simulation.

### Agent A · up to five rounds

Agent A starts with the first answer from the Sparkle tutorial run. It can revise the Lean code up to four times using compiler and interface feedback. The first successful RTL export ends the loop. Each task has one final design at most. Golden simulations run only after the selection is frozen.

<!-- agent-a-results -->

| BF16 model | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 | Combined |
|---|---:|---:|---:|---:|---:|
| [Goedel-Prover-V3](experiments/lean_rtl/results/agent_a/goedel.csv) | 40.38% | 15.15% | 10.00% | 16.67% | 28.28% |
| [Pythagoras-Prover-32B](experiments/lean_rtl/results/agent_a/pythagoras.csv) | 27.56% | 12.12% | 3.33% | 10.26% | 18.86% |
| [Seed-Coder-8B-Instruct](experiments/lean_rtl/results/agent_a/seed_coder.csv) | 23.08% | 6.06% | 3.33% | 3.85% | 14.14% |
| [OProver-32B](experiments/lean_rtl/results/agent_a/oprover.csv) | 21.79% | 0.00% | 3.33% | 5.13% | 13.13% |

<!-- agent-a-results -->

See the [round-by-round results and matched resampling control](experiments/lean_rtl/results/agent_a/README.md). The control also stops at the first RTL export, even if that circuit subsequently fails simulation.

### Independent sampling

In the two experiments below, each task received five independent attempts with no agent feedback, retrieval or synthesis.

**Pass@1** uses the first attempt (seed 0). **Pass@5** counts a task if any of the five attempts passes. Both percentages use all tasks in the benchmark, including those with invalid answers, compilation failures or timeouts.

### Sparkle with tutorial examples · 8,192 output tokens

This run adds [four worked examples](experiments/lean_rtl/sparkle_tutorial.py) and doubles the output limit. All four models generated fresh answers to the same 297 tasks. The [comparison and run details](experiments/lean_rtl/results/sparkle_tutorial_8192/README.md) cover both changes together.

<!-- sparkle-tutorial-results -->

| Model | Metric | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 |
|---|---|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](experiments/lean_rtl/results/sparkle_tutorial_8192/goedel.csv) | pass@1 | 34.62% | 12.12% | 6.67% | 7.69% |
|  | pass@5 | 51.28% | 21.21% | 10.00% | 17.95% |
| [Pythagoras-Prover-32B BF16](experiments/lean_rtl/results/sparkle_tutorial_8192/pythagoras.csv) | pass@1 | 20.51% | 12.12% | 3.33% | 5.13% |
|  | pass@5 | 36.54% | 12.12% | 6.67% | 10.26% |
| [Seed-Coder-8B-Instruct BF16](experiments/lean_rtl/results/sparkle_tutorial_8192/seed_coder.csv) | pass@1 | 18.59% | 3.03% | 3.33% | 1.28% |
|  | pass@5 | 25.64% | 6.06% | 3.33% | 5.13% |
| [OProver-32B BF16](experiments/lean_rtl/results/sparkle_tutorial_8192/oprover.csv) | pass@1 | 9.62% | 0.00% | 3.33% | 2.56% |
|  | pass@5 | 25.00% | 3.03% | 3.33% | 6.41% |

<!-- sparkle-tutorial-results -->

### Sparkle baseline · 4,096 output tokens

This run used the original guide without the four additional examples.

<!-- sparkle-results -->

| Model | Metric | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP cid003 |
|---|---|---:|---:|---:|---:|
| [Goedel-Prover-V3 BF16](experiments/lean_rtl/results/sparkle/goedel.csv) | pass@1 | 28.21% | 6.06% | 10.00% | 2.56% |
|  | pass@5 | 42.95% | 12.12% | 10.00% | 12.82% |
| [Pythagoras-Prover-32B BF16](experiments/lean_rtl/results/sparkle/pythagoras.csv) | pass@1 | 18.59% | 0.00% | 3.33% | 7.69% |
|  | pass@5 | 31.41% | 6.06% | 3.33% | 11.54% |
| [Seed-Coder-8B-Instruct BF16](experiments/lean_rtl/results/sparkle/seed_coder.csv) | pass@1 | 5.13% | 0.00% | 3.33% | 0.00% |
|  | pass@5 | 19.23% | 3.03% | 3.33% | 1.28% |
| [OProver-32B BF16](experiments/lean_rtl/results/sparkle/oprover.csv) | pass@1 | 7.05% | 3.03% | 0.00% | 1.28% |
|  | pass@5 | 12.82% | 3.03% | 0.00% | 2.56% |

<!-- sparkle-results -->

Both runs accept a repeated function declaration only when it exactly matches the supplied signature. CVDP uses the supplied cocotb tests, which can miss incorrect outputs. See [baseline scores and shared limitations](experiments/lean_rtl/results/sparkle/README.md), [dataset selection](experiments/lean_rtl/DATA.md), [reproduction instructions](experiments/lean_rtl/README.md) and the [historical CKTLean comparison](experiments/lean_rtl/results/MODELS.md).

## Install

```bash
git clone git@github.com:zhongkaiyu/ChipMATE.git
cd ChipMATE
pip install -e .
# Optional: enable the Claude/Anthropic backend
pip install -e ".[anthropic]"
```

You also need `iverilog` (with `vvp`) on `PATH` — the cross-verification harness compiles Verilog DUTs with Icarus Verilog. On Debian/Ubuntu:

```bash
sudo apt-get install iverilog
```

Or skip the host install and use the [Docker image](#docker), which ships iverilog out of the box.

## Quickstart

There are two ways to drive ChipMATE. **Option A** is the path described in the paper and produces the headline numbers above. **Option B** is a convenience path for using a hosted LLM as both agents.

---

### Option A. Use our open-source ChipMATE weights on your own GPUs *(reproduces the paper)*

Serve the Verilog agent and the Python reference-model agent as two local OpenAI-compatible endpoints with [vLLM](https://github.com/vllm-project/vllm), then drive them with the ChipMATE loop.

**Step 1 — serve the two agents.** Pick the size you want (4B or 9B). Two GPUs are enough for the 9B pair:

```bash
# Terminal 1 — Verilog agent on GPU 0
CUDA_VISIBLE_DEVICES=0 vllm serve core12345/ChipMATE-V-9B --port 8001

# Terminal 2 — Python reference-model agent on GPU 1
CUDA_VISIBLE_DEVICES=1 vllm serve core12345/ChipMATE-P-9B --port 8002
```

For the 4B pair, replace `9B` with `4B`. Both fit on a single 24GB consumer GPU.

**Step 2a — run one problem from Python.**

```python
from chipmate import make_backend, run_problem

v_backend = make_backend(model="core12345/ChipMATE-V-9B",
                         base_url="http://localhost:8001/v1", api_key="dummy")
p_backend = make_backend(model="core12345/ChipMATE-P-9B",
                         base_url="http://localhost:8002/v1", api_key="dummy")

result = run_problem(
    task_id="my_problem",
    question="Implement a Verilog module that ...",
    ref_sv="module top_module(input clk, ...);\nendmodule\n",
    v_backend=v_backend,
    p_backend=p_backend,
    # Paper protocol (Table 1):
    n=3, max_turns=3, num_verify_tests=1000, temperature=1.0,
)
print(result.verilog)             # final Verilog implementation
print(result.matched)             # True iff cross-verify reached match_rate == 1.0
```

**Step 2b — reproduce the paper's VerilogEval V2 pass@1 from the command line.** The paper's reported configuration is Best-of-3 over 3 turns with 1000 stimuli per cross-check (see [Paper protocol](#paper-protocol-table-1)):

```bash
chipmate \
  --input        examples/verilogeval_v2.jsonl \
  --out          results/chipmate-agents-9b__verilogeval_v2.jsonl \
  --provider     openai-compat \
  --model        core12345/ChipMATE-V-9B \
  --base-url     http://localhost:8001/v1 \
  --api-key      dummy \
  --p-model      core12345/ChipMATE-P-9B \
  --p-base-url   http://localhost:8002/v1 \
  --p-api-key    dummy \
  -n 3 -t 3 --num-verify-tests 1000 --temperature 1.0 \
  --workers 4
```

The CLI is just a batch driver around `run_problem`. The input JSONL has one `{task_id, question, ref_sv}` per line — `ref_sv` is reference Verilog whose port list defines the interface (its body is never compared against, only the port declarations are read). [`examples/verilogeval_v2.jsonl`](examples/verilogeval_v2.jsonl) ships the full 156-problem VerilogEval V2 set in this format. Pipe the resulting JSONL through your favorite Verilog testbench to get pass@k.

---

### Option B. Drive ChipMATE with a hosted LLM API (OpenAI / DeepSeek / Claude / Gemini)

If you don't want to host the weights, you can use any frontier API as both agents. Note: the API-based rows in the benchmark table above are **single-pass baselines** (one sampled response per query, per the paper's protocol) — this Option B path is a convenience for running the ChipMATE workflow with hosted models, not how those baseline rows were produced.

**Step 1 — pick a provider and run one problem.**

```python
from chipmate import make_backend, run_problem

# DeepSeek — speaks the OpenAI Chat-Completions API.
backend = make_backend(
    provider="openai-compat",
    model="deepseek-chat",
    api_key="sk-...",                         # or set OPENAI_API_KEY
    base_url="https://api.deepseek.com",
)

result = run_problem(
    task_id="my_problem",
    question="Implement a Verilog module that ...",
    ref_sv="module top_module(input clk, ...);\nendmodule\n",
    v_backend=backend,    # same backend drives both agents
)
print(result.verilog)
```

Other providers share the same interface — just change `provider` / `model` / `base_url`:

| Provider           | `provider`         | `base_url`                                                       |
|--------------------|--------------------|------------------------------------------------------------------|
| OpenAI / GPT       | `openai-compat`    | `https://api.openai.com/v1`                                      |
| DeepSeek           | `openai-compat`    | `https://api.deepseek.com`                                       |
| Google Gemini      | `openai-compat`    | `https://generativelanguage.googleapis.com/v1beta/openai/`       |
| Anthropic / Claude | `anthropic`        | *(native; install `chipmate-inference[anthropic]`)*              |

**Step 2 — batch via the CLI.** Same `chipmate` command as in Option A, just point it at the hosted endpoint:

```bash
chipmate \
  --input    examples/verilogeval_v2.jsonl \
  --out      results/deepseek__verilogeval_v2.jsonl \
  --provider openai-compat \
  --model    deepseek-chat \
  --base-url https://api.deepseek.com \
  --api-key  $DEEPSEEK_API_KEY \
  -n 3 -t 3 --num-verify-tests 1000 \
  --workers 4
```

---

## Defaults vs. paper protocol

The package defaults (`n=10`, `max_turns=5`, `num_verify_tests=30`) are a **fast exploratory setting** for interactive use — they are *not* the paper's configuration. Every Table 1 agentic number uses the paper protocol above: `-n 3 -t 3 --num-verify-tests 1000 --temperature 1.0` (Best-of-3, T=3, selected in the paper's inference-parameter sweep). Always pass these flags explicitly when reproducing or comparing against the paper.

## Docker

```bash
docker build -t chipmate .

docker run --rm \
  -e DEEPSEEK_API_KEY=sk-... \
  -v "$PWD":/work \
  chipmate \
    --input    /work/problems.jsonl \
    --out      /work/results.jsonl \
    --provider openai-compat \
    --model    deepseek-chat \
    --base-url https://api.deepseek.com \
    -n 3 -t 3 --num-verify-tests 1000
```

The image ships `iverilog` so you don't need to install it on the host.

## Contact

If you have any questions or would like further information, please feel free to contact us at **zhy055@ucsd.edu** and **yil384@ucsd.edu**. You can also visit our homepages for more details about our work: [Zhongkai Yu](https://zhongkaiyu.github.io/) and [Yichen Lin](https://yil384.github.io/).

## License

Apache 2.0. See [LICENSE](LICENSE).
