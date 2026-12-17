"""CVDP first Lean response only. This separate token-limit diagnostic never selects RTL."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import csv
import fcntl
from io import StringIO
import os

from inkling_pair import OUT, Inference, adapter, pair, require, request_body, check_response

DEST = OUT.with_name('inkling_limit')
SEED = pair.SEED + pair.PAIRS * pair.TURNS


def setup(row):
    header = row['header']
    q = row['question'].strip()+'\n\nRequired module interface:\n'+header.strip()
    signal = pair.sim.stimuli(header, pair.SEED)
    prompt = pair.lean_reference.build_prompt(q, signal.inputs, signal.outputs, 0, '', '')
    return request_body(prompt, SEED), signal


def validate(row, payload):
    require(row['payload'] == payload and row['finish'] in ('stop','length')
            and 0 <= row['tokens'] <= 8192 and isinstance(row['content'], str),
            'Unexpected 8192-token response')


def generate(api, key, task):
    payload, _ = setup(task)
    payload['max_tokens'] = 8192
    path = DEST / key / 'response.json'
    if not path.exists():
        answer = api.request(api.ports[0], payload)
        require(answer['model'] == api.name and len(answer['choices']) == 1, 'Unexpected model')
        choice = answer['choices'][0]
        row = dict(payload=payload, content=choice['message']['content'] or '',
                   tokens=answer['usage']['completion_tokens'], finish=choice['finish_reason'])
        validate(row, payload)
        path.parent.mkdir(parents=True, exist_ok=True)
        pair.seal(path, row)
    validate(pair.read(path), payload)


def compare(key, task):
    payload, signal = setup(task)
    short = pair.read(OUT / 'lean' / key / 'turn_0/r0.json')
    long = pair.read(DEST / key / 'response.json')
    check_response(short, payload)
    validate(long, dict(payload, max_tokens=8192))
    result = dict(task=key)
    for limit, row in ((4096, short), (8192, long)):
        code = pair.lean_reference.extract(row['content'])
        trace, err = pair.reference('lean', code, signal)
        result[f'length_{limit}'] = int(row['finish'] == 'length')
        result[f'empty_{limit}'] = int(not row['content'])
        result[f'runnable_{limit}'] = int(err is None and trace is not None and len(trace) == 1000)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('phase', choices=('generate', 'compare'))
    args = parser.parse_args()
    os.umask(0o077)
    data = {k: v for k, v in pair.public().items() if k.startswith('cvdp/')}
    require(len(data) == 78, 'Unexpected task set')
    DEST.mkdir(exist_ok=True, parents=True)
    with (DEST / 'lock').open('a') as lock, adapter() as stack:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        pair.seal(DEST / 'config.json', dict(model=list(pair.MODELS['L']), seed=SEED, limit=8192,
                  script=pair.sha(pair.ROOT / 'inkling_limit.py')))
        if args.phase == 'generate':
            server = Inference('L', stack)
            require(len(server.ports) == 1, 'Use a single separate Inkling instance')
            futures = [server.executors[0].submit(generate, server, k, data[k])
                       for k in sorted(data, key=lambda x: -len(data[x]['question']))]
            for i, job in enumerate(futures, 1):
                job.result()
                print(i, len(futures), flush=True)
            return
        with ThreadPoolExecutor(8) as pool:
            rows = list(pool.map(lambda k: compare(k, data[k]), sorted(data)))
        raw = StringIO()
        writer = csv.DictWriter(raw, fieldnames=list(rows[0]), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
        p = pair.ROOT / 'results/inkling_pair/cvdp_limit.csv'
        p.parent.mkdir(exist_ok=True)
        if p.exists():
            require(p.read_text() == raw.getvalue(), 'Diagnostic results changed')
        else:
            p.write_text(raw.getvalue())
        print({k: sum(r[k] for r in rows) for k in rows[0] if k != 'task'})


if __name__ == '__main__':
    main()
