"""Rebuild a frozen run from public inputs and stored replies in a fresh directory."""
import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import tempfile
from threading import local
from unittest.mock import patch

import client
import property_all as run
from property_all import agent_a, batch, pilot, read, rtl, sha


def audit(out, key, workers):
    source = out/key
    if not (source/'frozen.json').is_file():
        raise ValueError('No frozen run')
    manifest = read(source/'manifest.json')
    if manifest != run.manifest(out, key):
        raise ValueError('Changed manifest')
    pilot.MODEL = batch.CHECKPOINTS[agent_a.MODELS[key]]
    rtl.toolchain('sparkle')
    current = local()

    def reply(messages, **kwargs):
        seed = kwargs['seed']
        role = 'structure' if seed == 9 else 'properties' if seed >= 7 else 'structured'
        folder = source/current.task/role/str(seed)
        if (seed in current.seen or
                kwargs != dict(model=pilot.MODEL.model, temperature=manifest['temperature'], seed=seed,
                               **manifest['params']) or len(messages) != 1 or
                set(messages[0]) != {'role', 'content'} or messages[0]['role'] != 'user'):
            raise ValueError(f'Unexpected request at {folder}')
        if messages[0]['content'].encode() != (folder/'prompt.txt').read_bytes():
            raise ValueError(f'Failed to reconstruct the prompt at {folder}')
        ans = read(folder/'response.json')
        if any(ans[k] != kwargs[k] for k in ('model', 'temperature', 'seed')):
            raise ValueError(f'Wrong completion at {folder}')
        current.seen.add(seed)
        return dict(model=ans['model'], usage=ans['usage'],
                    choices=[dict(finish_reason=ans['finish'], message=dict(content=ans['content']))])

    def replay(task):
        current.task = task
        current.seen = set()
        # Exercise the original request path with a local reply provider.
        row = run.trajectory(jobs[task], fresh/task, False)
        if row != read(source/task/'choice.json'):
            raise ValueError(f'Replay diverged at {task}')
        if len(current.seen) != len(list((source/task).glob('*/*/response.json'))):
            raise ValueError(f'Unused response for {task}')
        return row, len(current.seen)

    with tempfile.TemporaryDirectory(prefix='blind-') as tmp, \
         patch.object(batch, 'collect', side_effect=AssertionError), \
         patch.object(client, 'request', side_effect=AssertionError), \
         patch.object(batch, 'generate', new=reply), \
         ThreadPoolExecutor(workers) as pool:
        fresh = Path(tmp)
        jobs = run.public_jobs(read(out/'inputs.json'))
        pending = {pool.submit(replay, task): task for task in jobs}
        rebuilt, requests = {}, 0
        for fut in as_completed(pending):
            rebuilt[pending[fut]], count = fut.result()
            requests += count
            if len(rebuilt) % 50 == 0:
                print(f'{len(rebuilt)}/{len(jobs)} reconstructed', flush=True)
        pilot.seal(fresh/'frozen.json', dict(manifest_sha256=sha(source/'manifest.json'),
                                             tasks={k: rebuilt[k] for k in sorted(rebuilt)}))
        if sha(fresh/'frozen.json') != sha(source/'frozen.json'):
            raise ValueError('Freeze digest changed')
        print(key, len(rebuilt), 'tasks,', requests, 'requests, identical frozen SHA-256',
              sha(fresh/'frozen.json'), flush=True)


if __name__ == '__main__':
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument('model', choices=agent_a.MODELS)
    p.add_argument('--out', type=Path, default=run.DEFAULT)
    p.add_argument('--workers', type=int, default=16)
    args = p.parse_args()
    if not 1 <= args.workers <= 64:
        p.error('Use 1 to 64 workers')
    os.umask(0o077)
    audit(args.out.resolve(), args.model, args.workers)
