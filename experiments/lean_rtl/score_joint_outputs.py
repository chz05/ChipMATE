"""Post-hoc diagnostic on locked answers, with no new model requests."""
import argparse
import csv
from io import StringIO
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import patch
import os

import chipmate_v_compat as compat
import paired_agreement as agreement
from paired_agents import read, seal, sha
from paired_audit import digest, require


def freeze():
    candidates = {}
    with compat.adapter(), patch.object(compat.run,'OUT',compat.OUT):
        summary = agreement.run(compat.OUT,candidates)
    require(set(summary['changed'])==set(candidates),'Wrong alternate submissions')
    dest = compat.OUT/'joint_diagnostic'
    dest.mkdir(exist_ok=True)
    seal(dest/'selected.json',dict(sha256=sha(compat.OUT/'lean/frozen.json'),
        designs={k:digest(v) if v else None for k,v in candidates.items()},**summary))
    return dest,candidates


def evaluate():
    dest,alternatives = freeze()
    import study_score as score
    ids = read(compat.OUT/'lean/frozen.json')['tasks'].keys()
    tasks,_ = score.inputs(True,ids,None)
    cfg = score.protocol(sha(dest/'selected.json'),single=True,dataset=None)
    seal(dest/'scoring.json',cfg)
    scoring = sha(dest/'scoring.json')
    def grade(k):
        if not alternatives[k]:
            return 'no_submission'
        return score.legacy.evaluate(dest/'evaluation'/k,*tasks[k],alternatives[k],scoring)
    keys = sorted(alternatives)
    with ThreadPoolExecutor(10) as pool:
        outcomes = dict(zip(keys,pool.map(grade,keys),strict=True))
    seal(dest/'joint.json',outcomes)
    print(outcomes)


def export(write):
    import study_score as score
    from chipmate_v_report import STATUSES
    dest = compat.OUT/'joint_diagnostic'
    chosen = read(dest/'selected.json')
    result = read(dest/'joint.json')
    main = read(compat.OUT/'lean/scores.json')
    cfg = score.protocol(sha(dest/'selected.json'),single=True,dataset=None)
    require(cfg==read(dest/'scoring.json') and main['frozen_sha256']==chosen['sha256']
            and chosen['sha256']==sha(compat.OUT/'lean/frozen.json')
            and set(chosen['changed'])==result.keys()==chosen['designs'].keys(),
            'Changed diagnostic inputs')
    buf = StringIO()
    writer = csv.writer(buf,lineterminator='\n')
    writer.writerow(('task','per_output','joint'))
    for k in sorted(result):
        design = chosen['designs'][k]
        initial = main['tasks'][k]['chipmate']
        require(initial in STATUSES and result[k] in STATUSES,'Unknown outcome')
        if design:
            v = read(dest/'evaluation'/k/'verdict.json')
            require(v['outcome']==result[k] and v['design_sha256']==design
                    and v['task_id']==k.split('/')[1] and v['scoring_sha256']==sha(dest/'scoring.json'),
                    'Unverified diagnostic verdict')
        else:
            require(result[k]=='no_submission','Invalid missing submission')
        writer.writerow((k,initial,result[k]))
    output = compat.pair.ROOT/'results/chipmate_v_compat/joint_outputs.csv'
    if write:
        output.write_text(buf.getvalue())
    require(output.read_text()==buf.getvalue(),'Published diagnostic changed')


if __name__=='__main__':
    os.umask(0o077)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase',choices=['evaluate','export','check'],nargs='?',default='evaluate')
    args=parser.parse_args()
    if args.phase=='evaluate':
        evaluate()
    else:
        export(args.phase=='export')
