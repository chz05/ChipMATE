"""Translate only the generated RTL. No simulator objectives or benchmark inputs here."""
from concurrent.futures import ThreadPoolExecutor, as_completed
import fcntl
import os
from pathlib import Path
import subprocess

from tri_inputs import OUT, ROOT, V_SHA, check, check_v, compat, dual, initial_v, open_run, pair, require


def translate(root, sig, code):
    """Keep exact submitted bytes, never silently repair or simplify the design."""
    root.mkdir(parents=True, exist_ok=True)
    if not code:
        return dict(status='missing')
    try:
        safe = check.rtl('```verilog\n'+code+'\n```')
        if safe.strip() != code:
            raise check.Invalid('Design normalization changed')
        _, circuit, route, _ = check.translate(root, sig, code, dual.routes(sig))
    except (check.Invalid, subprocess.TimeoutExpired) as exc:
        check.put(root/'diagnostic.txt', str(exc)[:1200])
        return dict(status='untranslated', diagnostic=pair.sha(root/'diagnostic.txt'))
    require((root/'Circuit.lean').read_text() == circuit
            and (root/'Design.sv').read_text() == code, 'Changed importer inputs')
    return dict(status='imported', route=route, exhaustive=check.bits(sig) <= 8,
                design=pair.sha(root/'Design.sv'), circuit=pair.sha(root/'Circuit.lean'))


def build(dest, key, item):
    sig = check.interface(item)
    codes = [compat.normalize(pair.prompts.extract_verilog(s), 'TopModule') for s in initial_v(key, item)]
    result = {}
    for i, code in enumerate(codes):
        j = codes.index(code)
        if j == i:
            result[str(i)] = translate(dest / key / str(i), sig, code)
        else:
            result[str(i)] = dict(result[str(j)], alias=j)
    return result


def config(data):
    manifest = dual.manifest(data)
    for script in ('tri_import.py', 'tri_inputs.py'):
        manifest['scripts'][script] = pair.sha(ROOT/script)
    return dict(scripts=manifest['scripts'], tools=manifest['tools'], source=V_SHA)


def main():
    os.umask(0o077)
    data = dual.inputs()
    check_v(data)
    dest = OUT / 'imports'
    dest.mkdir(exist_ok=True, parents=True)
    with (dest/'lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        open_run(OUT)
        manifest = config(data)
        pair.seal(dest/'manifest.json', manifest)
        with ThreadPoolExecutor(18) as pool:
            jobs = {pool.submit(build, dest, k, v):k for k, v in data.items()}
            records = {}
            for n, f in enumerate(as_completed(jobs), 1):
                records[jobs[f]] = f.result()
                if n % 10 == 0 or n == len(jobs):
                    print(n, 'tasks,', sum(v['status']=='imported' for r in records.values()
                                            for v in r.values()), 'candidates imported', flush=True)
        require(config(data) == manifest, 'Importer changed')
        open_run(OUT)
        pair.seal(dest/'sealed.json', dict(manifest=pair.sha(dest/'manifest.json'),
                                          tasks={k:records[k] for k in sorted(data)}))


if __name__ == '__main__':
    main()
