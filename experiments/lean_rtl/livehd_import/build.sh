#!/usr/bin/env bash
# Only build the official pass.lean certificate/fast-expression code we call.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
rev=7c39cc19c489b2a74b18e6b178ba9105f568d96e
output=${1:?provide path to the lean-cell executable}
mkdir -p "$(dirname "$output")"
cache="$(dirname "$output")/livehd-$rev"
mkdir -p "$cache"
while read -r hash rel; do
    f="$cache/${rel##*/}"
    if [[ ! -s "$f" ]]; then
        curl --fail --silent --show-error --location --retry 2 \
             "https://raw.githubusercontent.com/masc-ucsc/livehd/$rev/$rel" -o "$f.part"
        printf '%s  %s\n' "$hash" "$f.part" | sha256sum -c --status -
        mv "$f.part" "$f"
    fi
    printf '%s  %s\n' "$hash" "$f" | sha256sum -c --status -
done < "$here/upstream.sha256"
"${CXX:-g++}" -std=c++20 -ffunction-sections -fdata-sections -I"$cache" \
    "$here/lean_cell.cpp" "$cache"/{certificate_ir,memory_lowering,lean_format,emit_legacy_fast_model}.cpp \
    -Wl,--gc-sections -o "$output"
