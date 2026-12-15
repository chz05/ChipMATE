#!/usr/bin/env python3
"""Restore the pinned public benchmark inputs. No model, build, or simulation."""
import argparse
import hashlib
import json
from pathlib import Path
import tarfile
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data'
REPO = ROOT.parents[1]


def check(content, expected, name):
    if hashlib.sha256(content).hexdigest() != expected:
        raise ValueError(f'SHA-256 mismatch for {name}. Inspect the file before retrying.')


def github(repo, commit, wanted):
    """Read only the listed regular files. Never extract arbitrary archive paths."""
    url = f'https://codeload.github.com/{repo}/tar.gz/{commit}'
    print(f'Fetching {url}', flush=True)
    files = {}
    with urlopen(url, timeout=120) as stream, tarfile.open(fileobj=stream, mode='r|gz') as tar:
        for member in tar:
            name = member.name.partition('/')[2]
            if name in wanted and member.isfile():
                files[name] = tar.extractfile(member).read()
                if files.keys() == wanted:
                    break
    if files.keys() != wanted:
        raise ValueError(f'Missing from {repo}: {wanted - files.keys()}')
    return files


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--local', type=Path, default=Path.home()/'LeanRTL/data',
                        help='Prepared data directory to try before downloading')
    parser.add_argument('--offline', action='store_true', help='Disable downloads')
    parser.add_argument('--check', action='store_true', help='Verify the installed data only')
    parser.add_argument('--dry-run', action='store_true', help='Verify sources without writing files')
    args = parser.parse_args()

    lock = json.loads((DATA/'lock.json').read_text())
    for directory, key in [(REPO, 'chipmate'), (DATA, 'metadata')]:
        for name, digest in lock[key].items():
            check((directory/name).read_bytes(), digest, name)

    rt = json.loads((DATA/'rtllm/manifest.json').read_text())
    cb = json.loads((DATA/'chipbench/version.json').read_text())
    pairs = {row['directory']: (row['reference'], row['sha256'])
             for row in rt['chipmate'] + rt['extra']}
    required = set(lock['licenses'])
    required.update(f'rtllm/source/{directory}/{name}' for directory, (ref, _) in pairs.items()
                    for name in ('design_description.txt', ref))
    required.update('chipbench/' + f for f in cb['sc_files'])
    required.update('cvdp/' + f for f in lock['cvdp'])
    files = {}
    for name in sorted(required):
        target = DATA/name
        if target.is_file():
            files[name] = target.read_bytes()
        elif not args.check and (args.local/name).is_file():
            files[name] = (args.local/name).read_bytes()
        elif args.check or args.offline:
            raise FileNotFoundError(f'Missing {name} in requested data directories')

    for prefix, repo, rev in [('rtllm/source/', 'hkust-zhiyao/RTLLM', rt['revision']),
                              ('chipbench/', 'zhongkaiyu/ChipBench', cb['upstream'])]:
        missing = {f[len(prefix):] for f in required - files.keys() if f.startswith(prefix)}
        if missing:
            for name, body in github(repo, rev, missing).items():
                files[prefix+name] = body
    for name in sorted(required - files.keys()):
        url = ('https://huggingface.co/datasets/nvidia/cvdp-benchmark-dataset/resolve/'
               + lock['cvdp_revision'] + '/' + name.removeprefix('cvdp/'))
        print(f'Fetching {url}', flush=True)
        with urlopen(url, timeout=120) as stream:
            files[name] = stream.read()

    for name, sha in lock['licenses'].items():
        check(files[name], sha, name)
    for directory, (ref, sha) in pairs.items():
        prefix = 'rtllm/source/' + directory + '/'
        check(files[prefix+'design_description.txt'] + b'\0' + files[prefix+ref], sha, directory)
    for name, sha in cb['sc_files'].items():
        check(files['chipbench/'+name], sha, name)
    sc_dir = DATA/'chipbench/Verilog Gen/dataset_self_contain'
    extras = {str(f.relative_to(DATA/'chipbench')) for f in sc_dir.glob('*') if f.is_file()}
    if extras - cb['sc_files'].keys():
        raise ValueError(f'Unexpected files in {sc_dir}')
    for name, sha in lock['cvdp'].items():
        check(files['cvdp/'+name], sha, name)
    rev = 'chipbench/REVISION'
    if args.check or (DATA/rev).exists():
        if (DATA/rev).read_text().split()[0] != cb['upstream']:
            raise ValueError('ChipBench revision mismatch')
    else:
        files[rev] = (cb['upstream']+'\n').encode()

    if not (args.check or args.dry_run):
        for name, body in files.items():
            path = DATA/name
            if not path.exists():
                path.parent.mkdir(parents=True, exist_ok=True)
                with path.open('xb') as handle:
                    handle.write(body)
    print('Verified VerilogEval V2 (156), RTLLM V2 (33 selected from 50), '
          'ChipBench-SC (30), and CVDP cid003 (78).')


if __name__ == '__main__':
    main()
