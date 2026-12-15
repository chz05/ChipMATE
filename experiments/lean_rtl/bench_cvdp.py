"""CVDP cid003. Only the specification and interface go to the generator."""
import hashlib
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data/cvdp'
SOURCE = DATA / 'cvdp_v1.1.0_nonagentic_code_generation_no_commercial.jsonl'
SHA256 = 'cbcd81295561ebb16e4d857e096f4d9908d042c33aff3b58abf236e868411857'
PYTHON = Path(os.environ.get('CVDP_PYTHON', sys.executable)).absolute()
sys.path.insert(0, str(ROOT.parents[1]))
from paper_repro.cvdp.eval_cvdp_verilog import RUNNER_TEMPLATE, parse_results_xml


def _headers():
    result = {}
    for line in (DATA/'interfaces.txt').read_text().splitlines():
        if not line.strip() or line.startswith('#'):
            continue
        top, inputs, outputs, *params = (field.strip() for field in line.split('|'))
        ports = []
        for direction, fields in [('input', inputs), ('output', outputs)]:
            for token in fields.split():
                name, _, width = token.partition(':')
                packed = f'[{int(width)-1}:0] ' if width else ''
                ports.append(f'{direction} {packed}{name}')
        decl = ', '.join('parameter ' + part for part in params[0].split()) if params else ''
        prefix = f'module {top}' + (f' #({decl})' if decl else '')
        if top in result:
            raise ValueError(f'duplicate CVDP header {top}')
        result[top] = f"{prefix} ({', '.join(ports)});"
    return result


def tasks():
    if hashlib.sha256(SOURCE.read_bytes()).hexdigest() != SHA256:
        raise ValueError('CVDP source hash mismatch')
    headers = _headers()
    result = []
    for row in map(json.loads, SOURCE.read_text().splitlines()):
        if 'cid003' not in row['categories']:
            continue
        files = row['harness']['files']
        env = {k.strip(): v.strip() for k, v in
               (line.split('=', 1) for line in files['src/.env'].splitlines() if '=' in line)}
        top, module = env['TOPLEVEL'], env['MODULE']
        if env['SIM'] != 'icarus' or f'src/{module}.py' not in files:
            raise ValueError(f'invalid CVDP test harness {top}')
        question = row['input']['prompt']
        for name, context in row['input']['context'].items():
            question += f'\n\n{name}\n{context}'
        result.append(dict(id=row['id'], question=question, header=headers.pop(top),
                           _files=files, _top=top, _module=module))
    if headers or len(result) != 78:
        raise ValueError('expected all 78 CVDP cid003 problems')
    return result


def _simulate(task, design, dest, work, timeout):
    src = work/'src'
    src.mkdir()
    for name, content in task['_files'].items():
        path = Path(name)
        if path.parent == Path('src') and path.suffix == '.py':
            (src/path.name).write_text(content)
    dut = work/'dut.sv'
    dut.write_text(design)
    top, module = task['_top'], task['_module']
    env = {k: os.environ[k] for k in ('PATH', 'TMPDIR', 'LANG') if k in os.environ}
    env.update(PATH=f"{PYTHON.parent}:{env['PATH']}", HOME=str(work), PYTHONDONTWRITEBYTECODE='1',
               COCOTB_RANDOM_SEED='42', PYTHONHASHSEED='42', PYTHONPATH=str(src),
               SIM='icarus', TOPLEVEL_LANG='verilog', TOPLEVEL=top, MODULE=module,
               VERILOG_SOURCES=str(dut), PYTEST_DISABLE_PLUGIN_AUTOLOAD='1')
    if top == 'fsm_seq_detector':
        # This test consumes individual input/expectation sequences from the original
        # pytest runner via two environment variables, not cocotb plusargs.
        xml = work/'pytest.xml'
        cmd = [str(PYTHON), '-m', 'pytest', '-q', str(src/'test_runner.py'), f'--junitxml={xml}']
    else:
        xml = work/'results/results.xml'
        script = work/'run.py'
        runner = RUNNER_TEMPLATE.format(sim='icarus', toplevel=top, module=module,
                                        sources=[str(dut)], work_dir=str(work))
        script.write_text('import random\nrandom.seed(42)\n' + runner)
        cmd = [str(PYTHON), str(script)]
    log = dest/'cvdp.log'
    with log.open('wb') as stream:
        p = subprocess.Popen(cmd, cwd=work, env=env, stdout=stream,
                             stderr=subprocess.STDOUT, start_new_session=True)
        try:
            p.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(p.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            p.wait()
            return 'timeout'
    if not xml.exists():
        return 'compile_fail' if not (work/'sim_build/sim.vvp').exists() else 'evaluation_error'
    (dest/'cvdp.xml').write_bytes(xml.read_bytes())
    passed, failures, errors, _ = parse_results_xml(xml)
    skipped = sum(1 for _ in ET.parse(xml).iter('skipped'))
    if errors or skipped or not (passed + failures):
        return 'evaluation_error'
    if failures:
        text = log.read_text(errors='replace')
        if re.search(r'AttributeError:|ModuleNotFoundError:|ImportError:|KeyError:|TypeError:', text):
            return 'tb_incompat'
        return 'mismatch'
    return 'pass' if not p.returncode and passed else 'evaluation_error'


def score(task, design, dest):
    dest = Path(dest)
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='cvdp-') as work:
        return _simulate(task, design, dest, Path(work), timeout=300)
