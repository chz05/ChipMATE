#!/usr/bin/env bash
set -euo pipefail
umask 077
cd "$(dirname "$(realpath "$0")")"
if [[ $# == 0 ]]; then
    echo 'Usage: ./run.sh bf16|pythagoras_bf16|seed_coder_bf16|oprover_bf16 [--check] [--workers N] [--max-tokens N] [--no-tutorial] [--compiler cktlean]' >&2
    exit 2
fi
checkpoint=$1
shift
export PYTHONDONTWRITEBYTECODE=1
exec python3 -Bu batch.py --checkpoint "$checkpoint" --audit "$@"
