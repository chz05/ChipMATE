"""ChipBench Verilog Gen (30 self-contained tasks), with distinct simulator and paper-gate results.

The original dataset is pinned in data/chipbench/REVISION. Only the public prompt
and the top's port/parameter declaration are used as model inputs.
"""
import importlib.util
import hashlib
import json
from pathlib import Path
import re
import subprocess
import tempfile

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data/chipbench/Verilog Gen'
SUBSETS = {'self_contain': 30}
_SCORER = ROOT.parents[1] / 'paper_repro/chipbench/chipbench_score.py'
_SPEC = importlib.util.spec_from_file_location('chipmate_strict', _SCORER)
_STRICT = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(_STRICT)


def _header(ref, tb):
    # All 30 have ANSI-style ports. Reject anything outside the port list.
    clean = re.sub(r'//[^\n]*|/\*.*?\*/', ' ', ref, flags=re.S)
    match = re.search(r'\bmodule\s+RefModule\s*(#\s*\([^;]*?\))?\s*\(([^;]*)\)\s*;', clean)
    if not match:
        raise ValueError('ChipBench header missing')
    params, ports = match.groups()
    widths = dict(re.findall(r'^`define\s+(\w+)\s+(\d+(?::\d+)?)\b', tb, re.M))
    ports = re.sub(r'`(\w+)', lambda m: widths[m[1]], ports)
    decls = []
    prefix = ''
    for item in ports.split(','):
        # Expand e.g. "input [1:0] d0, d1, d2, d3" for the common parser.
        decl = re.fullmatch(
            r'\s*((?:input|output|inout)\b\s*(?:(?:reg|logic|wire)\b\s*)?'
            r'(?:\[[^\]]+\]\s*)?)?([a-zA-Z_]\w*)\s*', item)
        if not decl or not (decl[1] or prefix):
            raise ValueError(f'Unrecognized ChipBench port {item!r}')
        prefix = re.sub(r'(?<=\w)\[', ' [', (decl[1] or prefix).strip())
        decls.append(f'{prefix} {decl[2]}')
    return ' '.join(f"module TopModule {params or ''} ({', '.join(decls)});".split())


def tasks():
    version = json.loads((ROOT/'data/chipbench/version.json').read_text())
    if (DATA.parent/'REVISION').read_text().split()[0] != version['upstream']:
        raise ValueError('Unexpected ChipBench revision')
    sc = DATA/'dataset_self_contain'
    hashes = {str(p.relative_to(DATA.parent)):hashlib.sha256(p.read_bytes()).hexdigest()
              for p in sc.iterdir() if p.is_file()}
    if hashes != version['sc_files']:
        raise ValueError('ChipBench-SC file or checksum changed')
    rows = []
    for subset, count in SUBSETS.items():
        folder = DATA / f'dataset_{subset}'
        prompts = sorted(folder.glob('Prob*_prompt.txt'))
        if len(prompts) != count:
            raise ValueError(f'{folder} has {len(prompts)} tasks, expected {count}')
        for prompt in prompts:
            name = prompt.name.removesuffix('_prompt.txt')
            ref = (folder / f'{name}_ref.sv').read_text()
            tb = (folder / f'{name}_test.sv').read_text()
            rows.append({'id': f'{subset}_{name}', 'subset': subset, 'name': name,
                         'question': prompt.read_text(), 'header': _header(ref, tb)})
    return rows


def _ref_files(task):
    folder = DATA / ('dataset_' + task['subset'])
    name = task['name']
    ref = (folder / f'{name}_ref.sv').read_text()
    tb = (folder / f'{name}_test.sv').read_text()
    return ref, tb


def _simulate(task, design, dest, report):
    if not design.strip():
        return 'no_code'
    ref, tb = _ref_files(task)
    # Keep the simulator's large dumpfile and executable transient.
    with tempfile.TemporaryDirectory(dir=dest) as tmp:
        folder = Path(tmp)
        (folder / 'dut.sv').write_text(design)
        (folder / 'ref.sv').write_text(ref)
        (folder / 'tb.sv').write_text(tb)
        cmd = ['iverilog', '-g2012', '-o', 's.vvp', '-s', 'tb', 'dut.sv', 'ref.sv', 'tb.sv']
        with (dest / 'chipbench_compile.log').open('w') as log:
            compile_sv = subprocess.run(cmd, cwd=folder, stdout=log, stderr=subprocess.STDOUT, timeout=30)
        if compile_sv.returncode:
            return 'compile_fail'
        sim = subprocess.run(['vvp', 's.vvp'], cwd=folder, capture_output=True, text=True,
                             errors='replace', timeout=60)
        (dest / 'chipbench_sim.log').write_text(sim.stdout + sim.stderr)
        if re.search(r'^TIMEOUT\s*$', sim.stdout, re.M):
            return 'timeout'
        if sim.returncode:
            return 'simulation_error'
        # All 30 upstream benches report a positive sample count. No success on
        # absent, duplicate, or empty reports, even if the simulator exited 0.
        counts = re.findall(r'^Mismatches:\s*(\d+)\s+in\s+(\d+) samples\s*$', sim.stdout, re.M)
        if len(counts) != 1 or int(counts[0][1]) <= 0:
            return 'evaluation_error'
        mismatches, samples = map(int, counts[0])
        report.update(mismatches=mismatches, samples=samples)
        return 'pass' if not mismatches else 'mismatch'


def score(task, design: str, dest: Path) -> str:
    """Return functional verdict and log ChipMATE's eight extra spec gates separately."""
    dest.mkdir(parents=True, exist_ok=True)
    report = {'id': task['id']}
    try:
        functional = _simulate(task, design, dest, report)
    except subprocess.TimeoutExpired as exc:
        functional = 'timeout'
        report['error'] = str(exc)
    except OSError as exc:
        functional = 'evaluation_error'
        report['error'] = str(exc)
    strict = functional
    if (functional == 'pass' and task['subset'] == 'self_contain'
            and task['name'] in _STRICT.STRICT_PROBLEMS_FINAL):
        failed, reason = _STRICT.strict_check_fail(task['name'], design)
        if failed:
            strict = 'spec_violation'
            report['reason'] = reason
    report.update(functional=functional, strict=strict)
    (dest / 'chipbench.json').write_text(json.dumps(report, indent=2) + '\n')
    return functional
