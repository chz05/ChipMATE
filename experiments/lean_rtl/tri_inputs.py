"""Blind, independently reproducible first responses for three-agent VerilogEval."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from contextlib import ExitStack
import fcntl
from hashlib import sha256
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.error import HTTPError

import chipmate_v_compat as compat
import dual_agent as dual
from dual_agent import check, pair, question
from paired_audit import require
from proof_pilot import lean_prompt

ROOT = pair.ROOT
OUT = ROOT / 'runs/tri_ve'
V_SHA = '20e0a7dc6dfd7802372b7daed8512bd35cea26dd8be705bf168192fae5f6a97e'
INK = ('Inkling-2-Mini', '5703cc202c340ac1bfcaa761345d5fd4cfc1d21c')
ROLES = {'V': pair.MODELS['V'], 'P': pair.MODELS['P'], 'G': pair.MODELS['L'], 'I': INK}
ATTEMPTS = 3


def fingerprint(path):
    return {str(p.relative_to(path)): pair.sha(p) for p in sorted(path.rglob('*')) if p.is_file()}


def payload(role, prompt, seed, limit=None):
    body = dict(model=ROLES[role][0], seed=seed, messages=[dict(role='user', content=prompt)],
                **pair.PARAMS)
    if role == 'G':
        body['chat_template_kwargs'] = dict(enable_thinking=False)
    if role == 'I':
        body['reasoning_effort'] = 'none'
    body['max_tokens'] = limit or (8192 if role in ('I', 'G') else 4096)
    return body


def validate(row, request):
    require(set(row) == {'payload', 'finish', 'content', 'tokens'} and row['payload'] == request
            and row['finish'] in ('stop', 'length') and isinstance(row['content'], str)
            and type(row['tokens']) is int and 0 <= row['tokens'] <= request['max_tokens'],
            'Invalid model response or changed request')
    return row['content']


class Endpoint:
    """Send a single public prompt without tools, history or benchmark data."""
    def __init__(self, role, stack):
        self.role = role
        if role == 'I':
            pair.MODELS['I'] = INK
        self.api = pair.Inference('L' if role == 'G' else role, stack)
        require(len(self.api.ports) == 1, 'Use one server per model')

    def ask(self, path, prompt, seed, limit=None):
        request = payload(self.role, prompt, seed, limit)
        if not path.exists():
            for attempt in range(4):
                try:
                    reply = self.api.request(self.api.ports[0], request)
                    break
                except OSError as exc:
                    if attempt == 3 or isinstance(exc, HTTPError) and exc.code < 500:
                        raise
                    time.sleep(2**attempt)
            require(reply['model'] == self.api.name and len(reply['choices']) == 1, 'Wrong server')
            choice = reply['choices'][0]
            rec = dict(payload=request, finish=choice['finish_reason'],
                       content=choice['message']['content'] or '', tokens=reply['usage']['completion_tokens'])
            validate(rec, request)
            path.parent.mkdir(parents=True, exist_ok=True)
            pair.seal(path, rec)
        return validate(pair.read(path), request)


def initial_v(key, item):
    prompt = pair.prompts.build_v_prompt(question(item), 0, [], '')
    paths = [compat.OUT/'first'/'vev2'/key/f'v{j}.json' for j in range(3)]
    require(all(p.resolve() == p for p in paths), 'Indirect initial response')
    return [validate(pair.read(p), payload('V', prompt, 42+j)) for j, p in enumerate(paths)]


def check_v(data):
    digest = sha256()
    for key, item in sorted(data.items()):
        initial_v(key, item)
        for j in range(3):
            tag = f'{key}/v{j}.json'
            digest.update(tag.encode()+b'\0'+bytes.fromhex(pair.sha(compat.OUT/'first'/'vev2'/tag)))
    require(digest.hexdigest() == V_SHA, 'Verilog pool changed')


def open_run(out):
    require(not any((out / p).exists() for p in ('frozen.json', 'evaluation')),
            'Generation is closed')
    pair.space(out)


def spec_prompt(item, sig, previous='', error=''):
    return (lean_prompt(item, sig, spec=True, previous=previous, diagnostic=error)
            + dual.step_hint(sig)
            + '\nReturn the shortest exact BitVec expression. Account for every output bit. '
              'Do not pick a particular implementation, assume specific test inputs or introduce '
              'extra preconditions. If this interface cannot express the required behavior, '
              'return UNSUPPORTED.')


def parse_spec(sig, answer):
    if not answer.strip():
        raise check.Invalid('No expression returned. Use a concise direct equation.')
    expr = check.expression(sig, answer)
    definition = check.lean._definition('spec', sig.inputs, sig.outputs, expr)
    # Elaborate the typed function in isolation. These rows are for import and witness
    # validation only. No Lean sample output contributes to the Python ranking.
    check.values(sig, expr, check.domain(sig))
    return definition


def generate_spec(folder, item, ask):
    sig = check.interface(item)
    last = error = ''
    for i in range(ATTEMPTS):
        answer = ask(folder / f'spec{i}.json', spec_prompt(item, sig, last, error), 101+i)
        if 'UNSUPPORTED' in answer:
            return dict(status='unsupported', attempts=i+1)
        try:
            definition = parse_spec(sig, answer)
        except check.Invalid as exc:
            last, error = answer[:3500], str(exc)[:650]
            continue
        check.put(folder / 'Spec.lean', definition)
        return dict(status='typed', attempts=i+1, spec=pair.sha(folder / 'Spec.lean'))
    return dict(status='untyped', attempts=ATTEMPTS)


def evidence(folder, role, item, ask):
    folder.mkdir(parents=True, exist_ok=True)
    if role == 'P':
        prompt = pair.prompts.build_p_prompt(question(item), 0, [], '')
        for j in range(3):
            ask(folder/f'p{j}.json', prompt, 51+j)
        row = dict(status='generated', attempts=3)
    else:
        row = generate_spec(folder, item, ask)
    return dict(row, files=fingerprint(folder))


def stage_config(role):
    names = ['tri_inputs.py', 'paired_agents.py', 'proof_pilot.py', 'proof_kernel.py',
             'dual_agent.py', 'dual_checks.py', 'isolated.py', 'isolated_exec.c',
             'rtlflow.py', 'mate_sim.py', '../../chipmate/prompts.py']
    return dict(role=role, checkpoint=list(ROLES[role]), scripts={p:pair.sha(ROOT/p) for p in names},
                lean=pair.sha(Path(os.environ['LEAN_BIN'])), public=pair.sha(pair.pr.OUT/'inputs.json'),
                request=payload(role, '', 0), tasks=156)


def run(out, role, workers):
    data = dual.inputs()
    require(len(data) == 156, 'Expected VerilogEval V2')
    dest = out / 'initial' / role
    dest.mkdir(parents=True, exist_ok=True)
    config = stage_config(role)
    with ExitStack() as stack:
        lock = stack.enter_context((dest/'lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        open_run(out)
        pair.seal(dest/'manifest.json', config)
        api = Endpoint(role, stack)
        pool = stack.enter_context(ThreadPoolExecutor(workers))
        jobs = {pool.submit(evidence, dest/key, role, data[key], api.ask):key
                for key in sorted(data, key=lambda x: -len(data[x]['question']))}
        results = {}
        for n, f in enumerate(as_completed(jobs), 1):
            results[jobs[f]] = f.result()
            print(role, n, 'of', len(data), jobs[f], results[jobs[f]]['status'], flush=True)
        require(config == stage_config(role), 'Changed inputs')
        open_run(out)
        pair.seal(dest/'sealed.json', dict(manifest=pair.sha(dest/'manifest.json'),
                                         tasks={k:results[k] for k in sorted(results)}))


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role', choices=['P','G','I','check'])
    parser.add_argument('--workers', type=int, default=36, choices=range(1, 97), metavar='N')
    args = parser.parse_args()
    os.umask(0o077)
    if args.role == 'check':
        check_v(dual.inputs())
        print('Verified 468 initial V requests and responses')
    else:
        run(OUT, args.role, args.workers)
