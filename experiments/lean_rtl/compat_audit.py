"""Recheck three upstream Icarus compatibility failures. Never rewrite primary results."""
from pathlib import Path
import json
import re
import sys
from bench_vev2 import tasks, synth_tb, simulate


def check(t, run):
    name=t['id']
    ref=t['ref']
    tb=synth_tb(ref)
    if name.startswith('Prob097_'):
        # Keep the actual input called i. Give the loop counter a distinct identifier.
        tb=tb.replace('total=0, i;', 'total=0, stim_iter;').replace(
            'for (i=0; i<200; i=i+1)', 'for (stim_iter=0; stim_iter<200; stim_iter=stim_iter+1)')
    else:
        # These two references use a plain 4-bit enum with implicit values 0..9.
        # Icarus 11 cannot compile the explicit enum casts. Keep the 4-state encoding.
        pattern=r'typedef enum logic\[3:0\]\s*\{([^{}]+)\}\s*States;'
        m=re.search(pattern,ref)
        labels=[s.strip() for s in m[1].split(',')]
        if labels != ['S','S1','S11','S110','B0','B1','B2','B3','Count','Wait']:
            raise ValueError(name)
        params=', '.join(f"{label}=4'd{i}" for i,label in enumerate(labels))
        ref=re.sub(pattern,'typedef logic [3:0] States;\n  localparam logic [3:0] '+params+';',ref)
        ref=ref.replace("States'(", "(")
    out=run/'compatibility'/name
    out.mkdir(parents=True,exist_ok=True)
    (out/'RefModule.sv').write_text(ref)
    (out/'tb.sv').write_text(tb)
    outcome={'positive_control':simulate(ref.replace('RefModule','TopModule',1),ref,tb),'samples':{}}
    if outcome['positive_control']!='pass':
        raise RuntimeError(name)
    for f in sorted((run/'vev2'/name).glob('sample_*/result.json')):
        r=json.loads(f.read_text())
        design=f.parent/'Design.sv'
        result=simulate(design.read_text(),ref,tb) if r.get('rtl') else r['status']
        outcome['samples'][f.parent.name]={'original':r['status'],'compatible':result}
    return outcome


if __name__=='__main__':
    run = Path(sys.argv[1]) if len(sys.argv)>1 else Path(__file__).resolve().parent/'runs/bf16_all'
    audit={t['id']:check(t,run) for t in tasks() if t['id'][:7] in ('Prob097','Prob151','Prob156')}
    (run/'compatibility/audit.json').write_text(json.dumps(audit,indent=2)+'\n')
    print(json.dumps(audit,indent=2))

    if (run/'results.json').is_file() and all(len(r['samples'])==5 for r in audit.values()):
        originals = json.loads((run/'results.json').read_text())
        rows = []
        for r in originals:
            a = r['status']
            if r['suite']=='vev2' and r['id'] in audit:
                v=audit[r['id']]['samples'][f"sample_{r['sample']}"]
                if a!=v['original']:
                    raise ValueError('Cached result differs')
                a=v['compatible']
            rows.append(dict(suite=r['suite'],id=r['id'],sample=r['sample'],functional=a,
                             strict=r.get('strict',a)))
        def compute(rows):
            if len({(r['suite'],r['id'],r['sample']) for r in rows})!=len(rows):
                raise ValueError('duplicate samples')
            result={}
            for col in ('functional','strict'):
                passed = [r for r in rows if r[col]=='pass']
                solved = len({(r['suite'],r['id']) for r in passed})
                result[col]=dict(passed_samples=len(passed),solved=solved,pass_at_1=len(passed)/len(rows),
                                 pass_at_5=solved/(len(rows)//5))
            return result
        adjusted = {'vev2':compute([r for r in rows if r['suite']=='vev2']), 'combined':compute(rows)}
        (run/'compatibility/summary.json').write_text(json.dumps(adjusted,indent=2)+'\n')
        print(json.dumps(adjusted,indent=2))
