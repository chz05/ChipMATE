"""Collect immutable, identity-checked black-box caches after the freeze.

The original scorer aborts on compiler crashes. Preserve those as a separate
ungraded category only for *unselected* candidates that also fail standalone
elaboration in another compiler. Never turn a launcher error into a mismatch.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import json
import os
from pathlib import Path
import tempfile

import isolated
import loop_score as score
from rtlflow import sv


def independent_error(code):
    comp=sv.Compilation()
    comp.addSyntaxTree(sv.SyntaxTree.fromText(code.decode()))
    if not any(d.isError() for d in comp.getAllDiagnostics()):
        return False
    with tempfile.TemporaryDirectory() as tmp:
        work=Path(tmp)
        (work/'dut.sv').write_bytes(code)
        p=isolated.run(['iverilog','-g2012','-t','null','dut.sv'],cwd=work,timeout=30)
        return p.returncode in (-11,139) and b'segmentation fault' in p.stderr.lower()


def collect(root,dataset,workers):
    root=root.resolve()
    if not 1<=workers<=64 or root.is_relative_to(score.ROOT/'results'):
        raise ValueError('Use a private run and 1 to 64 workers')
    freeze,tasks,designs=score.frozen(root)
    manifest=json.loads(score.read_file(root/'manifest.json'))
    if manifest['scripts']['loop_score.py']!=score.ve.digest(Path(score.__file__).read_bytes()):
        raise ValueError('Scorer changed')
    protocol=score.protocol(freeze,dataset,tasks)
    dest=root/'collection'
    dest.mkdir(mode=0o700,exist_ok=True)
    scoring=score.ve.seal(dest/'scoring.json',protocol)
    caches=[]
    for name in ('evaluation','recheck','collection'):
        folder=root/name
        if folder.is_dir():
            if score.ve.digest(score.read_file(folder/'scoring.json'))!=scoring:
                raise ValueError('Mixed scoring environments')
            caches.append(folder)
    keys={k for k in tasks if not k.startswith('vev2/')}
    other,_=score.study.inputs(False,keys,None)
    if other.keys()!=keys:
        raise ValueError('Benchmark IDs changed')

    def one(key,h,code):
        roots=[d for d in caches if (d/key/(h+'.json')).exists()]
        if roots:
            answers={score.evaluate(d,dataset,other,scoring,key,h,code) for d in roots}
            if len(answers)!=1:
                raise RuntimeError('Conflicting replay for '+key)
            return answers.pop()
        try:
            return score.evaluate(dest,dataset,other,scoring,key,h,code)
        except RuntimeError as exc:
            row=tasks[key]
            if (not str(exc).startswith('Inspect simulator startup at ') or
                    not key.startswith('cvdp/') or any(row['pool'][row[a]]==h for a in score.ARMS)
                    or not independent_error(code)):
                raise
            return 'compiler_crash',False

    outcomes={}
    with ThreadPoolExecutor(workers) as pool:
        jobs={pool.submit(one,*k,v):k for k,v in designs.items()}
        for future in as_completed(jobs):
            outcomes[jobs[future]]=future.result()
    if (score.frozen(root)!=(freeze,tasks,designs) or
            score.protocol(freeze,dataset,tasks)!=protocol):
        raise RuntimeError('Changed scoring environment or pool')
    rows={k:[outcomes[k,h][0] if h else 'no_submission' for h in v['pool']] for k,v in tasks.items()}
    report=dict(frozen_sha256=freeze,scoring_sha256=scoring,simulations=len(outcomes),
                collector_sha256=score.ve.digest(Path(__file__).read_bytes()),tasks=rows,
                waveform_compatibility=sorted({k for (k,_),(_,c) in outcomes.items() if c}))
    score.ve.seal(dest/'scores.json',report)
    print(len(rows),'tasks,',len(outcomes),'distinct candidates,',
          sum(v[0]=='compiler_crash' for v in outcomes.values()),'standalone compiler crashes')


if __name__=='__main__':
    os.umask(0o077)
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out',required=True,type=Path)
    parser.add_argument('--dataset',required=True,type=Path)
    parser.add_argument('--workers',type=int,default=32)
    args=parser.parse_args()
    temp=Path(os.environ.get('TMPDIR') or args.out).resolve()
    tempfile.tempdir=str(temp)
    os.environ.update(TMPDIR=str(temp),TMP=str(temp),TEMP=str(temp))
    collect(args.out,args.dataset.resolve(),args.workers)
