"""Post-freeze diagnostic of the only Python override, using its public map.

Run from experiments/lean_rtl with the private replay available. No selector
imports this file. The input order is independent of the Lean table reader.
"""
from pathlib import Path
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))
from arbitration_run import OUT, audit, base, pair, readings, require
from arbitration_select import old


def check():
    require(pair.read(OUT/'audited.json') == audit(), 'Run has not been replayed')
    records = pair.read(OUT/'frozen.json')['tasks']
    (k, row), = [(k, r) for k, r in records.items() if r['override']]
    require(k == 'vev2/Prob113_2012_q1g', 'Unexpected override')
    data, _, _ = readings.inputs()
    item = data[k]
    axis = ['00', '01', '11', '10']
    # Transcription of the public specification. Both axes list the lower
    # bit first. Check the transcription before comparing any implementation.
    cells = ['1001', '0000', '1110', '1101']
    text = ''.join(item['question'].split())
    require('x[0]x[1]x[2]x[3]' + ''.join(axis) in text, 'Different axes')
    for label, values in zip(axis, cells, strict=True):
        require(label + '|' + '|'.join(values) + '|' in text, 'Different public map')
    vectors = [dict(x=i) for i in range(16)]
    expected = []
    for i in range(16):
        bits = f'{i:04b}'
        r, c = axis.index(bits[:2][::-1]), axis.index(bits[2:][::-1])
        expected.append(int(cells[r][c]))
    with patch.object(pair.sim.cv, 'gen_stimuli', return_value=vectors):
        signals = pair.sim.stimuli(item['header'], 0, len(vectors))
    require(signals.rows == vectors, 'Changed enumeration')
    ctrl = pair.read(base.CONTROL/'sealed.json')['tasks'][k]
    codes = base.pool_codes(k, item, ctrl['turns'])

    def count(outputs, error):
        require(not error, 'Execution failed')
        return sum(y['f'] == v for y, v in zip(outputs, expected, strict=True))

    for field in ('baseline', 'pool'):
        code = codes[ctrl['pool'].index(row[field])]
        require(base.digest(code) == row[field], 'Changed candidate')
        print(field, count(*pair.sim.verilog(code, signals)), 'of 16')
    partner = old.partners.partner(k, item, ctrl)
    print('Python', count(*pair.sim.python(partner.reference, signals)), 'of 16')


if __name__ == '__main__':
    check()
