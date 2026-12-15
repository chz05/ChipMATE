"""Summarize failure stages and first compiler messages without changing any scores."""
from collections import Counter, defaultdict
import csv
import json
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parent
run = Path(sys.argv[1]) if len(sys.argv)>1 else ROOT/'runs/bf16_all'
config=json.loads((run/'manifest.json').read_text())
rows=[]
stages=defaultdict(Counter)
errors=Counter()
for suite, tasks in config['prompts'].items():
    for name in tasks:
        for seed in config['seeds']:
            loc=run/suite/name/f'sample_{seed}'
            file=loc/'result.json'
            if not file.is_file():
                stages[suite]['pending']+=1
                continue
            row=json.loads(file.read_text())
            verdict=row['status']
            strict=row.get('strict',verdict)
            detail=row.get('reason','')
            if verdict=='lean_compile_fail':
                log=(loc/'lean.log').read_text(errors='replace')
                m=re.search(r'error(?:\([^)]+\))?: ([^\n]+)',log)
                if m:
                    detail=m[1]
                    errors[detail]+=1
            if verdict=='pass' and strict!='pass':
                detail=json.loads((loc/'chipbench.json').read_text()).get('reason','')
            stages[suite][strict]+=1
            rows.append(dict(suite=suite, task=name, sample=seed, tokens=row['tokens'],
                             emitted_rtl=int(row.get('rtl',False)), functional=verdict,
                             strict=strict, diagnostic=' '.join(detail.splitlines()), folder=str(loc.relative_to(run))))
print(f'{len(rows)} completed samples')
for suite,counts in stages.items():
    print(suite,dict(counts))
print('Frequent initial Lean diagnostics',errors.most_common(5))
if all(not c['pending'] for c in stages.values()) and rows:
    with (run/'samples.csv').open('w',newline='') as f:
        writer=csv.DictWriter(f,fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    result=dict(outcomes=stages, first_lean_diagnostics=errors, completion_tokens=sum(r['tokens'] for r in rows))
    (run/'diagnostics.json').write_text(json.dumps(result,indent=2,ensure_ascii=False)+'\n')
