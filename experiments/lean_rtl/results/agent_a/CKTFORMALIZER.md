# What to borrow from CktFormalizer

The [published five-call Agent A](README.md) stopped at the first RTL export with a valid port adapter. The [new ten-call runner](../../agent_review.py) adds a public-specification review. The published scores describe only the five-call policy.

## How generation works in the paper

The authors use two loops. In the inner loop a coding agent searches the source tree, edits a Lean file and checks the result. It can consult two of 13 mounted hardware examples, or three for CVDP. One model interaction can include tool calls. The initial session can use up to 40 of 100 actions. Subsequent repairs share the remaining budget, with up to nine sessions of at most ten actions each. The paper reports GPT-5.6-sol with a 16,384-token output allowance and Sparkle v0.1.0 with local syntax extensions. We use Sparkle 0.2.2 and four fixed examples. See [CktFormalizer v4, Appendix B.2](https://arxiv.org/html/2605.07782v4#A2.SS2).

In the outer loop a separate evaluator checks Lean elaboration, SystemVerilog extraction, parameter contracts and standalone Icarus lint or elaboration. Diagnostics from these steps can trigger another editing session. CVDP permits one structural repair based on public port names, directions and widths. The evaluator selects a candidate before running hidden tests. Simulation outcomes, area, power and timing never feed back into this generation loop. See [Appendix B.4 and B.5](https://arxiv.org/html/2605.07782v4#A2.SS4).

The paper reports a functional rate of 70% on a fixed 50-task VerilogEval subset, 44% with iterative repair removed, 70% without interactive Lean REPL feedback and 68% without examples. The full system and the ablations use a different model and protocol from our experiment. These numbers do not isolate the effect of semantic review. See [Appendix B.3, Table 6](https://arxiv.org/html/2605.07782v4#A2.SS3).

## An additional option in the released implementation

The [NL2Chip example command](https://github.com/menik1126/NL2Chip/blob/5f068aa54182642d5b2d7d89226ae2b37a795708/README.md#L125-L141) combines compile-only feedback with `--pre-sim-semantic-repair`. The [review prompt and worked examples](https://github.com/menik1126/NL2Chip/blob/5f068aa54182642d5b2d7d89226ae2b37a795708/cktlean/run.py#L758-L895) ask the agent to compare the public specification with the current Lean program and record `ALIGNED` or `DEVIATION`. The model judges mux polarity, clock edges, reset priority, bit widths and cycle latency. The prompt instructs it to attempt repairs even when unsure. The [outer loop](https://github.com/menik1126/NL2Chip/blob/5f068aa54182642d5b2d7d89226ae2b37a795708/cktlean/run.py#L2153-L2278) recompiles edits, retains a compilable candidate and defers hidden simulation. This option is visible in the repository. The paper does not establish that every reported run enabled it.

## A failure that a compiler cannot detect

In our Goedel run, VerilogEval task `Prob012_xnorgate` requested XNOR. The first design implemented XOR. With both inputs low, the public specification predicts a high output and the generated circuit produces a low output. The design passed the Lean and RTL checks and reached the stopping condition on the first round. A single example derived from the public specification suffices to expose this error. The model did not see a testbench or get a second attempt.

## Ten-call single-model workflow

The controller allows at most ten model turns per task, counting the archived first answer as turn one. Repair, fresh starts and one optional review share the remaining nine turns. Each turn allows 8,192 output tokens. The Sparkle guide, four examples, checkpoint and initial response match the published run. Local compilation and linting cost no model turns. A direct comparison against the five-call policy would combine changes in budget, recovery and review.

```mermaid
flowchart TD
    A[Public specification and interface] --> B[Generate Lean]
    B --> C[Compile in Lean, export RTL, check ports and run Icarus lint]
    C -->|Failure| D{Fewer than ten calls?}
    D -->|No| E[Record failure]
    D -->|Yes| F{Repeated failure?}
    F -->|Yes| B
    F -->|No| G[Repair Lean with the latest diagnostic]
    G --> C
    C -->|Success| H[Save a compilable candidate]
    H --> I{Fewer than ten calls?}
    I -->|No| J[Freeze one design]
    I -->|Yes| K[One review against the public specification]
    K -->|KEEP or UNKNOWN| J
    K -->|FIX with a counterexample| L[Apply all build checks to the revised Lean]
    L -->|Valid| M[Select revision]
    L -->|Invalid| J
    M --> J
    J --> N[Run hidden benchmark once for the official score]
```

1. **Recovery from repeated errors.** If a correction reproduces the same invalid body or repeats the same primary diagnostic, give the next call a fresh start from the original specification. Keep the seed schedule and count that call against the same limit.
2. **Review after export.** When a candidate builds and budget remains, spend one remaining call on a public-specification review by the same model. Save the current candidate before the review. Require one concrete discrepancy or a decision to keep it. Validate a proposed Lean replacement with the same front end and standalone Icarus lint. Keep the prior candidate if the review is invalid or the replacement fails to build. No reference RTL, golden testbench, second model or synthesis is involved.

### Where each rule is enforced

| Responsibility | Implementation |
|---|---|
| Write a restricted Lean body and preserve the port contract | [Original prompt and expression checks](../../rtlflow.py) |
| Correct a build failure from the previous answer and diagnostic | [Repair prompt](../../agent_a.py#L34) |
| Check behavior, control, timing and progress against the public requirements | [Review prompt and response parser](../../agent_review.py#L17) |
| Count attempts, restart on repeated failures, retain a fallback and freeze one design | [Controller](../../agent_review.py) |
| Run functional evaluation only after the choices are frozen | Offline `score` action |

The reviewer receives the original public request and the current Lean implementation. It decides whether each required event can occur. An extended delay alone does not justify changing the design. A `FIX` requires an input or cycle trace, distinct expected and predicted results and a complete replacement body. The parser checks this structure. Only a replacement that passes all build checks can take the place of the saved design. The model can still misinterpret a specification or propose an incorrect fix.

The client sends text without a tool list. The controller does not provide a shell, run synthesis or include any simulation verdict in the model context. Model instructions cover decisions the model must make. The controller enforces the stopping and evaluation rules.

See [run instructions](../../README.md#agent-with-specification-review) for offline input validation, execution and scoring.
