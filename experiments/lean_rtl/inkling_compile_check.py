"""Resolve the one CVDP compiler crash before resuming the standard scoring command.

The original CVDP scorer reports compile_fail, but the infrastructure guard
requires inspection of a compiler crash. Only accept that underlying verdict for
this exact frozen candidate after reproducing it and confirming the RTL errors
with an independent SystemVerilog frontend. Do not change or resample the RTL.
"""
import fcntl
from importlib.metadata import version
import resource
import tempfile
from pathlib import Path

import pyslang
import bench_cvdp
from inkling_pair import OUT, pair, require
import study_score as scorer

TASK = 'cvdp/cvdp_copilot_sync_lifo_0001'
DESIGN = '880b64c8b0a4d051a89da32553c9b770779df5620e633fb6bd35a1e353e9d5ba'


def diagnose(design):
    require(scorer.digest(design.encode()) == DESIGN, 'Unrecognized candidate')
    tree = pyslang.SyntaxTree.fromText(design)
    compilation = pyslang.Compilation()
    compilation.addSyntaxTree(tree)
    diagnostics = compilation.getAllDiagnostics()
    errors = [str(d.code) for d in diagnostics if d.isError()]
    report = pyslang.DiagnosticEngine.reportAll(tree.sourceManager, diagnostics)
    require(errors == ['DiagCode(TooFewArguments)'] * 3
            and report.count("too few arguments for '$bits'") == 3,
            'Unconfirmed design errors')
    return errors


def reproduce(task, design, dest):
    status = bench_cvdp.score(task, design, dest)
    raw = (dest / 'cvdp.log').read_bytes()
    require(status == 'compile_fail' and raw.startswith(b'Segmentation fault')
            and b"['iverilog'," in raw and b'exit status 139' in raw,
            'The original compile failure was not reproduced')
    scorer.legacy.check_logs(dest)
    return status


def main():
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    root = OUT / 'lean'
    with (root / '.score.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        frozen, _, designs = scorer.frozen_designs(root, True)
        require(pair.read(root / 'scoring.json') == scorer.protocol(frozen, True, None),
                'Scoring environment changed')
        design = designs[TASK].decode()
        errors = diagnose(design)
        task, = [t for t in bench_cvdp.tasks() if 'cvdp/'+t['id'] == TASK]
        with tempfile.TemporaryDirectory() as tmp:
            reproduce(task, design, Path(tmp))
        # Keep the normal hash chain and the real, unmodified benchmark verdict.
        dest = root / 'evaluation' / TASK
        verdict = scorer.legacy.evaluate(dest, task, reproduce, design, pair.sha(root / 'scoring.json'))
        require(verdict == 'compile_fail', 'Unexpected verdict')
        evidence = dict(task=TASK, design_sha256=DESIGN, pyslang=version('pyslang'),
                        diagnostics=errors, iverilog_exit=139, outcome=verdict,
                        script_sha256=pair.sha(Path(__file__).resolve()),
                        log_sha256=pair.sha(dest / 'cvdp.log'))
        pair.seal(root / 'compiler_check.json', evidence)
        print(evidence)


if __name__ == '__main__':
    main()
