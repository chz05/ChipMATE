# Lean selection from the original V+P candidates

**Reusing only existing V+P candidates passed 198 of 297 tasks (66.67%).** This recovered two tasks over the original selection and lost none. Keeping the five repairs accepted by the [previous loop](../specfirst/README.md) and applying selection elsewhere passed **200 of 297 (67.34%)**. That is one additional pass over the previous loop, with no regressions. The improvement is small and confined to VerilogEval.

| Method | VerilogEval V2 | RTLLM V2 | ChipBench-SC | CVDP | Overall |
|---|---:|---:|---:|---:|---:|
| Original V+P | 82.69% | 78.79% | 40.00% | 37.18% | 65.99% |
| Previous specification-first repair | 83.33% | 78.79% | 43.33% | 38.46% | 67.00% |
| Pool without overrides | 83.33% | 78.79% | 40.00% | 37.18% | 66.33% |
| Pool with arbitration | 83.97% | 78.79% | 40.00% | 37.18% | 66.67% |
| Previous repairs plus pool arbitration | 83.97% | 78.79% | 43.33% | 38.46% | 67.34% |

### What changed the outcome

- **VerilogEval 069** switched to an existing proved candidate with better Python agreement. The previous repair loop also passed this task.
- **VerilogEval 113** was the only override of the Python check. The candidate agreed with Python on 46.4% of sampled outputs, down from 70.5%. Its equivalence proof and a complete equation from the public Karnaugh map supported the switch. The extracted equation was textually identical to Spec A, so that comparison supplied no independent reading. Spec B used a different expression. A separate [post-freeze enumeration](check_override.py) transcribed the published axes directly and ran the original RTL, the replacement and Python on all 16 inputs. They matched the map on 10, 16 and 7 inputs respectively. The archived benchmark verdict changed from mismatch to pass.
- The repairs that recovered ChipBench-SC 002 and the CVDP convolutional encoder were outside the original candidate pool. Neither task had a passing original candidate. Replacing all previous work with pool selection alone would lose those two gains.

### Where selection still fails

The frozen V+P run produced 1,701 slots across 297 tasks, including four empty slots and 1,097 distinct nonempty designs after deduplication within each task. Proven specification pairs covered 936 slots across 195 tasks. We checked all 506 distinct designs in those slots. Of these, 183 passed a full proof across 119 tasks, 131 yielded counterexamples, 102 were unsupported, 58 were inconclusive, 26 were invalid and 6 had bounded evidence only. The eight newly agreed specification pairs yielded no replacements.

After selection froze, archived outcomes showed a passing original candidate on 219 tasks. V+P missed 23 of them. The new selector recovered two, leaving **21 missed opportunities**.

| Why the pool kept the original choice | Tasks |
|---|---:|
| No proved pair of specifications | 14 |
| No fully proved candidate | 3 |
| A proved alternative lacked sufficient support to replace the original | 3 |
| The original itself satisfied the formal specification | 1 |

The largest gap is specification agreement. Seven of those 14 pairs conflicted, six lacked usable readings and one was inconclusive. Of the three missed tasks with rejected proofs, two had a passing proved alternative. In both cases the only independent property covered reset, leaving the disputed behavior unverified. On the third task, the proved alternatives also failed the benchmark. **A proof establishes agreement with the formalization, which can itself be wrong.** These diagnostics did not affect selection.

## What Lean changes

The primary experiment starts from the unmodified ChipMATE-V-9B and ChipMATE-P-9B run. Its 297 submissions and **all** candidates from its original rounds are frozen. There are three pairs per round and up to three rounds. This run made **zero new Verilog or Python model calls**. Python remains an executable reference. Inkling-2-Mini handles only the Lean role.

```mermaid
flowchart TD
    Q[Specification] --> VP[Original V+P run]
    VP --> B[Keep original choice]
    VP --> C[Frozen RTL candidates]
    Q --> S[Generate or repair Spec A and Spec B]
    S --> G{Lean proves A = B?}
    G -->|No| B
    G -->|Yes| T[Prove each imported circuit equals A]
    C --> T
    Q --> P[Derive independent Properties.lean]
    P --> H[Check properties against A]
    G -->|Yes| H
    H --> R{Proven alternative and sufficient evidence?}
    T --> R
    VP -->|Frozen Python reference| R
    R -->|Yes| W[Select existing RTL]
    R -->|No| B
```

1. **Repair the specification.** Recheck the 187 existing agreement proofs. For unresolved tasks, try two fresh readings with up to two local corrections per reading. Each correction sees its own failed expression and diagnostic. A disputed input can go back to the reader, without any RTL, Python implementation or other reading's answer. Lean must establish agreement before candidate checking. Once A and B agree, only A is needed for the circuit proof.
2. **Check a separate property.** Derive complete equations from unambiguous public tables or supported rules. Otherwise, a separate request sees the requirement and interface alone. A restricted builder generates a theorem about a named output for all free inputs under explicit conditions. An independent proof of a discrepancy blocks substitution. An invalid property or solver timeout is inconclusive. A reset or single-output theorem cannot certify the whole circuit.
3. **Check every eligible candidate.** Deduplicate identical RTL bytes within a task. Import each distinct candidate, check the translation against native execution, then require full equivalence in the supported model. A bounded trace never qualifies. Keep an already proved incumbent. Prefer a proved alternative that passes the original witness when available, has no targeted regression and improves Python agreement or ties it with a witness.
4. **Resolve disagreements.** When no such alternative exists, a proved complete public equation can outweigh Python. Otherwise, require a replayed counterexample and no targeted regression. Allow a drop in average agreement only when Python supports the specification at that counterexample or a proved conditional property covers every disputed output there and every newly lost Python match. Break ties by Python agreement and then candidate order. Missing evidence defaults to the original choice.

The **combined** comparison keeps every previously accepted repair, regardless of its grade. On all remaining tasks it uses the pool decision. Those five historical repairs came from outside the original V+P pool. This comparison measures reuse of prior work separately from selection strictly within V+P.

## Coverage and limits

- The extra 521 specification requests yielded 85 typed readings, 423 invalid responses and 13 unsupported responses. Eight more tasks reached agreement, six from previous conflicts and two from missing pairs. Of the 195 agreements, 58 had identical definitions. The remaining 102 tasks had missing readings (53), conflicting readings (43) or inconclusive checks (6).
- Among the 195 agreements, 6 also matched a complete extracted rule, 108 had a proved partial property, 21 had a proved conflict and 60 were inconclusive. A conflict establishes disagreement between formalizations. Either one may misinterpret the requirement. Of the partial proofs, 65 covered reset behavior.
- Before scoring, a fix to ignore boilerplate about default port widths enabled extraction of one additional mapping. All retained requests were replayed without resampling. Two of 272 property requests were superseded by the extracted rule, leaving 270 in the final archive.
- The theorem concerns the imported two-state circuit and the formal specification. Translation fidelity, the interpretation of the English requirement and unsupported clock or state behavior remain limitations. These are development tasks reused across iterations.

## Reproduce the comparison

Run `python3 -B results/arbitration/scores.py` from `experiments/lean_rtl` to verify the [task decisions](tasks.csv), [summary](summary.json) and table against the archived controls. Each method has one functional verdict per task. All 297 tasks count, including missing submissions and timeouts. The overall percentage is weighted by task count.

Regeneration requires the private original V+P run, previous proof and repair archives, Lean toolchain and local model service for new requests. The three stages replay in fresh directories. Offline scoring then joins the locked decisions to archived black-box verdicts by task and RTL digest. No new benchmark simulation is needed. The selector never reads these grades, golden designs or benchmark testbenches.

```sh
for stage in arbitration_specs arbitration_evidence arbitration_run
do
    python3 -B "$stage.py" --workers 30
    python3 -B "$stage.py" --workers 30 --replay
done
python3 -B arbitration_score.py
python3 -B results/arbitration/export.py
python3 -B results/arbitration/scores.py
```
