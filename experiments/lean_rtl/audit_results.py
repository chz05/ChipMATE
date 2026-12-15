"""Cross-check the five archived Lean-to-RTL runs without model or simulator access."""
import argparse
import csv
import json
import math
import re
from collections import Counter
from pathlib import Path

# The original FP8 manifest predates checkpoint metadata. Its replay pins the weights.
CHECKPOINTS = {
    "fp8_replay": ("fp8", "PrincetonPLI/Goedel-Prover-V3-FP8",
                   "88630c2b801302bd4f6528abb0963371ddd4dbff"),
    "bf16_all": ("bf16", "PrincetonPLI/Goedel-Prover-V3",
                 "a3c768ef80fa584bee63777bc68eecaf6c0858ca"),
    "pythagoras_bf16": ("bf16", "Pythagoras-LM/Pythagoras-Prover-32B",
                        "de862fe8358461b5b90e95d25609929d4ff6ef9d"),
    "seed_coder_bf16": ("bf16", "ByteDance-Seed/Seed-Coder-8B-Instruct",
                        "1c5af72afa21c22c9272a0b60a3a404195e88fcd"),
}
RUNS = ("fp8_all", *CHECKPOINTS)
SIZES = {"vev2": 156, "rtllm": 33, "chipbench": 30, "cvdp": 78}
SEEDS = range(5)
MODES = ("functional", "strict")


def check(ok, message):
    if not ok:
        raise ValueError(message)


def read_csv(path):
    with path.open(encoding="utf-8", newline="") as stream:
        return list(csv.DictReader(stream))


def index(rows, key, expected, label):
    result = {key(row): row for row in rows}
    check(len(rows) == len(result), f"{label} has duplicate keys")
    mismatch = set(result) ^ expected
    check(not mismatch, f"{label} has missing or extra keys {sorted(mismatch)[:4]}")
    return result


def sample_key(row):
    check(type(row["sample"]) is int, "Expected integer sample number")
    return row["suite"], row["id"], row["sample"]


def totals(groups):
    rows = [r for group in groups for r in group]
    first = [index(group, lambda r: r["sample"], set(SEEDS), "task seeds")[0]
             for group in groups]
    stats = dict(total_tasks=len(groups), samples=len(rows), completed=len(rows),
                 pending=0, rtl=sum(r["emitted_rtl"] for r in rows),
                 outcomes=dict(Counter(r["functional"] for r in rows)))
    # Both rates count tasks. Keep the total over all draws for diagnostics.
    for mode in MODES:
        counts = [sum(r[mode] == "pass" for r in group) for group in groups]
        first_passed = sum(r[mode] == "pass" for r in first)
        passed, solved = sum(counts), sum(c > 0 for c in counts)
        stats[mode] = dict(passed_samples=passed, first_passed=first_passed, solved=solved,
                           pass_at_1=first_passed / len(groups), pass_at_5=solved / len(groups))
    return stats


def compare(expected, actual, label):
    for key, value in expected.items():
        other = actual[key]
        if key in MODES:
            compare(value, other, f"{label}/{key}")
            continue
        if key == "first_passed":
            check(type(other) is int, f"{label}/{key} must be an integer")
        ok = (math.isclose(value, other, rel_tol=0, abs_tol=1e-12)
              if isinstance(value, float) else value == other)
        check(ok, f"{label}/{key} expected {value}, found {other}")


def audit(path):
    def load(name):
        return json.loads((path / name).read_text(encoding="utf-8"))

    manifest = load("manifest.json")
    run = path.name
    if run in CHECKPOINTS:
        checkpoint = manifest["checkpoint"]
        for field, expected in zip(("precision", "repository", "revision"), CHECKPOINTS[run]):
            check(checkpoint[field] == expected, f"Unexpected checkpoint {field}")
    if run in ("pythagoras_bf16", "seed_coder_bf16"):
        expected_model = CHECKPOINTS[run][1].split("/")[1]
        scripts = manifest["scripts"]
        drivers = set(scripts) & {"model_batch.py", "client.py"}
        check(len(drivers) == 1, "Missing or ambiguous model driver")
        check(all(re.fullmatch("[0-9a-f]{64}", digest) for digest in scripts.values()), "Bad script hash")
        runtime = load("runtime.json")
        check(runtime["revision"] == checkpoint["revision"] and runtime["model"] == expected_model,
              "Unexpected runtime identity")
        check(runtime["dtype"] in ("torch.bfloat16", "bfloat16") and runtime["quantization"] in ("None", None),
              "Unexpected effective precision")
    else:
        expected_model = "Goedel-Prover-V3"
    check(manifest["model"] == expected_model, f"Expected model {expected_model}")
    prompts = manifest["prompts"]
    check(manifest["seeds"] == list(SEEDS), "Unexpected seed list")
    check({s: len(v) for s, v in prompts.items()} == SIZES, "Unexpected suite sizes")
    tasks = {(s, t) for s, hashes in prompts.items() for t in hashes}
    for suite, task in tasks:
        check(re.fullmatch("[0-9a-f]{64}", prompts[suite][task]), f"Bad hash for {task}")
        check(suite != "chipbench" or task.startswith("self_contain_"), f"Not SC: {task}")
    keys = {(s, t, i) for s, t in tasks for i in SEEDS}
    raw = index(load("results.json"), sample_key, keys, "results.json")
    samples = index(read_csv(path / "samples.csv"),
                    lambda r: (r["suite"], r["task"], int(r["sample"])), keys, "samples.csv")
    by_task = index(read_csv(path / "tasks.csv"), lambda r: (r["suite"], r["task"]),
                    tasks, "tasks.csv")
    normalized = {}
    for key, row in raw.items():
        status = row["status"]
        strict = row.get("strict", status)
        check(strict == status or (key[0] == "chipbench" and status == "pass"
                                   and strict == "spec_violation"), f"Invalid strict result {key}")
        rtl = row.get("rtl", False)
        check(isinstance(rtl, bool) and (status != "pass" or rtl), f"Bad RTL flag {key}")
        record = dict(tokens=row["tokens"], emitted_rtl=int(rtl), functional=status, strict=strict)
        check(all(samples[key][k] == str(v) for k, v in record.items()), f"samples.csv {key}")
        check(type(row["tokens"]) is int and 0 <= row["tokens"] <= manifest["params"]["max_tokens"],
              f"Invalid token count {key}")
        check(row["finish"] in ("stop", "length"), f"Invalid finish reason {key}")
        normalized[key] = dict(record, sample=row["sample"], finish=row["finish"])

    groups = {}
    for key, row in by_task.items():
        group = [normalized[(*key, i)] for i in SEEDS]
        groups[key] = group
        stats = totals([group])
        expected = dict(samples_passed=stats["strict"]["passed_samples"],
                        functional_passed=stats["functional"]["passed_samples"],
                        emitted=stats["rtl"], tokens=sum(r["tokens"] for r in group))
        expected.update({f"sample_{r['sample']}": r["strict"] for r in group})
        check(all(row[k] == str(v) for k, v in expected.items()), f"tasks.csv {key}")

    summary = load("summary.json")
    check(set(summary["suites"]) == set(SIZES), "Unexpected suites in summary")
    computed = {}
    for suite in [*SIZES, "total"]:
        subset = [g for (s, _), g in groups.items() if suite == "total" or s == suite]
        computed[suite] = totals(subset)
        stored = summary["chipmate_combined"] if suite == "total" else summary["suites"][suite]
        compare(computed[suite], stored, suite)
    return manifest, normalized, computed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("root", nargs="?", type=Path, default=Path(__file__).resolve().parent / "results")
    args = parser.parse_args()
    manifests, records, stats = {}, {}, {}
    for run in RUNS:
        try:
            manifests[run], records[run], stats[run] = audit(args.root / run)
        except (OSError, KeyError, TypeError, ValueError, csv.Error) as exc:
            parser.error(f"{run} failed audit: {exc}")
    for run in RUNS[1:]:
        for field in ("prompts", "params", "temperatures", "chipbench_revision", "chipbench_subset"):
            if manifests[run][field] != manifests["fp8_all"][field]:
                parser.error(f"{run} disagrees with fp8_all on {field}")
    baseline = manifests["bf16_all"]["scripts"]
    for run in ("pythagoras_bf16", "seed_coder_bf16"):
        scripts = manifests[run]["scripts"]
        for script in ("rtlflow.py", *(f"bench_{name}.py" for name in SIZES)):
            if scripts.get(script) != baseline[script]:
                parser.error(f"{run} differs from Goedel BF16 on {script}")
    for key, original in records["fp8_all"].items():
        if records["fp8_replay"][key] != original:
            parser.error(f"FP8 replay disagrees on {key}")

    print("Run                 Suite          Functional @1       @5    Strict @1       @5")
    for run in RUNS:
        for suite, row in stats[run].items():
            print(f"{run:19} {suite:11}"
                  f" {row['functional']['pass_at_1']:15.2%} {row['functional']['pass_at_5']:8.2%}"
                  f" {row['strict']['pass_at_1']:12.2%} {row['strict']['pass_at_5']:8.2%}")
    print("Both rates use task counts. Pass@1 uses seed 0. Pass@5 accepts a pass from any seed 0-4.")
    print("Verified 297 tasks x 5 seeds per run. All five manifests agree on prompt hashes and sampling parameters.")
    print("All 1,485 FP8 replay rows match on tokens, finish reason, RTL flag and both verdicts.")
    print("This audit checks archived records only. It does not compare raw model text or rerun simulation.")


if __name__ == "__main__":
    main()
