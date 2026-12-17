"""Rebuild every independent request from the public-only input file without a model."""
import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory

from tri_inputs import OUT, check_v, dual, evidence, fingerprint, pair, payload, require, validate
from tri_proof import prepared


def replay(role, key, item, original):
    source = OUT/'initial'/role/key
    stats = Counter()
    with TemporaryDirectory() as tmp:
        root = Path(tmp)

        def ask(path, prompt, seed, limit=None):
            require(path.parent == root and not path.exists(), 'Unexpected request path')
            saved = pair.read(source/path.name)
            text = validate(saved, payload(role,prompt,seed,limit))
            stats['calls'] += 1
            stats['tokens'] += saved['tokens']
            stats['length'] += saved['finish']=='length'
            pair.seal(path,saved)
            return text

        rebuilt = evidence(root,role,item,ask)
        require(rebuilt==original and fingerprint(root)==fingerprint(source), 'Input replay changed '+key)
    return stats


def audit(role):
    data = dual.inputs()
    check_v(data)
    records = prepared(role, data)
    with ThreadPoolExecutor(16) as pool:
        totals = sum(pool.map(lambda k:replay(role,k,data[k],records[k]), sorted(data)), Counter())
    print(role, len(records), 'tasks replayed plus 468 checked Verilog requests', dict(totals))


if __name__=='__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('role',choices=('G','I','P'))
    audit(parser.parse_args().role)
