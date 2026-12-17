"""Derive properties before exposing any V+P candidate to the new verifier."""
import shutil
import arbitration_specs as readings
import arbitration_laws as laws
import arbitration_properties as properties
from arbitration_specs import OUT, pair, base, u, front, equiv, signature, require

ROOT = OUT/'properties'
FILES = readings.FILES + ['arbitration_evidence.py', 'arbitration_laws.py',
                          'arbitration_properties.py','loop_laws.py','loop_tables.py',
                          'loop_transitions.py','examples_proof.py','proof_pilot.py']
PROPERTY_LIMIT = 2048


def settings():
    return dict(readings=pair.sha(readings.ROOT/'sealed.json'), scripts=base.versions(FILES),
                checkpoint=list(u.INK), max_tokens=PROPERTY_LIMIT, property_attempts=2)


def check_binding(item, models, path):
    """Match the exact two typechecked definitions to the agreement theorem."""
    from cegis_loop import definition
    sig = signature(item)
    a, b = models
    require(type(a) is type(b) and (isinstance(a, str) or
            a['reset'] and a['reset']==b['reset']), 'Different observation domains')
    prefix = u.check.lean._PRE + definition(sig, a).replace('def spec ', 'def circuit ', 1)
    require(path.read_text().startswith(prefix + definition(sig,b)), 'Wrong agreement definitions')


def supplement(folder, k, item, original, prior, stage):
    if stage['gate']=='proved':
        shutil.copyfile(readings.ROOT/'items'/k/'Agreement.lean',folder/'Agreement.lean')
        return stage['models']
    derived = laws.derive(item)
    if not derived:
        return []
    # A deterministic equation can provide a missing second interpretation.
    # It may not be duplicated to create an artificial pair.
    kind, law = derived
    models, state = readings.restore(k,item,original,prior)
    if state:
        return []
    for request in stage['calls']:
        if request['status'] == 'typed':
            i = request['direction']*readings.TRIES + request['attempt']
            rec = pair.read(readings.ROOT/'items'/k/f'lean{i}.json')
            model, _ = readings.parse(item,False,rec['content'],rec['finish'])
            require(model, 'Typed reading changed')
            models.append(model)
    for i, model in enumerate(models):
        if model == law:
            continue
        dest = folder/f'supplement_{i}'
        pair_models = [model, law]
        if equiv.check_pair(dest,item,pair_models)['status']=='proved':
            shutil.copyfile(dest/'Agreement.lean',folder/'Agreement.lean')
            return pair_models
    return []


def collect(folder, k, item, original, prior, stage, ask):
    folder.mkdir(mode=0o700,parents=True,exist_ok=True)
    models = supplement(folder,k,item,original,prior,stage)
    row = dict(initial=stage['initial'], gate='proved' if models else stage['gate'],
               models=models, spec_calls=stage['spec_calls'], property_calls=0,
               law='absent', law_kind='none', formal={}, independent={})
    if models:
        check_binding(item, models, folder/'Agreement.lean')
        a = models[0]
        formal = row['formal'] = laws.assess(folder/'extracted',item,a)
        result = formal
        if formal['status'] not in ('proved','conflict'):
            # The property reader receives no equations, examples from other
            # agents, test traces, Python or RTL. Retry malformed responses once.
            question = properties.prompt(item,isinstance(a,dict))
            for n in range(2):
                q = question if not n else question + (
                    '\nUse the simplest explicit necessary law. One output. For an active reset '
                    'keep data inputs symbolic. Use exact widths. Output one JSON object only.')
                answer = ask(folder/f'property{n}.json', q, 2720+n, PROPERTY_LIMIT)
                if answer is None:
                    break
                row['property_calls'] += 1
                text, finish = answer
                res = (properties.assess(folder/'independent',item,a,text) if finish=='stop'
                       else dict(status='unknown',kind='truncated'))
                row['independent'] = res
                if res['status']=='conflict' or formal['status']!='partial':
                    result = res
                if res['status'] in ('partial','conflict','absent'):
                    break
        row.update(law=result['status'],law_kind=result['kind'])
    row['files'] = base.fingerprint(folder)
    return row


def load(data, audit=False):
    readings.load(readings.ROOT,readings.settings(),data,audit)
    records = readings.load(ROOT,settings(),data,audit)
    for k, r in records.items():
        require((r['gate']=='proved')==(len(r['models'])==2), 'Unproven pair')
        if r['gate']=='proved':
            check_binding(data[k],r['models'],ROOT/'items'/k/'Agreement.lean')
        require(sum(f.startswith('property') and f.endswith('.json') for f in r['files'])
                ==r['property_calls'],'Untracked property answer')
    return records


def run(workers, replay):
    with readings.locked(replay):
        data, inventory, prior = readings.inputs()
        stage = readings.load(readings.ROOT,readings.settings(),data)
        cfg = settings()
        def work(folder,k,item,ask):
            return collect(folder,k,item,inventory[k],prior[k],stage[k],ask)
        rows = readings.execute(ROOT,data,cfg,work,workers,replay)
        require(cfg == settings(), 'Source changed')
        from collections import Counter
        print(Counter(r['law'] for r in rows.values()), sum(r['property_calls'] for r in rows.values()))


if __name__ == '__main__':
    readings.cli(run)
