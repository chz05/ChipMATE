"""VerilogEval v2, paper_repro reworded questions and 200-stimulus scorer."""
import json
from pathlib import Path
import re
import sys

CHIP = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(CHIP))
from paper_repro.vev2.spec_reword import reword
from paper_repro.vev2.vev2_framework import score as simulate, synth_tb


def tasks():
    rows = []
    for line in (CHIP/'examples/verilogeval_v2.jsonl').read_text().splitlines():
        row = json.loads(line)
        header, sep, _ = row['ref_sv'].partition(';')
        if not sep or not re.match(r'\s*module\s+RefModule\s*\(', header):
            raise ValueError(row['task_id'])
        rows.append(dict(id=row['task_id'], question=reword(row['question']),
                         header=header.replace('RefModule', 'TopModule', 1)+';',
                         ref=row['ref_sv']))
    return rows


def score(task, design, dest):
    ref = task['ref']
    tb = synth_tb(ref)
    if not tb or ' !== ' not in tb:
        return 'testbench_error'
    (dest/'RefModule.sv').write_text(ref)
    (dest/'chipmate_tb.sv').write_text(tb)
    return simulate(design, ref, tb)
