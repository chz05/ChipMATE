"""Optional replay using the private frozen V+P pool. No inference or benchmark grading."""
import csv
from dataclasses import replace
from pathlib import Path
import re
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[1]))
import cegis_pair_all as partners
from select_base import CONTROL, compat, pair, require, verify


def flipped(signal, pins):
    # Invert only the reset drives of the generated pairing harness, preserving row order.
    tb = signal.tb
    for pin in pins:
        pattern = rf'^    {re.escape(pin)} = ([01]);$'
        require(re.findall(pattern, tb, re.M) == ['0', '1', '0'], 'Unexpected reset sequence')
        tb = re.sub(pattern, lambda m: f'    {pin} = {1-int(m[1])};', tb, flags=re.M)
    rows = [{n: 1-v if n in pins else v for n, v in row.items()} for row in signal.rows]
    return replace(signal, rows=rows, tb=tb)


def diversity(code, signal):
    rows, err = pair.sim.verilog(code, signal)
    require(not err and len(rows) == 1000, 'Incomplete internal simulation')
    return len({tuple(r.values()) for r in rows})


def replay():
    items = pair.public()
    controls = verify(items)
    found = {}
    with (HERE / 'diagnostics.csv').open(encoding='utf-8', newline='') as source:
        for row in csv.DictReader(source):
            if row['pair'] != 'full':
                continue
            k = row['task']
            ctrl = controls[k]
            choice = pair.read(CONTROL / 'python' / k / 'choice.json')
            signal = pair.sim.stimuli(items[k]['header'], pair.SEED + choice['selected'][0])
            if not signal.offset:
                continue
            code = (CONTROL / 'python' / k / 'Design.sv').read_text()
            # A screening heuristic, not a universal detector of polarity.
            pins = [n for n, w in signal.inputs if w == 1 and pair.sim.cv.is_reset(n)
                    and all(r[n] == 0 for r in signal.rows[signal.offset:])
                    and re.search(r'[!~]\s*' + re.escape(n) + r'\b', code)]
            if not pins:
                continue
            original = partners.partner(k, items[k], ctrl)
            require(original.original == 1 and signal == original.signal, 'Pairing changed')
            test = flipped(signal, pins)
            alt = replace(original, signal=test, trace=pair.sim.python(original.reference, test))
            rate = alt.agreement(code)
            require(rate is not None, 'Cannot compare flipped stimulus')
            native = compat.normalize(code, signal.top)
            found[k] = [','.join(pins), str(diversity(native, signal)),
                        str(diversity(native, test)), f'{rate:.8f}']
    with (HERE / 'reset_probe.csv').open(encoding='utf-8', newline='') as source:
        rows = csv.reader(source)
        next(rows)
        expected = {k: fields for k, *fields in rows}
    require(found == expected and len(found) == 25, 'Reset sensitivity changed')
    print('Replayed the 25 archived pairs and their reset-only diagnostics.')


if __name__ == '__main__':
    replay()
