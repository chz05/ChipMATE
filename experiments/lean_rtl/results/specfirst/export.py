"""Audit the private decisions and receipts, then export only sanitized fields."""
import csv
from io import StringIO
import json
import os
from pathlib import Path
import sys


sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from results.specfirst import scores as public
from specfirst_score import OUT, base, frozen, pair, primary, require, score


def export():
    digest, _, _, native, selected, changes = frozen()
    dest = OUT/'evaluation'
    settings, audit = pair.sha(OUT/'manifest.json'), pair.sha(OUT/'audited.json')
    protocol = pair.read(dest/'scoring.json')
    grades = pair.read(dest/'scores.json')
    require(grades['frozen'] == digest == protocol['frozen'] and protocol['settings'] == settings
            and protocol['audit'] == audit and protocol['control'] == primary.archive.OLD_CSV
            and protocol['scripts'] == base.versions(['specfirst_score.py','cegis_score.py','examples_export.py'])
            and grades['protocol'] == pair.sha(dest/'scoring.json')
            and grades['simulations'] == len(changes) and grades['tasks'].keys() == native.keys()
            and grades['summary'] == primary.summarize(grades['tasks']), 'Invalid scoring record')
    previous = public.previous()
    record = pair.read(OUT/'frozen.json')
    output = StringIO()
    writer = csv.DictWriter(output, public.HEAD, lineterminator='\n')
    writer.writeheader()
    for k in sorted(native):
        row = record['tasks'][k]
        last = (row['history'] or [{}])[-1]
        proof = ''
        if last.get('statuses') == ['proved']:
            proof, = last['methods']
        decision = grades['tasks'][k]
        changed = k in changes
        if changed:
            receipt = pair.read(dest/k/(selected[k]+'.json'))
            require(receipt['design_sha256'] == selected[k] and receipt['task'] == k and
                    receipt['scoring_sha256'] == grades['protocol'] and
                    receipt['outcome'] == decision['final'], 'Incorrect verdict')
        writer.writerow(dict(task=k, baseline=decision['baseline'], previous=previous[k]['witness'],
                             final=decision['final'], initial=row['initial'], gate=row['gate'],
                             spec_calls=row['spec_calls'], attempts=row['attempts'],
                             replaced=int(changed), proofs=proof, reason=row['reason']))
    raw = output.getvalue().encode()
    stats = public.analyze(list(csv.DictReader(StringIO(output.getvalue()))))
    for suite, r in grades['summary'].items():
        s = stats[suite]['final']
        require((s['passed'], s['rate'], len(s['gained']), len(s['lost'])) ==
                (r['final'], r['final_rate'], r['gained'], r['lost']), 'Mismatched aggregates')
    scripts = sorted(p.name for p in base.ROOT.glob('specfirst_*.py'))
    manifest = dict(previous=public.PREVIOUS_SHA, csv=score.ve.digest(raw), frozen=digest,
                    audit=audit, settings=settings, scores=pair.sha(dest/'scores.json'),
                    protocol=grades['protocol'], sources=base.versions(scripts+[
                        'results/specfirst/export.py', 'results/specfirst/scores.py']))
    files = {'tasks.csv':raw, 'summary.json':(json.dumps(stats, indent=2)+'\n').encode(),
             'manifest.json':(json.dumps(manifest, indent=2, sort_keys=True)+'\n').encode()}
    require(pair.sha(OUT/'frozen.json') == digest and pair.sha(OUT/'audited.json') == audit,
            'Frozen data changed')
    for name, content in files.items():
        path = public.ROOT/name
        require(not path.is_symlink() and (not path.exists() or path.read_bytes() == content),
                'Archive differs: '+name)
    for name, content in files.items():
        path = public.ROOT/name
        if not path.exists():
            with path.open('xb') as f:
                f.write(content)
    print(public.table(stats))


if __name__ == '__main__':
    os.umask(0o077)
    export()
