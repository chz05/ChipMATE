"""Extract a single private five-round run to a new metadata-only CSV."""
import argparse
import csv
import hashlib
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
import agent_a
from results.agent_a import scores


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def fingerprint(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def records(folder, model):
    meta = read(folder / 'manifest.json')
    baseline = read(scores.CONTROL / 'manifest.json')
    paths = read(folder / 'frozen.json')
    verdicts = read(folder / 'verdicts.json')
    reference = {suite+'/'+task: digest for suite, tasks in baseline['prompts'].items()
                 for task, digest in tasks.items()}
    scores.require(meta['rounds'] == scores.LIMIT and meta['params'] == baseline['params']
                   and meta['temperature'] == baseline['temperature']
                   and meta['checkpoint'] == baseline['models'][model], 'Unexpected private configuration')
    scores.require(meta['prompts'] == reference and set(paths) == set(reference), 'Input prompts')
    scores.require(meta['scripts']['agent_a.py'] == fingerprint(Path(agent_a.__file__)), 'Agent version')
    scores.require(set(verdicts) == {k for k, seq in paths.items() if seq and seq[-1]['stage'] == 'rtl'},
                   'Verdict coverage')
    for key, steps in sorted(paths.items()):
        suite, task = key.split('/')
        original = (folder / key / 'round_1' / 'prompt.txt').read_text(encoding='utf-8')
        expected = original
        for i, step in enumerate(steps, 1):
            path = folder / key / f'round_{i}'
            answer = read(path / 'response.json')
            build = read(path / 'compile.json')
            scores.require(all(build[k] == v for k, v in step.items()), f'Compilation record at {key}')
            scores.require((path / 'prompt.txt').read_text(encoding='utf-8') == expected,
                           f'Unexpected feedback at {key} round {i}')
            expected = agent_a.repair_prompt(original, answer['content'], build['feedback'])
            scores.require(step['round'] == i and step['prompt'] == fingerprint(path / 'prompt.txt')
                           and step['response'] == fingerprint(path / 'response.json'), f'Changed {key} round {i}')
            scores.require(answer['seed'] == i - 1 and answer['temperature'] == meta['temperature']
                           and answer['model'] == scores.MODELS[model] and
                           answer['usage']['completion_tokens'] == step['tokens'] and
                           answer['usage']['prompt_tokens'] == step['input_tokens'], f'Response metadata at {key}')
            if i == 1:
                scores.require(step['prompt'] == reference[key], f'First prompt at {key}')
                scores.require(step['response'] == meta['first_sha256'][key], f'First answer at {key}')
            verdict, strict = '', ''
            if step['stage'] == 'rtl':
                scores.require(fingerprint(path / 'Design.sv') == step['design'], f'Changed design at {key}')
                verdict = verdicts[key]['verdict']
                strict = verdicts[key]['strict']
            yield dict(suite=suite, task=task, round=i, stage=step['stage'], tokens=step['tokens'],
                       prompt_tokens=step['input_tokens'], verdict=verdict, strict=strict)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('model', choices=scores.MODELS)
    parser.add_argument('run', type=Path)
    parser.add_argument('destination', type=Path)
    args = parser.parse_args()
    rows = list(records(args.run, args.model))
    summary = scores.analyze(rows, scores.control(args.model))
    with args.destination.open('x', encoding='utf-8', newline='') as stream:
        writer = csv.DictWriter(stream, fieldnames=scores.FIELDS, lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    print(json.dumps(summary['total']['agent_a'], indent=2))


if __name__ == '__main__':
    main()
