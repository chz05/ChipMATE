"""Score the paired SC diagnostic without changing any original run files."""
import csv
import hashlib
import json
import re
from collections import Counter
from concurrent.futures import ThreadPoolExecutor

from direct_control import OUT, ROOT, RUN, sc, run_paths
from batch import BASELINE_SETTINGS as SETTINGS, TEMP, write_json


def check_module(src):
    # Only accept standalone, self-contained RTL. Never repair the candidate.
    code = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', src, flags=re.S).strip()
    if (not re.fullmatch(r'module\s+TopModule\b.*\bendmodule', code, re.S)
            or len(re.findall(r'\b(?:module|endmodule)\b', code)) != 2):
        return 'invalid_module'
    if (re.search(r'[\x60"\\]|\$(?!(?:clog2|signed|unsigned|bits|countones)\b)', code)
            or re.search(r'\b(?:RefModule|tb|bind|import|export|extern|force|release|program|primitive|config|specify|include)\b', code)):
        return 'unsupported_construct'
    return None


def evaluate(task):
    name = task['id']
    dest = OUT/name
    lean = json.loads((RUN/'chipbench'/name/'sample_0/result.json').read_text())
    ans = json.loads((dest/'response.json').read_text())
    assert ans['model'] == manifest['model'] and ans['seed'] == lean['sample'] == 0
    assert ans['temperature'] == TEMP['chipbench'] == manifest['temperatures']['chipbench']
    original = (RUN/'chipbench'/name/'sample_0/prompt.txt').read_text()
    direct = (dest/'prompt.txt').read_text()
    spec = task['question'].strip()
    assert spec in original and spec in direct
    # The original Lean wrapper connects outputs to nets. The direct prompt
    # retains the public declaration's storage classes (reg on 23 tasks).
    header = task['header']
    assert header in direct and re.sub(r'\breg\b', 'wire', header) in original
    src = (dest/'candidate.sv').read_text()
    if ans['finish'] != 'stop':
        reject = 'generation_limit' if ans['finish']=='length' else 'no_code'
    else:
        reject = check_module(src)
    if reject:
        report = dict(id=name, functional=reject, strict=reject)
        write_json(dest/'chipbench.json', report)
    else:
        sc.score(task, src, dest)
        report = json.loads((dest/'chipbench.json').read_text())
    return dict(task=name, lean=lean['status'], direct=report['functional'],
                lean_strict=lean.get('strict', lean['status']), direct_strict=report['strict'],
                lean_tokens=lean['tokens'], direct_tokens=ans['usage']['completion_tokens'])


if __name__ == '__main__':
    args, OUT, RUN = run_paths()
    manifest = json.loads((RUN/'manifest.json').read_text())
    assert manifest.get('checkpoint',{'precision':'fp8'})['precision']==args.precision
    assert manifest['params'] == SETTINGS
    assert manifest['scripts']['bench_chipbench.py'] == hashlib.sha256((ROOT/'bench_chipbench.py').read_bytes()).hexdigest()
    tasks = sc.tasks()
    assert len(tasks) == 30
    ready = [t for t in tasks if (OUT/t['id']/'candidate.sv').is_file()]
    with ThreadPoolExecutor(4) as pool:
        rows = list(pool.map(evaluate, ready))
    outcomes = {key:Counter(r[key] for r in rows) for key in ('lean', 'direct', 'lean_strict', 'direct_strict')}
    print(f'{len(rows)}/30', outcomes)
    if len(rows) == len(tasks):
        with (OUT/'paired.csv').open('w', newline='') as f:
            writer = csv.DictWriter(f, fieldnames=rows[0])
            writer.writeheader()
            writer.writerows(rows)
        write_json(OUT/'summary.json', dict(model=manifest['model'], precision=args.precision, params=SETTINGS, seed=0,
                   temperature=TEMP['chipbench'], revision=manifest['chipbench_revision'],
                   scorer_sha256=manifest['scripts']['bench_chipbench.py'], n=len(rows), outcomes=outcomes))
