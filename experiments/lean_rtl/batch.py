"""Five independent model samples per task. Each result is atomically checkpointed."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import asdict, dataclass
import fcntl
import hashlib
import importlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import traceback
from threading import BoundedSemaphore
from urllib.error import URLError

from rtlflow import ROOT, TOOLCHAINS, interface, prompt, body_from, lean_source, compile_lean, toolchain, wrap

from client import generate, verify_service, MODEL

SIZES = {'vev2':156, 'rtllm':33, 'chipbench':30, 'cvdp':78}
SAMPLES = 5
TEMP = {'vev2':1.0, 'rtllm':1.0, 'chipbench':1.0, 'cvdp':1.0}
COMPILE = BoundedSemaphore(10)
SETTINGS = dict(max_tokens=8192, top_p=0.95, top_k=20,
                chat_template_kwargs={'enable_thinking':False})
BASELINE_SETTINGS = dict(SETTINGS, max_tokens=4096)
MAIN = tuple(SIZES)


@dataclass(frozen=True)
class Checkpoint:
    precision: str
    repository: str
    revision: str

    @property
    def model(self):
        # The two Goedel precisions share a served name.
        return self.repository.split('/')[1].removesuffix('-FP8')


CHECKPOINTS = {
    'fp8': Checkpoint('fp8', 'PrincetonPLI/Goedel-Prover-V3-FP8',
                      '88630c2b801302bd4f6528abb0963371ddd4dbff'),
    'bf16': Checkpoint('bf16', 'PrincetonPLI/Goedel-Prover-V3',
                       'a3c768ef80fa584bee63777bc68eecaf6c0858ca'),
    'pythagoras_bf16': Checkpoint('bf16', 'Pythagoras-LM/Pythagoras-Prover-32B',
                                  'de862fe8358461b5b90e95d25609929d4ff6ef9d'),
    'seed_coder_bf16': Checkpoint('bf16', 'ByteDance-Seed/Seed-Coder-8B-Instruct',
                                  '1c5af72afa21c22c9272a0b60a3a404195e88fcd'),
    'oprover_bf16': Checkpoint('bf16', 'm-a-p/OProver-32B',
                               '81410928f35c5164ba3e5d565149f0d0a06ec5b9'),
}


def validate_replay(source, config):
    old = json.loads((source/'manifest.json').read_text())
    if old.get('tutorial', False) != config.get('tutorial', False):
        raise ValueError('Replay has different tutorial settings')
    # Only historical CKTLean manifests predate explicit compiler metadata.
    for key in TOOLCHAINS['sparkle']:
        legacy = TOOLCHAINS['cktlean'].get(key)
        if old.get(key, legacy)!=config.get(key, legacy):
            raise ValueError(f'Replay has different {key}')
    for key in ('model','params','temperatures','seeds','prompts','chipbench_revision','chipbench_subset'):
        if old[key]!=config[key]:
            raise ValueError(f'Replay has different {key}')
    if old.get('checkpoint') != config['checkpoint']:
        if 'checkpoint' in old or source != ROOT/'runs/fp8_all' or config['checkpoint']['precision']!='fp8':
            raise ValueError('Unverified replay checkpoint')
    hashes = {}
    for suite, prompts in old['prompts'].items():
        for name, sha in prompts.items():
            for seed in old['seeds']:
                folder = source/suite/name/f'sample_{seed}'
                data = (folder/'response.json').read_bytes()
                answer = json.loads(data)
                if (digest((folder/'prompt.txt').read_bytes())!=sha or answer['seed']!=seed or
                    answer['model']!=config['model'] or answer['temperature']!=TEMP[suite]):
                    raise ValueError(f'Invalid replay input {folder}')
                hashes[str(folder.relative_to(source))] = digest(data)
    return hashes


def write_json(path, obj):
    tmp = path.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, indent=2, ensure_ascii=False)+'\n')
    tmp.replace(path)


def digest(data):
    return hashlib.sha256(data).hexdigest()


def collect(compiler='sparkle', *, tutorial=True):
    groups = {}
    for key, n in SIZES.items():
        mod = importlib.import_module('bench_'+key)
        tasks = mod.tasks()
        if len(tasks)!=n or len({t['id'] for t in tasks})!=n:
            raise ValueError(f'{key}: expected {n} distinct tasks, found {len(tasks)}')
        groups[key] = []
        for t in tasks:
            if not t['id'] or '/' in t['id'] or t['id'].startswith('.') or not t['question'].strip():
                raise ValueError(f"Invalid task {key} {t['id']}")
            try:
                io = interface(t['header'])
            except Exception as e:
                raise ValueError(f"{key} {t['id']}: {e}") from e
            # Keep references and evaluation files out of the model request.
            msg = prompt(t['question'], io, compiler, tutorial=tutorial)
            groups[key].append((key,t,io,msg,mod.score))
        print(f"{key}: {n} interfaces validated")
    return groups


def generation_settings(compiler, max_tokens=None):
    settings = SETTINGS if compiler == 'sparkle' else BASELINE_SETTINGS
    if max_tokens is None:
        return settings.copy()
    if max_tokens < 1:
        raise ValueError('max_tokens must be positive')
    return dict(settings, max_tokens=max_tokens)


def manifest(groups, checkpoint=CHECKPOINTS['bf16'], compiler='sparkle', *, tutorial=True, max_tokens=None):
    if compiler=='sparkle' and checkpoint.precision!='bf16':
        raise ValueError('Sparkle runs require a BF16 checkpoint')
    files = [ROOT/'batch.py', ROOT/'client.py', ROOT/'rtlflow.py', *sorted(ROOT.glob('bench_*.py'))]
    tutorial = compiler == 'sparkle' and tutorial
    if tutorial:
        files.append(ROOT/'sparkle_tutorial.py')
    return dict(**TOOLCHAINS[compiler], model=checkpoint.model, checkpoint=asdict(checkpoint), chipbench_subset='dataset_self_contain',
                chipbench_revision=(ROOT/'data/chipbench/REVISION').read_text().split()[0],
                params=generation_settings(compiler, max_tokens), tutorial=tutorial,
                temperatures=TEMP, seeds=list(range(SAMPLES)), scripts={p.name:digest(p.read_bytes()) for p in files},
                prompts={k:{t['id']:digest(msg.encode()) for _,t,_,msg,_ in group}
                         for k,group in groups.items()})


def predict(msg, folder, key, seed, replay=None, model=MODEL, *, params=SETTINGS):
    cached = folder/'response.json'
    if replay is not None:
        source, hashes = replay
        rel = Path(key)/folder.parent.name/f'sample_{seed}'
        data = (source/rel/'response.json').read_bytes()
        if digest(data)!=hashes[str(rel)]:
            raise ValueError(f'Replay answer changed: {rel}')
        (folder/'prompt.txt').write_text(msg)
        cached.write_bytes(data)
        return json.loads(data)
    if cached.exists():
        answer = json.loads(cached.read_text())
        if (answer['seed']!=seed or answer['model']!=model or answer['temperature']!=TEMP[key] or
                (folder/'prompt.txt').read_text()!=msg):
            raise ValueError(f'Invalid cached response {folder}')
        return answer
    (folder/'prompt.txt').write_text(msg)
    for attempt in range(3):
        try:
            response = generate([dict(role='user',content=msg)], model=model, temperature=TEMP[key], seed=seed, **params)
            break
        except (URLError, TimeoutError, ConnectionError) as exc:
            if attempt == 2 or getattr(exc, 'code', 503) not in (429, 500, 502, 503, 504):
                raise
            time.sleep(3 * (attempt+1))
    if response['model'] != model:
        raise RuntimeError(f"Unexpected model: {response['model']}")
    c = response['choices'][0]
    answer = dict(model=model, seed=seed, temperature=TEMP[key], finish=c['finish_reason'], usage=response['usage'],
                  content=c['message'].get('content') or '')
    write_json(cached, answer)
    return answer


def evaluate(job, folder, seed, replay=None, model=MODEL, compiler='sparkle', *, params=None):
    key, task, io, msg, score = job
    row = dict(suite=key, id=task['id'], sample=seed)
    start = time.monotonic()
    def finish(status, **fields):
        row.update(status=status, seconds=round(time.monotonic()-start, 2), **fields)
        write_json(folder/'result.json',row)
        return row
    folder.mkdir(parents=True,exist_ok=True)
    # A transport failure is infrastructure, not a failed design. Keep it pending for resume.
    try:
        answer = predict(msg,folder,key,seed,replay,model,params=params or generation_settings(compiler))
    except (URLError, TimeoutError, ConnectionError) as e:
        (folder/'request_error.log').write_text(str(e))
        raise
    row.update(tokens=answer['usage']['completion_tokens'], finish=answer['finish'])
    if not answer['content'].strip() or answer['finish'] != 'stop':
        return finish('generation_limit' if answer['finish']=='length' else 'no_code')
    try:
        try:
            body = body_from(answer['content'],io,compiler)
        except ValueError as e:
            return finish('invalid_dsl', reason=str(e))
        with COMPILE:
            raw = compile_lean(lean_source(body,io,compiler), folder, compiler)
        if not raw:
            return finish('lean_compile_fail')
        try:
            design = wrap(raw,io)
        except ValueError as e:
            return finish('interface_fail',reason=str(e))
        (folder/'Design.sv').write_text(design)
        row['rtl'] = True
        status = score(task, design, folder)
        if key == 'chipbench' and (folder/'chipbench.json').exists():
            row['strict'] = json.loads((folder/'chipbench.json').read_text())['strict']
        return finish(status)
    except subprocess.TimeoutExpired:
        return finish('timeout')
    except Exception:
        (folder/'error.log').write_text(traceback.format_exc())
        return finish('evaluation_error')


def stats(rows, total):
    counts = Counter(row['status'] for row in rows)
    done = len(rows)
    if any(type(r['sample']) is not int or r['sample'] not in range(SAMPLES) for r in rows):
        raise ValueError('Invalid sample index')
    if (len({(r['suite'],r['id'],r['sample']) for r in rows}) != done or
            len({(r['suite'],r['id']) for r in rows}) > total):
        raise ValueError('Duplicate or excess records')
    state = dict(total_tasks=total, samples=total*SAMPLES, completed=done, pending=total*SAMPLES-done,
                 rtl=sum(bool(r.get('rtl')) for r in rows), outcomes=dict(sorted(counts.items())))
    for field in ('strict','functional'):
        hits = [r for r in rows if r.get(field,r['status']) == 'pass']
        # Worker completion order is unrelated to the sample number.
        first_passed = sum(r['sample'] == 0 for r in hits)
        solved = len({(r['suite'],r['id']) for r in hits})
        state[field] = dict(passed_samples=len(hits), first_passed=first_passed, solved=solved,
                            pass_at_1=first_passed/total if not state['pending'] else None,
                            pass_at_5=solved/total if not state['pending'] else None)
    return state


def update(output, rows):
    suites = {k:stats([r for r in rows if r['suite']==k],n) for k,n in SIZES.items()}
    main = stats(rows,sum(SIZES.values()))
    report = dict(suites=suites, chipmate_combined=main)
    write_json(output/'summary.json',report)
    if not main['pending']:
        write_json(output/'results.json',sorted(rows,key=lambda r:(r['suite'],r['id'],r['sample'])))
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--out', type=Path)
    parser.add_argument('--check', action='store_true',help='parse inputs only, no inference or scoring')
    parser.add_argument('--workers', type=int, choices=range(1,65), default=6)
    parser.add_argument('--checkpoint', '--precision', choices=CHECKPOINTS, default='bf16')
    parser.add_argument('--compiler', choices=TOOLCHAINS, default='sparkle')
    parser.add_argument('--max-tokens', type=int, help='Output token limit (Sparkle 8192, CKTLean 4096)')
    parser.add_argument('--no-tutorial', action='store_true', help='Use the published guide without the Sparkle tutorial examples')
    parser.add_argument('--audit', action='store_true', help='Check all artifacts after scoring')
    parser.add_argument('--replay-from', type=Path, help='Rescore only saved responses, never request generation')
    args=parser.parse_args()
    selected = CHECKPOINTS[args.checkpoint]
    if args.compiler=='sparkle' and selected.precision!='bf16':
        parser.error('Sparkle runs require BF16. Use --compiler cktlean for historical FP8.')
    if args.max_tokens is not None and args.max_tokens < 1:
        parser.error('--max-tokens must be positive')
    tutorial = args.compiler == 'sparkle' and not args.no_tutorial
    groups = collect(args.compiler, tutorial=tutorial)
    config = manifest(groups, selected, args.compiler, tutorial=tutorial, max_tokens=args.max_tokens)
    limit = config['params']['max_tokens']
    if args.out is None:
        name = args.checkpoint + '_all' if args.checkpoint in ('fp8', 'bf16') else args.checkpoint
        directory = ROOT/'runs'
        if args.compiler == 'sparkle' or limit != BASELINE_SETTINGS['max_tokens']:
            directory = directory/args.compiler/f"{'tutorial' if tutorial else 'guide'}-{limit}"
        args.out = directory/name
    print(f'{args.compiler} {selected.repository} {selected.precision} @ {selected.revision} '
          f'max_tokens={limit} tutorial={tutorial} -> {args.out}')
    replay = None
    if args.replay_from:
        source = args.replay_from.resolve()
        if source==args.out.resolve():
            raise ValueError('Do not overwrite an archived run')
        hashes = validate_replay(source,config)
        replay = (source,hashes)
        config['replay'] = dict(source=str(source),sha256=digest(json.dumps(hashes,sort_keys=True).encode()))
    if args.check:
        return
    output = args.out.resolve()
    if output.is_relative_to(ROOT/'results'):
        raise SystemExit('Use a private runs/ directory for new samples')
    output.mkdir(parents=True,exist_ok=True)
    lock = (output/'run.lock').open('a')
    fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
    saved = output/'manifest.json'
    if not saved.exists() and any(output.glob('*/*/sample_*')):
        raise ValueError('Cannot establish provenance for this directory')
    if saved.exists() and json.loads(saved.read_text())!=config:
        raise SystemExit('Sources, settings or prompts changed. Use a fresh --out.')
    # Keep a hash-verifiable source snapshot, separate from model outputs.
    snapshot = output/'evaluator'
    snapshot.mkdir(exist_ok=True)
    for name in config['scripts']:
        shutil.copyfile(ROOT/name, snapshot/name)
    write_json(saved,config)
    rows, jobs = [], []
    # Interleave the four benchmark sets.
    all_jobs = [groups[k][i] for i in range(max(SIZES.values())) for k in MAIN
                if i < len(groups[k])]
    for job,seed in [(j,i) for j in all_jobs for i in range(SAMPLES)]:
        key, t, *_ = job
        folder = output/key/t['id']/f'sample_{seed}'
        checkpoint = folder/'result.json'
        if checkpoint.exists():
            saved_row = json.loads(checkpoint.read_text())
            if (saved_row['suite'],saved_row['id'],saved_row['sample']) != (key,t['id'],seed):
                raise ValueError(f'Invalid checkpoint {checkpoint}')
            rows.append(saved_row)
        else:
            jobs.append((job,folder,seed))
    update(output,rows)
    if jobs:
        for binary in ['iverilog','vvp','prlimit']:
            if not shutil.which(binary):
                raise SystemExit(f'{binary} unavailable')
        toolchain(args.compiler)
        if not replay:
            verify_service(selected.precision, model=selected.model)
    print(f'{len(rows)} completed, {len(jobs)} pending in {output}')
    start = time.monotonic()
    pool = ThreadPoolExecutor(max_workers=args.workers)
    try:
        futures = [pool.submit(evaluate,*j,replay,selected.model,args.compiler,params=config['params']) for j in jobs]
        for f in as_completed(futures):
            row = f.result()
            rows.append(row)
            update(output,rows)
            print(f"[{len(rows)}/{len(all_jobs)*SAMPLES}] {time.monotonic()-start:.0f}s "
                  f"{row['suite']} {row['id']} #{row['sample']} {row['status']} {row['tokens']} tokens")
    finally:
        pool.shutdown(wait=True,cancel_futures=True)
    report=update(output,rows)
    if jobs and not replay:
        verify_service(selected.precision, model=selected.model)
    for key, result in {**report['suites'], 'chipmate_combined':report['chipmate_combined']}.items():
        print(f"{key}: pass@1={result['functional']['pass_at_1']:.2%}, pass@5={result['functional']['pass_at_5']:.2%}")
    if args.audit:
        # Run only after a complete batch, while still holding the directory lock.
        for script, flags in [('report.py',['--audit']), ('diagnostics.py',[]), ('source_audit.py',[])]:
            subprocess.run([sys.executable, '-B', ROOT/script, output, *flags], check=True)
        with (output/'compatibility.log').open('w') as log:
            subprocess.run([sys.executable, '-B', ROOT/'compat_audit.py', output], stdout=log, check=True)
    if any(r['status'] in ('evaluation_error','testbench_error') for r in rows):
        raise SystemExit('Inspect evaluation errors in the per-task logs.')


if __name__=='__main__':
    main()
