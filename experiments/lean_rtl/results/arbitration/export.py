"""Rejoin and verify the frozen choices, then publish an allowlisted CSV and summaries."""
import csv
from hashlib import sha256
from io import StringIO
import json
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arbitration_score import locked, public, require, sha


def export():
    with locked() as (dest, cfg, grades):
        protocol = sha(dest/'scoring.json')
        require(json.loads((dest/'scoring.json').read_bytes()) == cfg and
                json.loads((dest/'scores.json').read_bytes()) == dict(grades, protocol=protocol),
                'Changed offline scores')
        stream = StringIO(newline='')
        writer = csv.DictWriter(stream, public.HEAD, lineterminator='\n')
        writer.writeheader()
        writer.writerows(grades['tasks'])
        csv_bytes = stream.getvalue().encode()
        require(public.analyze(list(csv.DictReader(StringIO(csv_bytes.decode())))) == grades['summary'])
        manifest = dict(cfg, protocol=protocol, scores=sha(dest/'scores.json'),
                        csv=sha256(csv_bytes).hexdigest(), exporter=sha(Path(__file__)))
        files = {'tasks.csv': csv_bytes,
                 'summary.json': (json.dumps(grades['summary'], indent=2)+'\n').encode(),
                 'manifest.json': (json.dumps(manifest, sort_keys=True, indent=2)+'\n').encode()}
        for name, content in files.items():
            path = public.ROOT/name
            require(not path.is_symlink() and (not path.exists() or path.read_bytes() == content),
                    'Existing archive differs')
        for name, content in files.items():
            path = public.ROOT/name
            if not path.exists():
                with path.open('xb') as handle:
                    handle.write(content)
        print(public.table(grades['summary']))


if __name__ == '__main__':
    os.umask(0o077)
    export()
