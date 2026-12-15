"""Publish one completed Pythagoras or Seed Coder run without exporting raw artifacts.

Run from the experiment directory:
    python3 -B results/export_run.py SOURCE_RUN results/pythagoras_bf16

Read manifest.json, runtime.json, results.json and summary.json. Regenerate both
CSVs from the native scores, validate the staged archive, then publish it.
"""
import argparse
from copy import deepcopy
import csv
import json
import math
import re
import sys
import tempfile
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
from audit_results import CHECKPOINTS, MODES, SEEDS, SIZES, audit, check, index, sample_key, totals

PARSERS = {"pythagoras_bf16": "qwen3", "seed_coder_bf16": None}
OUTCOMES = {
    "pass", "mismatch", "generation_limit", "no_code", "invalid_dsl", "lean_compile_fail",
    "interface_fail", "compile_fail", "timeout", "tb_incompat", "testbench_error",
    "evaluation_error", "simulation_error", "simulation_fail",
}


def load(path):
    return json.loads(path.read_text(encoding="utf-8"))


def save(path, obj):
    path.write_text(json.dumps(obj, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def write_csv(path, rows):
    with path.open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


def manifest_fields(source):
    # Only release task IDs, prompt hashes and settings matching the archived protocol.
    baseline = load(HERE / "bf16_all" / "manifest.json")
    run = next((name for name in PARSERS
                if source["model"] == CHECKPOINTS[name][1].split("/")[1]), None)
    check(run is not None, "Unsupported model")
    pinned = dict(zip(("precision", "repository", "revision"), CHECKPOINTS[run]))
    check(all(source["checkpoint"][k] == v for k, v in pinned.items()), "Checkpoint mismatch")
    check("replay" not in source, "Expected a fresh generation run")
    manifest = {"model": source["model"], "checkpoint": pinned}
    for key in ("chipbench_subset", "chipbench_revision", "params", "temperatures", "seeds", "prompts"):
        check(source[key] == baseline[key], f"Protocol differs on {key}")
        manifest[key] = baseline[key]
    allowed = set(baseline["scripts"]) | {"model_batch.py", "client.py"}
    hashes = {name: value for name, value in source["scripts"].items() if name in allowed}
    check(set(baseline["scripts"]) <= hashes.keys(), "Missing evaluator hashes")
    check(all(re.fullmatch("[0-9a-f]{64}", h) for h in hashes.values()), "Bad evaluator hash")
    for name, expected in baseline["scripts"].items():
        if name != "batch.py":
            check(hashes[name] == expected, f"Evaluator differs on {name}")
    manifest["scripts"] = hashes
    return run, manifest


def runtime_fields(raw, run, manifest):
    fields = ("revision", "dtype", "quantization", "vllm", "max_num_seqs",
              "gpu_memory_utilization", "max_model_len", "loaded_gib", "tensor_parallel_size",
              "kv_cache_dtype", "enable_prefix_caching", "reasoning_parser")
    rt = {"model": Path(raw["model"]).name, **{k: raw[k] for k in fields}}
    check(rt["model"] == manifest["model"] and rt["revision"] == manifest["checkpoint"]["revision"],
          "Runtime model or revision mismatch")
    check(rt["dtype"] in ("torch.bfloat16", "bfloat16") and rt["quantization"] in ("None", None),
          "Expected unquantized BF16")
    check(rt["reasoning_parser"] == PARSERS[run], "Unexpected reasoning parser")
    check(re.fullmatch(r"[0-9]+(?:\.[0-9]+){1,3}", rt["vllm"]), "Invalid vLLM version")
    check(rt["kv_cache_dtype"] in ("auto", "bfloat16", "float16", "fp8", "fp8_e4m3", "fp8_e5m2"),
          "Unexpected KV cache dtype")
    check(isinstance(rt["enable_prefix_caching"], bool), "Invalid prefix cache setting")
    check(re.fullmatch("[1-9][0-9]*", str(rt["tensor_parallel_size"])), "Invalid parallelism")
    for key in ("max_num_seqs", "max_model_len"):
        check(type(rt[key]) is int and rt[key] > 0, f"Invalid {key}")
    for key in ("gpu_memory_utilization", "loaded_gib"):
        check(type(rt[key]) in (int, float) and math.isfinite(rt[key]) and rt[key] > 0, f"Bad {key}")
    check(rt["gpu_memory_utilization"] <= 1, "Invalid GPU memory utilization")
    return rt


def validate_summary(source, computed):
    """Accept either a complete seed-zero summary or the original five-draw mean."""
    if source == computed:
        return
    legacy = deepcopy(computed)
    for section in [*legacy["suites"].values(), legacy["chipmate_combined"]]:
        for mode in MODES:
            scores = section[mode]
            del scores["first_passed"]
            scores["pass_at_1"] = scores["passed_samples"] / section["samples"]
    check(source == legacy, "Incomplete or inconsistent source summary")


def tables(source, dest, manifest):
    tasks = [(s, t) for s, entries in manifest["prompts"].items() for t in entries]
    expected = {(s, t, i) for s, t in tasks for i in SEEDS}
    raw = index(load(source / "results.json"), sample_key, expected, "results.json")
    records, samples, by_task, groups = [], [], [], {}
    for suite, task in tasks:
        group = []
        for seed in SEEDS:
            r = raw[suite, task, seed]
            status = r["status"]
            check(status in OUTCOMES, "Unexpected status")
            check(r["finish"] in ("stop", "length"), "Unexpected finish reason")
            check(r.get("strict", status) in (status, "spec_violation"), "Unexpected strict status")
            check(type(r["tokens"]) is int and type(r.get("rtl", False)) is bool, "Invalid sample")
            record = dict(suite=suite, id=task, sample=seed, tokens=r["tokens"], finish=r["finish"])
            if "rtl" in r:
                record["rtl"] = r["rtl"]
            record["status"] = status
            if "strict" in r:
                record["strict"] = r["strict"]
            records.append(record)
            group.append(dict(suite=suite, task=task, sample=seed, tokens=r["tokens"],
                              emitted_rtl=int(r.get("rtl", False)), functional=status,
                              strict=r.get("strict", status)))
        groups[suite, task] = group
        samples.extend(group)
        stats = totals([group])
        by_task.append(dict(suite=suite, task=task, samples_passed=stats["strict"]["passed_samples"],
                            functional_passed=stats["functional"]["passed_samples"], emitted=stats["rtl"],
                            tokens=sum(r["tokens"] for r in group),
                            **{f"sample_{r['sample']}": r["strict"] for r in group}))
    suites = {s: totals([g for (key, _), g in groups.items() if key == s]) for s in SIZES}
    summary = dict(suites=suites, chipmate_combined=totals(list(groups.values())))
    validate_summary(load(source / "summary.json"), summary)
    save(dest / "summary.json", summary)
    records.sort(key=lambda r: (r["suite"], r["id"], r["sample"]))
    lines = [json.dumps(r, separators=(",", ":"), allow_nan=False) for r in records]
    (dest / "results.json").write_text("[\n" + ",\n".join(lines) + "\n]\n", encoding="utf-8")
    write_csv(dest / "samples.csv", samples)
    write_csv(dest / "tasks.csv", by_task)


def export_run(source, target, runtime=None):
    source, target = source.resolve(), target.resolve()
    check(source != target and source not in target.parents and target not in source.parents,
          "Keep the source run and archive in separate directories")
    run, manifest = manifest_fields(load(source / "manifest.json"))
    if target.name in CHECKPOINTS or target.name == "fp8_all":
        check(target.name == run, "Target directory names a different checkpoint")
    rt = runtime_fields(load(runtime or source / "runtime.json"), run, manifest)
    target.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=target.parent) as tmp:
        stage = Path(tmp) / run
        stage.mkdir()
        save(stage / "manifest.json", manifest)
        save(stage / "runtime.json", rt)
        tables(source, stage, manifest)
        audit(stage)
        if target.exists() and any(target.iterdir()):
            identical = {p.name for p in target.iterdir()} == {p.name for p in stage.iterdir()}
            check(identical and all(not p.is_symlink() and p.is_file() and
                                    p.read_bytes() == (stage / p.name).read_bytes()
                                    for p in target.iterdir()), "Conflicting export exists. Choose a fresh destination.")
            return
        stage.rename(target)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Local, completed run")
    parser.add_argument("target", type=Path, help="New or empty public archive directory")
    parser.add_argument("--runtime", type=Path, help="Override the source run's runtime.json")
    args = parser.parse_args()
    try:
        export_run(args.source, args.target, args.runtime)
    except (OSError, KeyError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    print(f"Verified and exported {sum(SIZES.values())} tasks x {len(SEEDS)} seeds to {args.target}")


if __name__ == "__main__":
    main()
