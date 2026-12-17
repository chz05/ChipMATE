"""Export categorical post-freeze CEGIS evidence. No calls to scorers or generators."""
import csv
from io import StringIO
import json
from pathlib import Path
import re

from results.cegis import scores
from results.cegis.scores import check, digest

ROOT = Path(__file__).resolve().parent
OUT = ROOT/'results/cegis'


def partner(issue):
    value = issue['paired_python']
    if value is None:
        return 'unavailable'
    if value == issue['expected']:
        return 'spec'
    return 'rtl' if value == issue['actual'] else 'other'


def diagnostic(row, task, folder):
    history = task['history']
    check(len(history)==task['attempts']+1 and history[0]['rtl']==task['original'])
    chosen = history[-1]['rtl'] if task['reason']=='accepted' else task['original']
    check(chosen==task['selected'])
    row.update(reason=task['reason'],attempts=task['attempts'],specs=len(task['specs']),
               agreement_first=history[0]['agreement'],agreement_last=history[-1]['agreement'],
               statuses=';'.join('|'.join(turn['statuses']) for turn in history))
    seen_rtl, seen_inputs = set(), set()
    for i, t in enumerate(history):
        check(t['turn']==i)
        if t['rtl']:
            row['repeats'] += int(t['rtl'] in seen_rtl)
            seen_rtl.add(t['rtl'])
        if i:
            name = f'rtl_{i-1}/response.json'
            raw = (folder/name).read_bytes()
            check(digest(raw)==task['files'][name])
            answer = json.loads(raw)
            check(answer['finish'] in ('length','stop') and type(answer['tokens']) is int)
            check(answer['payload']['max_tokens']==row['max_tokens'])
            row['tokens'] += answer['tokens']
            row['longest_output'] = max(row['longest_output'],answer['tokens'])
            row['length_stops'] += int(answer['finish']=='length')
        if 'prior_replays' in t:
            prior = t['prior_replays']
            check(len(prior)==row['counterexamples'] and all(type(v) is bool for v in prior))
            if prior:
                row['all_prior_pass_cex'] = int(all(prior) and bool(t['issues']))
        current = set()
        for issue in t['issues']:
            check(issue['revision']==i and issue['actual']!=issue['expected'])
            field = 'rows' if 'rows' in issue else 'inputs'
            tag = json.dumps([field,issue[field],issue['expected']],sort_keys=True)
            check(tag not in current)
            current.add(tag)
            if row['first_partner']=='none':
                row['first_partner'] = partner(issue)
            second = issue['other_reading']
            row['counterexamples'] += 1
            row['missing_other'] += int(second is None)
            row['missing_python'] += int(issue['paired_python'] is None)
            row['conflicts'] += int(second is not None and second!=issue['expected'])
        repeats, novel = len(current & seen_inputs), len(current - seen_inputs)
        if i:
            row['recurring'] += repeats
            row['novel'] += novel
        row['last_witness'] = ('none' if not current else 'initial' if not i else
                               'mixed' if repeats and novel else 'recurring' if repeats else 'novel')
        seen_inputs.update(current)


def extract(root):
    raw = (root/'frozen.json').read_bytes()
    data = json.loads(raw)
    graded = (root/'evaluation/scores.json').read_bytes()
    report = json.loads(graded)
    check(report['frozen_sha256']==digest(raw))
    check(data['tasks'].keys() <= data['selected'].keys()==report['tasks'].keys())
    check(len(data['selected'])==297)
    stream = StringIO(newline='')
    writer = csv.DictWriter(stream,fieldnames=scores.FIELDS,lineterminator='\n')
    writer.writeheader()
    for k, pair in sorted(report['tasks'].items()):
        check(re.fullmatch(r'\w+/[\w-]+',k))
        row = dict.fromkeys(scores.COUNTS,0)
        row.update(task=k,baseline=pair['baseline'],final=pair['final'],reason='inactive',
                   specs=0,agreement_first='',agreement_last='',statuses='',first_partner='none',
                   last_witness='none',all_prior_pass_cex='',longest_output=0,
                   max_tokens=data['manifest']['request']['max_tokens'])
        if k in data['tasks']:
            task = data['tasks'][k]
            check(task['selected']==data['selected'][k])
            diagnostic(row,task,root/'repairs'/k)
        writer.writerow(row)
    config = data['manifest']
    meta = dict(frozen_sha256=digest(raw),scores_sha256=digest(graded),
                scoring_sha256=report['scoring_sha256'],max_edits=config['max_edits'],
                max_tokens=config['request']['max_tokens'])
    return stream.getvalue().encode(),meta,report['summary']


def generate(roots):
    files, expected, inputs = {}, {}, {}
    for arm in scores.ARMS:
        files[arm+'.csv'], inputs[arm], expected[arm] = extract(roots[arm])
    info = dict(inputs=inputs,sha256={k:digest(v) for k,v in files.items()},
                export=digest(Path(__file__).read_bytes()),report=digest(Path(scores.__file__).read_bytes()))
    summary = scores.report(info,files)
    for arm, groups in expected.items():
        for key, metrics in groups.items():
            check(all(summary[arm][key][name]==n for name,n in metrics.items()))
    files['manifest.json'] = scores.encoded(info)
    files['summary.json'] = scores.encoded(summary)
    return files


if __name__ == '__main__':
    contents = generate(dict(pilot=ROOT/'runs/cegis',full=ROOT/'runs/cegis_all'))
    for name, raw in contents.items():
        check(not (OUT/name).exists() or (OUT/name).read_bytes()==raw)
    for name, raw in contents.items():
        (OUT/name).write_bytes(raw)
    print('Verified both freezes and exported 297 paired decisions per arm')
