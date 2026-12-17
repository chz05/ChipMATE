"""ChipMATE-V-9B and Inkling-2-Mini, matched to the Goedel compatibility run."""
import argparse
from contextlib import ExitStack, contextmanager
import fcntl
import hashlib
import os
from pathlib import Path
import time
from unittest.mock import patch
from urllib.error import HTTPError

import chipmate_v_compat as compat
import chipmate_v_lean as run
from chipmate_v_lean import pair, audit, require

MODEL = ('Inkling-2-Mini', '5703cc202c340ac1bfcaa761345d5fd4cfc1d21c')
INITIAL_SHA = 'c0eb5134c6a5911337ebef26f1d1896d1c80bee8189c7eb1bb1e5feda5efa1eb'
OUT = pair.ROOT / 'runs/inkling_pair'
BASE_RESPONSES = audit.responses


def verify_pool(base, data):
    """Hash only public-prompt Verilog requests and responses. Never copy feedback or scores."""
    digest = hashlib.sha256()
    for key, row in sorted(data.items()):
        q = row['question'].strip() + '\n\nRequired module interface:\n' + row['header'].strip()
        prompt = pair.prompts.build_v_prompt(q, 0, [], '')
        for j in range(pair.PAIRS):
            path = base / key / f'v{j}.json'
            require(path.resolve() == path, 'Indirect first-round record')
            raw = path.read_bytes()
            digest.update(path.relative_to(base).as_posix().encode() + b'\0' + hashlib.sha256(raw).digest())
            expected = dict(model=pair.MODELS['V'][0], seed=pair.SEED+j,
                            messages=[dict(role='user', content=prompt)], **pair.PARAMS)
            require(pair.read(path)['payload'] == expected, f'Changed starting prompt at {key}/{j}')
    require(digest.hexdigest() == INITIAL_SHA, 'First-round responses changed')


def seed_pool(out, data):
    source = compat.OUT / 'first'
    verify_pool(source, data)
    for key in sorted(data):
        dest = out / 'first' / key
        dest.mkdir(exist_ok=True, parents=True)
        for j in range(pair.PAIRS):
            p = dest / f'v{j}.json'
            if not p.exists():
                raw = (source / key / p.name).read_bytes()
                tmp = p.with_suffix('.tmp')
                tmp.write_bytes(raw)
                tmp.replace(p)
    verify_pool(out / 'first', data)


def config(data):
    cfg = compat.config(data)
    cfg['scripts']['inkling_pair.py'] = pair.sha(Path(__file__).resolve())
    cfg.update(precision={'V': 'bf16', 'L': 'NVFP4/MXFP8 checkpoint'},
               thinking_disabled=[], reasoning_effort={'L': 'none'},
               inkling_flashinfer_sampler=False, inkling_generation_config='vllm',
               first_pool_sha256=INITIAL_SHA, vllm={'V': '0.19.0', 'L': '0.35.0'})
    return cfg


def request_body(prompt, seed):
    return dict(model=MODEL[0], messages=[dict(role='user', content=prompt)],
                seed=seed, reasoning_effort='none', **pair.PARAMS)


def check_response(row, payload):
    require(set(row) == {'payload', 'content', 'finish', 'tokens'}
            and audit.canonical(row['payload']) == audit.canonical(payload)
            and type(row['tokens']) is int and 0 <= row['tokens'] <= 4096
            and row['finish'] in ('stop', 'length') and isinstance(row['content'], str),
            'Invalid Inkling request or response')


class Inference(pair.Inference):
    def generate(self, index, path, prompt, seed):
        if self.key != 'L':
            return super().generate(index, path, prompt, seed)
        try:
            payload = request_body(prompt, seed)
            if not path.exists():
                for attempt in range(5):
                    try:
                        answer = self.request(self.ports[index], payload)
                        break
                    except OSError as exc:
                        if attempt == 4 or isinstance(exc, HTTPError) and exc.code < 500:
                            raise
                        time.sleep(2**attempt)
                require(answer['model'] == self.name and len(answer['choices']) == 1,
                        'Unexpected Inkling response')
                choice = answer['choices'][0]
                row = dict(payload=payload, content=choice['message']['content'] or '',
                           finish=choice['finish_reason'], tokens=answer['usage']['completion_tokens'])
                check_response(row, payload)
                pair.seal(path, row)
            row = pair.read(path)
            check_response(row, payload)
            return row['content']
        finally:
            with self.lock:
                self.pending[index] -= 1


def responses(archive, folder, role, model, prompt, seed, stats):
    if model != 'L':
        return BASE_RESPONSES(archive, folder, role, model, prompt, seed, stats)
    result = []
    for i in range(pair.PAIRS):
        row = archive.read(folder / f'{role}{i}.json')
        check_response(row, request_body(prompt, seed+i))
        stats[role+'_calls'] += 1
        stats[role+'_tokens'] += row['tokens']
        stats[role+'_truncated'] += row['finish'] == 'length'
        result.append(row['content'])
    return result


@contextmanager
def adapter():
    with ExitStack() as stack:
        stack.enter_context(patch.dict(pair.MODELS, L=MODEL))
        stack.enter_context(compat.adapter())
        stack.enter_context(patch.object(run, 'config', config))
        stack.enter_context(patch.object(pair, 'Inference', Inference))
        stack.enter_context(patch.object(audit, 'responses', responses))
        yield stack


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=['check', 'generate', 'audit'])
    parser.add_argument('--workers', type=int, default=64, choices=range(1, 201), metavar='N')
    args = parser.parse_args()
    os.umask(0o077)
    with adapter() as stack:
        data = pair.public()
        cfg = config(data)
        print(len(data), cfg['checkpoints'], cfg['settings'], flush=True)
        if args.phase == 'check':
            verify_pool(compat.OUT / 'first', data)
            print('Verified first-round pool', INITIAL_SHA)
            return
        OUT.mkdir(exist_ok=True, parents=True)
        lock = stack.enter_context((OUT / 'lock').open('a'))
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if args.phase == 'generate':
            for arm in run.ARMS:
                require(not any((OUT / arm / name).exists() for name in
                                ('scores.json', 'scoring.json', 'evaluation')), 'Generation closed')
            seed_pool(OUT, data)
            run.generate(OUT, data, cfg, args.workers)
        verify_pool(OUT / 'first', data)
        run.verify(OUT, data, cfg)


if __name__ == '__main__':
    main()
