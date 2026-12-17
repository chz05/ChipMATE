#!/usr/bin/env bash
# Source SPARKLE and LEAN_BIN from the Lean RTL environment first.
set -euo pipefail
: "${SPARKLE:?Sparkle checkout required}" "${LEAN_BIN:?Lean executable required}"
build=${1:?provide a private output directory}
mkdir -p "$build/Tools/SVParser" "$build/Sparkle/Core"
lib="$SPARKLE/.lake/build/lib/lean"
test -e "$lib/Sparkle/Compiler/Elab.olean" || { echo "First build Sparkle.Compiler.Elab and Sparkle.Backend.Verilog in Sparkle" >&2; exit 1; }
cp -R "$lib/Sparkle/." "$build/Sparkle/"
export LEAN_PATH="$build:$lib"
for unit in Sparkle/Core/CircuitDo Tools/SVParser/{AST,Lexer,Parser,Lower} Tools/SVParser Tools/SVParser/VerifyEmit; do
  "$LEAN_BIN" -R "$SPARKLE" -o "$build/$unit.olean" "$SPARKLE/$unit.lean"
done
