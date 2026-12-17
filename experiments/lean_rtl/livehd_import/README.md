# RTL to Lean with the LiveHD expression exporter

This adapter uses the [LiveHD Lean exporter](https://github.com/masc-ucsc/livehd/tree/7c39cc19c489b2a74b18e6b178ba9105f568d96e/pass/lean) as a C++ library. Its frontend and signal wiring are specific to this experiment. It does not require the full LiveHD CLI.

1. Yosys parses one standalone `TopModule`, lowers procedural statements with `proc`, checks the result and writes word-level JSON. There is no `synth`, technology mapping, ABC or PPA analysis.
2. For each supported primitive, `lean_cell.cpp` constructs a typed LiveHD `DesignScan`. LiveHD's `build_certificate`, `lower_fast_expr` and `render_fast_expr` generate the Lean expression. The Python adapter connects the expressions according to the JSON wire numbers and inlines three runtime helpers for zero extension, nonzero tests and Boolean conversion.
3. The result is a pure `circuit` function of unsigned Lean bit vectors. Inputs follow declaration order. The first declared output occupies the most significant bits of the packed result. A single wire or constant also passes through the backend's typed resize operation.

In the default combinational mode, registers, latches, memories, signed arithmetic, X/Z and unsupported cells are rejected. With `--step`, the adapter cuts rising-edge D flip-flops at their Q pins. It exposes the complete register bank as a packed input `p_previous` and computes the corresponding D pins. All Q bits must map bijectively to the outputs. Hidden state, asynchronous reset and multiple clocks are unsupported. A theorem about the emitted expression alone cannot establish the fidelity of the import or its agreement with natural language. The surrounding trial checks every binary input up to eight bits and samples larger interfaces against the original RTL in Icarus.

## Reproduce

Use Linux, a C++20 compiler with GNU-compatible linker, Python 3.10+, curl, sha256sum, Yosys, Icarus and Lean. We tested with GCC 11.4, Yosys 0.9 and Lean 4.36.0. From this directory run

```bash
export LIVEHD_EMITTER="$(mktemp -d)/lean-cell"
bash build.sh "$LIVEHD_EMITTER"
python3 -B test_livehd_import.py
python3 -B livehd_import.py Design.sv Circuit.lean
```

The build downloads twelve pinned upstream files and checks their SHA-256 digests before compiling. Keep build outputs outside the repository. The test constructs twelve small RTL examples, enumerates 1,025 input assignments in total and checks their Icarus results in Lean. A separate test checks rejection of unsupported and invalid RTL.
