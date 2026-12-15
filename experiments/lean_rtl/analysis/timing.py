"""Validate fresh local responses against one archived run and release aggregate timings."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from audit_results import audit, check


def measure(source, archive, log):
    manifest, rows, _ = audit(archive)
    full = json.loads((source / "manifest.json").read_text())
    check("replay" not in full and full["prompts"] == manifest["prompts"], "Expected a fresh run")
    for field in ("model", "params", "temperatures", "scripts", "seeds", "checkpoint"):
        check(full.get(field) == manifest.get(field), f"Archive mismatch in {field}")
    for name, sha in manifest["scripts"].items():
        check(hashlib.sha256((source / "evaluator" / name).read_bytes()).hexdigest() == sha, name)
    progress = re.findall(r"^\[(\d+)/1485\] (\d+)s ", log.read_text(), re.M)
    check([int(i) for i, _ in progress] == list(range(1, len(rows)+1)), "Missing or resumed batch")
    wall = int(progress[-1][1])
    start, end, last = [], [], []
    lengths, inputs = [], []
    rejected_def = 0
    for (suite, name, seed), row in rows.items():
        folder = source / suite / name / f"sample_{seed}"
        prompt, response, result = (folder / path for path in ("prompt.txt", "response.json", "result.json"))
        check(hashlib.sha256(prompt.read_bytes()).hexdigest() == manifest["prompts"][suite][name], name)
        answer = json.loads(response.read_text())
        score = json.loads(result.read_text())
        check(answer["model"] == manifest["model"] and answer["seed"] == seed and
              answer["temperature"] == manifest["temperatures"][suite], f"Wrong request at {name}")
        usage = answer["usage"]
        check(row["tokens"] == usage["completion_tokens"] and row["finish"] == answer["finish"], name)
        check((score["suite"], score["id"], score["sample"]) == (suite, name, seed) and
              score["status"] == row["functional"] and score.get("strict", score["status"]) == row["strict"]
              and score.get("rtl", False) == bool(row["emitted_rtl"]), f"Score mismatch at {name}")
        if score["status"] == "invalid_dsl" and score.get("reason") == "Unknown name: def":
            rejected_def += 1
        lengths.append(usage["total_tokens"])
        inputs.append(usage["prompt_tokens"])
        start.append(prompt.stat().st_mtime)
        end.append(response.stat().st_mtime)
        last.append(result.stat().st_mtime)
    check(abs(max(last) - min(start) - wall) < 3, "File timestamps do not match batch time")
    return dict(samples=len(rows), wall_seconds=wall, last_response_seconds=round(max(end)-min(start), 1),
                input_tokens=sum(inputs), output_tokens=sum(row["tokens"] for row in rows.values()),
                max_input=max(inputs), max_sequence=max(lengths), rejected_def=rejected_def)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source", type=Path, help="Private run directory with the original file timestamps")
    parser.add_argument("archive", type=Path, help="Matching sanitized directory")
    parser.add_argument("log", type=Path, help="Batch log from a single uninterrupted run")
    args = parser.parse_args()
    print(json.dumps(measure(args.source, args.archive, args.log), indent=2))
