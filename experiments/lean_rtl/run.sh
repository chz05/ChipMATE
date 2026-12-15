#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$(realpath "$0")")"
case ${1:-} in
  fp8|bf16) precision=$1; shift;;
  *) echo 'Usage: ./run.sh bf16|fp8 [--check] [--workers N]' >&2; exit 2;;
esac
dest="runs/${precision}_all"
export PYTHONDONTWRITEBYTECODE=1
if [[ " $* " == *" --check "* ]]; then
    exec python3 -Bu batch.py --precision "$precision" --out "$dest" "$@"
fi
export NL2CHIP="${NL2CHIP:-$PWD/NL2Chip}"
if [[ -z "${LEAN_BIN:-}" ]]; then
    LEAN_BIN=$(cd "$NL2CHIP" && elan which lean)
    export LEAN_BIN
fi
rc=0
python3 -Bu batch.py --precision "$precision" --out "$dest" "$@" || rc=$?
if [[ -f "$dest/results.json" ]]; then
    python3 -B report.py "$dest" --audit
    python3 -B diagnostics.py "$dest"
    python3 -B source_audit.py "$dest"
    python3 -B compat_audit.py "$dest" > "$dest/compatibility.log"
fi
exit "$rc"
