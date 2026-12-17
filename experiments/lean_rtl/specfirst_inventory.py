"""Rebuild the starting specifications without loading RTL, grades or testbenches."""
from hashlib import sha256
import json
import re

import guarded_run
from guarded_specs import base, pair, require, signature, u
from examples_proof import _definition, _valid_reset


# Pinned inputs to the offline experiment. The cache is optional and contains
# only the 85 sets of typed specifications returned by guarded_run.inputs.
PUBLIC = '0340e5aa2b540e9e0036f55dd8f09e84e244c41c525f19b028d73ae3f42e8d90'
PLAN = '8077d1d99ffe7dea84e78a1e7d64a6331c42128f1199afddc038b6f86134ee72'
REPLAY = '7acd54955c3b500a3bebd96db2b14fd063e7920b9a984c349fec4f4b67fa45e3'
SEALS = {
    u.OLD/'A/specs': 'ba9d9b04883ae64435f5877bba71c9540c718c9096edec853b882b5249da0750',
    u.OLD/'B/specs': 'd977be572b4e69593aedfa870985974ee34edb0fc0f1842705438380d730e857',
    u.OLD/'C/specs': 'c21f712df7eb414e7239c0e052c257b328f4d9e8b4df8c091cf003a40ca8dc20',
    u.ROOT/'cap': '25f52737b06ece5d6379677dd10d939a6b9cc15bba6d9a3267030eb4782165bf',
    u.ROOT/'decomp': '762ecd9c6c829987bd23cb9e09b7227232fc3969b1183b2e8688de7eee187407',
}


def _digest(obj):
    return base.digest(json.dumps(obj, sort_keys=True, separators=(',', ':')))


def _guarded(data, plan):
    path = base.ROOT/'runs/specfirst_inputs/guarded.json'
    if path.exists():
        jobs = pair.read(path)
    else:
        jobs, _ = guarded_run.inputs(data, plan)
        require(_digest(jobs) == REPLAY, 'Guarded replay changed')
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        pair.seal(path, jobs)
    require(jobs.keys() == plan.keys() and _digest(jobs) == REPLAY, 'Invalid guarded cache')
    return jobs


def _archives():
    records = {}
    for folder, digest in SEALS.items():
        raw = (folder/'sealed.json').read_bytes()
        require(sha256(raw).hexdigest() == digest, 'Changed specification archive')
        records[folder] = json.loads(raw)['tasks']
    return records


def _read(records, folder, key, name):
    raw = (folder/'all'/key/name).read_bytes()
    require(sha256(raw).hexdigest() == records[folder][key]['files'][name],
            'Changed specification for ' + key)
    return json.loads(raw) if name.endswith('.json') else raw.decode()


def _prior(k, records):
    # A cap extension belongs to the same request slot as the original
    # clipped response. Never count a retry or a copied reading twice.
    cap, split = u.ROOT/'cap', u.ROOT/'decomp'
    visible, state = [], []
    for channel, models in [('B', visible), ('C', state)]:
        folder = u.OLD/channel/'specs'
        for i, letter in enumerate('AB'):
            slot = f'{channel}/{k}/{i}'
            label = letter if channel == 'B' else i
            if records[cap].get(slot, {}).get('status') == 'typed':
                value = _read(records, cap, slot, 'typed.json')['spec']
            elif label in records[folder][k].get('readings', []):
                name = f'{letter}.lean' if channel == 'B' else f'state{i}.json'
                value = _read(records, folder, k, name)
            elif channel == 'C' and i in records[split][k]['readings']:
                value = _read(records, split, k, f'state{i}.json')
            else:
                continue
            if channel == 'B' or value['reset']:
                models.append(value)
    # Prefer a complete explicit-state pair, then a visible pair. Keep the
    # earlier no-example prompt arm separate. No agreement or RTL filter.
    if len(state) == 2:
        return state
    if len(visible) == 2:
        return visible
    earlier = u.OLD/'A/specs'
    if len(records[earlier][k]['readings']) == 2:
        return [_read(records, earlier, k, f'{label}.lean') for label in 'AB']
    return state or visible


def _validate(item, models):
    sig = signature(item)
    require(len(models) <= 2 and len({type(m) for m in models}) <= 1, 'Mixed reading types')
    for m in models:
        if isinstance(m, dict):
            require(sig.clock and _valid_reset(sig.inputs[:-1], m['reset']), 'No valid reset')
            _definition('spec', sig.inputs[:-1], sum(w for _, w in sig.outputs), m)
        else:
            body = re.sub(r'\blocal_([a-zA-Z_]\w*)', r'\1', m.split(':=', 1)[1])
            require(u.check.lean._definition('spec', sig.inputs, sig.outputs, body) == m,
                    'Invalid visible specification')


def inventory(data, plan):
    """Use the unchanged 85 guarded inputs plus pre-RTL readings for the other 212."""
    require(base.digest(json.dumps(data, sort_keys=True)) == PUBLIC and _digest(plan) == PLAN,
            'Changed public inputs or plan')
    jobs = _guarded(data, plan)
    records = _archives()
    for k, item in data.items():
        if k not in jobs:
            jobs[k] = _prior(k, records)
        _validate(item, jobs[k])
    require(jobs.keys() == data.keys(), 'Incomplete inventory')
    return dict(sorted(jobs.items()))
