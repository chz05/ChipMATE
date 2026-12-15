#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$(realpath "$0")")"
case ${1:-} in
  fp8|bf16) dest="runs/${1}_all";;
  pythagoras_bf16|seed_coder_bf16) dest="runs/$1";;
  *) echo 'Usage: ./run.sh bf16|fp8|pythagoras_bf16|seed_coder_bf16 [--check] [--workers N] [--replay-from DIR --out DIR]' >&2; exit 2;;
esac
checkpoint=$1
shift
export PYTHONDONTWRITEBYTECODE=1
if [[ " $* " == *" --check "* ]]; then
    exec python3 -Bu batch.py --checkpoint "$checkpoint" "$@"
fi
export NL2CHIP="${NL2CHIP:-$PWD/NL2Chip}"
if [[ -z "${LEAN_BIN:-}" ]]; then
    LEAN_BIN=$(cd "$NL2CHIP" && elan which lean)
    export LEAN_BIN
fi
# Audit the selected output directory, including separately replayed responses.
args=("$@")
for ((i=0; i<${#args[@]}; ++i)); do
    case ${args[i]} in
        --out) dest=${args[i+1]:?missing --out directory};;
        --out=*) dest=${args[i]#--out=};;
    esac
done
# Audit complete results even if an evaluator error made the batch exit nonzero.
code=0
python3 -Bu batch.py --checkpoint "$checkpoint" "$@" || code=$?
if [[ -f "$dest/results.json" ]]; then
    python3 -B report.py "$dest" --audit
    python3 -B diagnostics.py "$dest"
    python3 -B source_audit.py "$dest"
    python3 -B compat_audit.py "$dest" > "$dest/compatibility.log"
fi
exit "$code"
