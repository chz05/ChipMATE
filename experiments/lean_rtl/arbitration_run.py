"""Prove and rank frozen V+P candidates. Scores are inaccessible through this API."""
from pathlib import Path

import arbitration_evidence as evidence
import arbitration_select as select
import arbitration_specs as readings
import specfirst_run as previous
from arbitration_specs import OUT, require, pair, base, u

ROOT = OUT/'verification'
PRIOR = 'b0253651998f4b6e971b0039dadd08e791af9dcc604acf8b7b2752280b8d0872'
FILES = previous.FILES + evidence.FILES + [
    'arbitration_run.py','arbitration_select.py','cegis_partner.py',
    'guarded_loop.py','cegis_state.py','cegis_relation.py','mate_sim.py']


def settings():
    return dict(scripts=base.versions(FILES), prior=PRIOR, control=pair.sha(base.CONTROL/'sealed.json'),
                properties=pair.sha(evidence.ROOT/'sealed.json'),
                source_audit=pair.sha(evidence.ROOT/'audited.json'),
                specs_audit=pair.sha(readings.ROOT/'audited.json'), lean=list(u.INK),
                v=list(pair.MODELS['V']), p=list(pair.MODELS['P']), fresh_v=0, fresh_p=0)


def inputs():
    data, _, _ = readings.inputs()
    records = evidence.load(data, audit=True)
    ctrl = base.verify(data)
    require(pair.sha(previous.OUT/'frozen.json') == PRIOR and
            pair.read(previous.OUT/'audited.json')['frozen']==PRIOR, 'Wrong prior choices')
    prior = pair.read(previous.OUT/'frozen.json')['tasks']
    require(prior.keys()==ctrl.keys()==data.keys(), 'Different task set')
    for k, old in prior.items():
        require(old['original']==ctrl[k]['pool'][ctrl[k]['native']], 'Wrong previous control')
        if old['selected']!=old['original']:
            path = previous.OUT/'repairs'/k/'Selected.sv'
            require(old['reason']=='accepted' and pair.sha(path)==old['selected'],
                    'Wrong previously accepted program')
    return data, ctrl, records, prior


def audit():
    return dict(frozen=pair.sha(OUT/'frozen.json'), decisions=pair.sha(ROOT/'audited.json'),
                readings=pair.sha(readings.ROOT/'audited.json'),
                properties=pair.sha(evidence.ROOT/'audited.json'), replayed=297)


def run(workers, replay):
    with readings.locked(replay):
        data, ctrl, records, prior = inputs()
        cfg = settings()
        def one(folder, k, item, ask):
            return select.work(folder,k,item,ctrl[k],records[k],prior[k])
        # Larger pools first. Execute every distinct candidate, even after success.
        jobs = {k:data[k] for k in sorted(data, key=lambda k: (-len(set(ctrl[k]['pool'])),k))}
        rows = readings.execute(ROOT,jobs,cfg,one,workers,replay,use_model=False)
        require(settings()==cfg and ctrl==base.verify(data),'Changed pool protocol')
        frozen = dict(manifest=cfg, tasks=rows)
        if replay:
            require(pair.read(OUT/'frozen.json') == frozen, 'Choices changed')
            pair.seal(OUT/'audited.json',audit())
        else:
            u.open_run(OUT)
            pair.seal(OUT/'frozen.json',frozen)
        print('Replayed' if replay else 'Frozen', len(rows), 'decisions')


def validate_task(k, row, ctrl, ev, prior):
    pool = ctrl['pool']
    original = pool[ctrl['native']]
    expected = {d:pool.index(d) for d in pool if d} if ev['gate']=='proved' else {}
    history = row['history']
    require(row['slots']==len(pool) and row['unique']==len(set(pool)-{None})
            and len(history)==row['checked']==len(expected)
            and {h['digest']:h['index'] for h in history}==expected
            and sum(h['status']=='proved' for h in history)==row['proved'], 'Incomplete pool')
    require(all(row[x]==ev[x] for x in
                ('gate','initial','law','law_kind','property_calls','spec_calls')), 'Different evidence')
    if ev['gate']=='proved':
        strict, chosen, reason = select.decide(history,original,ev['law'])
    else:
        strict, chosen, reason = original, original, 'no_agreement'
    inherited = prior['selected']
    require(row['baseline']==original and row['previous']==inherited and row['reason']==reason
            and row['pool']==chosen and row['strict']==strict and row['override']==(strict!=chosen)
            and row['combined']==(inherited if inherited!=original else chosen), 'Changed selection')
    if chosen==original:
        return
    accepted, = (h for h in history if h['digest']==chosen)
    require(ev['gate']=='proved' and ev['law']!='conflict' and accepted['status']=='proved'
            and accepted['replayed'] and chosen in pool and chosen, 'Invalid replacement')
    source = evidence.ROOT/'items'/k
    folder = ROOT/'items'/k/f"v{accepted['index']}"
    proof = 'Relation.lean' if accepted['method']=='induction' else 'Proof.lean'
    theorem = folder/'A'/proof
    require(pair.sha(folder/'Native.sv')==chosen and pair.sha(theorem)==accepted['certificate'],
            'Changed program or certificate')
    certificates = [source/'Agreement.lean', theorem]
    if reason=='complete_law':
        require(ev['formal']['status']=='proved', 'Incomplete law')
        certificates.append(source/'extracted'/'Properties.lean')
    if reason=='dispute':
        require(accepted['property_covers_issue'] and accepted['property_covers_losses'],
                'Partial disagreement evidence')
        certificates.append(source/'independent'/'Properties.lean')
    for path in certificates:
        require(u.check.check_lean(path.read_text())[0], 'Replacement proof failed recheck')


def validated():
    """Only the offline evaluator calls this, before it opens previous verdicts."""
    data, ctrl, records, prior = inputs()
    cfg = settings()
    rows = readings.load(ROOT,cfg,data,audit=True)
    require(pair.read(OUT/'frozen.json')==dict(manifest=cfg,tasks=rows) and
            pair.read(OUT/'audited.json')==audit(), 'Missing or stale replay')
    for k,row in rows.items():
        validate_task(k,row,ctrl[k],records[k],prior[k])
    return pair.sha(OUT/'frozen.json'),data,ctrl,rows


if __name__=='__main__':
    readings.cli(run)
