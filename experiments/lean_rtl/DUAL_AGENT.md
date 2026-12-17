# Dual-agent Verilog proof trial

ChipMATE-V-9B writes Verilog. Goedel-Prover-V3 independently formalizes the public behavior. The trial covers all 156 VerilogEval V2 specification-to-RTL tasks. Each task has a single trajectory, with up to three rounds. Only a proved candidate can enter the verified arm. Missing designs count as failures.

```mermaid
flowchart TD
    Q[Public requirements and ports] --> V[ChipMATE-V-9B writes RTL]
    Q --> L[Goedel writes Spec.lean]
    V --> C[Import to Circuit.lean and check against RTL]
    L --> B[Check a mathematical law and boundary values]
    C --> P[Goedel supplies a proof for a fixed theorem]
    B --> P
    P -->|Lean accepts| F[Freeze native Verilog]
    P -->|Reproduced counterexample| J[Both models independently re-read requirements]
    J -->|Agree on RTL fault| V
    J -->|Agree on spec fault| L
    J -->|Uncertain| A[Record ambiguity]
    F --> E[Offline NVlabs evaluation]
```

## Measured result

The previous paired agent and the new first-candidate control both passed **85.26%**. The proof-required submission policy passed **17.31%** of all tasks. The previous score of 85.90% in the four-suite report used the ChipMATE scoring harness. The numbers here are from a fresh, common NVlabs evaluation of the three arms. No waveform edits were needed. The full [CSV](results/dual_ve/tasks.csv), [summary](results/dual_ve/summary.json) and [diagnostics](results/dual_ve/diagnostics.json) distinguish coverage from functional correctness.

- The proof checker accepted 28 designs. LiveHD supplied 22 combinational models and 5 next-state models. Sparkle supplied one combinational model. The import was checked exhaustively on 22 of those designs and by sampling on six. Re-import and proof replay succeeded for all 28.
- Of those 28 designs, 27 passed. The first-candidate arm had already passed those same 27 tasks. Only one verified design differed byte-for-byte from its first answer. The sole proved mismatch was Prob062. Its generated law repeated the specification and all boundary inputs gave equal values to the two data inputs. The same formula appeared in both independent Lean definitions for 16 of the 28 proved designs. Agreement alone cannot validate the interpretation of the requirement.
- The final round ended without a validated spec on 123 tasks. This included 65 where the RTL path also failed. On four more tasks only the RTL side failed. Prob104 produced the sole replayable disagreement. One judge returned an unparseable verdict, so the agents abstained. There were no agreed functional repairs on this suite.
- The official tests accepted 106 first answers that the new policy left unsubmitted. A replay that keeps those first answers whenever proof is unavailable would match the first-candidate rate. This is a calculation on frozen outcomes.

Before scoring, a short preflight revealed that equivalent output encodings could cause false ambiguity. We accepted unambiguous, width-checked values and a single fenced JSON answer, clarified syntax diagnostics and restarted all 156 tasks in a fresh directory. On two separate synthetic controls with a deliberately wrong RTL or specification, the models identified the intended side and repaired it. Neither control contributes to the results.

## What is checked

1. The generation process reads only pre-separated public questions and interfaces. It checks their digests against the prior public-input manifest. Both BF16 models receive separate requests without tools. Temperature is 1, top-p is 0.95, and each completion has a 4,096-token cap. The Verilog model uses its native chat template. Goedel thinking is disabled.
2. Goedel gets three separate initial requests for a bit-vector function, an independently derived output law, and expected packed values at up to four boundary inputs. This is one model in separate contexts. Lean checks the boundary examples and the law over the entire binary domain. Two readings can share a misunderstanding.
3. [The LiveHD adapter](livehd_import/README.md) reads RTL with Yosys and calls the pinned LiveHD C++ Lean expression exporter. It connects the resulting word-level expressions locally. Single-clock tasks expose the visible register bank as the previous state. Sparkle's [combinational](DualImport.lean) and [step](DualStep.lean) importers provide a second route if the first fails. Neither path uses technology mapping or PPA. The submitted RTL preserves the original logic. The adapter normalizes the top-level name and removes comments and supported directives.
4. Icarus executes the actual candidate with locally generated inputs. The imported function must match every observed output. Through eight input bits the check exhausts the binary domain. Above that threshold it uses four boundary cases and 256 deterministic random cases. The input width for a transition includes all current state bits. This check does not prove translation correctness on untested inputs.
5. The runner fixes the proposition that the imported function and specification agree for all inputs. It accepts a restricted proof body from Goedel and checks the assembled `Proof.lean` in Lean 4.36.0. The allowed strategies are definitional equality, kernel decision and `bv_decide`. The latter uses Lean's native certificate checker. Proof and specification files are self-contained. No missing proof, unsupported design or unknown solver outcome counts as verified.
6. A proof failure triggers diagnosis only with a concrete disagreement reproduced in Icarus. The models receive the same witness and the original requirement in separate contexts. Both must identify the same failing artifact, provide compatible expected values and give reasons. Only that artifact can change next. Any disagreement, invalid diagnosis or unresolved ambiguity blocks submission. A build failure may be retried separately with the affected side's own diagnostics.
7. Choices and model responses are frozen before offline scoring. The audit repeats the import, translation check and Lean checks for verified designs. The scoring process passes the reference path directly to Icarus. It never returns test vectors, reference contents or verdicts to the models. If Icarus rejects the unused `tb_mismatch` waveform probe, scoring can drop just that probe in a temporary testbench copy and logs affected IDs.

The transition proof quantifies over every represented previous state and external input at one positive edge. There is no implicit power-on value. The model excludes hidden state, asynchronous behavior, other edges and four-state semantics. A proof establishes agreement with the generated specification under these assumptions. It cannot establish that the specification captures every requirement.

## Comparison and replication

The first-candidate control uses this run's first Verilog response. The previous paired agent control reuses the [frozen ChipMATE-V and Goedel designs](results/chipmate_v_compat/README.md) from the executable-reference study. All three are scored on the same NVlabs tests. The old and new prompts, budgets and selection rules differ, so the first-candidate comparison within this run is especially useful. The [task results](results/dual_ve/tasks.csv) contain outcomes and counts only.

From this directory, `python3 -B dual_report.py check` recomputes the published summary from the CSV. A new experiment needs the private public-input cache, pinned toolchains, the [model serving setup](results/chipmate_v_compat/README.md), and the prior frozen submissions for the comparison. Set `MODEL_ROOT` to the Goedel tokenizer directory, `SPARKLE` to revision `b50e1bb`, `LEAN_BIN` to the Lean 4.36 binary and `VE_DATA` to NVlabs VerilogEval revision `c498220d0a52248f8e3fdffe279075215bde2da6`'s `dataset_spec-to-rtl` directory. Use an empty run directory. The private responses, credentials and benchmark data stay outside the archive.

```bash
set -eu
export LIVEHD_EMITTER="$(mktemp -d)/lean-cell"
export DUAL_IMPORT="$(mktemp -d)"
bash livehd_import/build.sh "$LIVEHD_EMITTER"
bash build_dual_import.sh "$DUAL_IMPORT"
python3 -B livehd_import/test_livehd_import.py
python3 -B -m unittest test_dual_agent test_dual_score
python3 -B dual_agent.py --check
python3 -Bu dual_agent.py --workers 32
python3 -Bu dual_report.py audit --workers 20
python3 -Bu dual_score.py --out runs/dual_ve --dataset "$VE_DATA"
python3 -Bu dual_report.py previous --dataset "$VE_DATA"
```

The original archive was created with `python3 -B dual_report.py export`. A fresh run may differ. The export command writes the tracked result files, so use a separate repository copy when preserving the published results.
