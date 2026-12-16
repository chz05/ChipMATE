"""Reconstruct the original Nat/List arm using generation records alone.

Only the shared initial responses and the Lean arm are inputs. Cached internal
simulation records are checked for consistency, not re-executed here. No
benchmark grades, benchmark testbenches or Python-arm responses are loaded.
"""
from collections import Counter
import json
from pathlib import Path

import paired_agents as pair
import paired_audit as audit
from paired_audit import canonical, digest, require

ARMS = ('first', 'lean')
SIZES = {'vev2': 156, 'rtllm': 33, 'chipbench': 30, 'cvdp': 78}


def _unique(entries):
    result = {}
    for name,value in entries:
        require(name not in result, 'Duplicate field in generation record')
        result[name] = value
    return result


class _Archive(audit.Archive):
    def read(self, path, raw=False):
        require(path.relative_to(self.out).parts[0] in ARMS and path.resolve() == path,
                'Unexpected generation path')
        data = super().read(path, raw=True)
        return data if raw else json.loads(data, object_pairs_hook=_unique)

    def verify_files(self, data):
        # Limit the walk to generation task directories. Evaluation metadata and
        # other runs may live next to these directories.
        suites = {key.split('/')[0] for key in data}
        for arm in ARMS:
            root = self.out/arm
            for suite in suites:
                require((root/suite).resolve() == root/suite, 'Redirected suite folder')
                expected = {root/k for k in data if k.startswith(suite+'/')}
                require(set((root/suite).iterdir()) == expected,
                        f'Unexpected generation task inventory for {arm}/{suite}')
                for folder in expected:
                    for p in folder.rglob('*'):
                        require(not p.is_symlink() and (p.is_dir() or
                                p.relative_to(self.out).as_posix() in self.files),
                                f'Unaccounted generation artifact in {folder.name}')


def _recover(archive, key, item, frozen):
    question = item['question'].strip()+'\n\nRequired module interface:\n'+item['header'].strip()
    stats = Counter()
    first = archive.out/'first'/key
    base = archive.out/'lean'/key
    best, selected, fallback = -1., None, None
    candidates, history = [], []
    old_v = old_r = vm = rm = ''
    for t in range(pair.TURNS):
        sig = pair.sim.stimuli(item['header'], pair.SEED+t)
        folder = base/f'turn_{t}'
        vprompt = pair.prompts.build_v_prompt(question, t, [old_v] if t else [], vm)
        raw_v = audit.responses(archive, folder if t else first, 'v', 'Q', vprompt,
                                pair.SEED+t*pair.PAIRS, stats)
        codes = [pair.sim.prepare_dut(pair.prompts.extract_verilog(s), sig.top) for s in raw_v]
        if not t:
            audit.submission(archive, first, frozen['first'][key], codes[0])
        rprompt = pair.lean_reference.build_prompt(question, sig.inputs, sig.outputs, t, old_r, rm)
        raw_r = audit.responses(archive, folder, 'r', 'L', rprompt,
                                pair.SEED+(pair.TURNS+t)*pair.PAIRS, stats)
        refs = [pair.lean_reference.extract(s) for s in raw_r]
        checks, errors = [], []
        for i,(code,ref) in enumerate(zip(codes, refs, strict=True)):
            check, err = audit.check_pair(archive, folder/str(i)/'check.json', sig,
                                          code, ref, stats)
            require(type(check['match_rate']) in (int, float) and 0<=check['match_rate']<=1,
                    f'Invalid match rate at {key}')
            checks.append(check)
            errors.append(err)
            candidates.append(dict(turn=t, index=i, code=code, ref=ref,
                                   rate=float(check['match_rate'])))
        i, score = pair.rank(checks)
        history.append(dict(picked=i, rates=[c['match_rate'] for c in checks], errors=errors))
        # Upstream treats zero as -1. In an all-zero run the last nonempty
        # turn winner is retained. On positive ties the earliest pair wins.
        if score > best:
            best, selected = score, [t,i]
        if codes[i]:
            old_v, fallback = codes[i], [t,i]
        if best == 1.:
            break
        old_r = refs[i] or old_r
        vm = pair.feedback.format_v_feedback(checks[i]).replace('Python','Lean')
        rm = pair.feedback.format_p_feedback(checks[i]).replace('Python','Lean')

    selected = selected or fallback
    chosen = (candidates[selected[0]*pair.PAIRS+selected[1]] if selected is not None
              else dict(code='', ref='', rate=0.))
    audit.submission(archive, base, frozen['lean'][key], chosen['code'],
                     selected=selected, history=history, best=best)
    return dict(header=item['header'], question=item['question'], selected=selected,
                code=chosen['code'], ref=chosen['ref'], rate=chosen['rate'], candidates=candidates)


def load(base=pair.BASE):
    """Return task-keyed legacy pairs and a path-free, text-free integrity stamp."""
    data = pair.public()
    require(Counter(k.split('/')[0] for k in data)==SIZES, 'Unexpected public task set')
    config = pair.config(data, True)
    require((config['seed'],config['pairs'],config['turns'],config['stimuli'])==(42,3,3,1000),
            'Different baseline protocol')
    archive = _Archive(Path(base).resolve())
    frozen, snapshots = {}, {}
    for arm in ARMS:
        root = archive.out/arm
        cfg = archive.read(root/'manifest.json')
        record = archive.read(root/'frozen.json')
        require(canonical(cfg)==canonical(dict(config,arm=arm)) and
                set(record)=={'manifest_sha256','tasks'} and
                record['manifest_sha256']==archive.files[arm+'/manifest.json'] and
                record['tasks'].keys()==data.keys(), f'Different {arm} baseline')
        frozen[arm] = record['tasks']
        snapshots[arm] = archive.files[arm+'/frozen.json']
    rows = {key:_recover(archive,key,item,frozen) for key,item in sorted(data.items())}
    archive.verify_files(data)
    stamp = dict(tasks=len(rows), pairs=sum(len(r['candidates']) for r in rows.values()),
                 files=len(archive.files), public_sha256=config['public_sha256'],
                 frozen_sha256=snapshots, trace_sha256=digest(canonical(archive.files)),
                 pairs_sha256=digest(canonical(rows)))
    return rows,stamp
