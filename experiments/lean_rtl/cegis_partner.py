"""Replay the frozen Python partner of the native V+P winner. No new requests."""
from dataclasses import dataclass, replace

import select_base as base
from select_base import pair, require
import tri_vp


@dataclass(frozen=True)
class Partner:
    reference: str
    signal: pair.sim.Signals
    trace: tuple
    original: float

    def observe(self, witness):
        """Return the final outputs from this exact Python program on a new trace."""
        if self.signal.offset:
            rows = witness.get('rows')
        else:
            rows = [witness.get('inputs')]
        if (not isinstance(rows, list) or not rows or
                not all(tri_vp._known(row, self.signal.inputs) for row in rows)):
            return None
        # The reset prefix is already included in a sequential witness.
        signal = replace(self.signal, rows=rows, offset=0, tb='')
        outputs, error = pair.sim.python(self.reference, signal)
        if error or not outputs or not tri_vp._known(outputs[-1], self.signal.outputs):
            return None
        return outputs[-1]

    def agreement(self, code):
        """Use the old per-output denominator on the original round's exact stimuli."""
        native = base.compat.normalize(code, self.signal.top)
        if not native or self.trace[1]:
            return None
        sim_v = pair.sim.verilog(native, self.signal)
        if sim_v[1]:
            return None
        return pair.sim.compare(self.signal, sim_v, self.trace)['match_rate']


def _winner(history, codes):
    # Keep the original first-best tie rule, including the all-zero fallback.
    best, selected, fallback = -1., None, None
    for turn, row in enumerate(history):
        require(len(row['rates']) == pair.PAIRS and best < 1., 'Invalid paired history')
        index, rate = pair.rank([dict(match_rate=x) for x in row['rates']])
        require(row['picked'] == index, 'Paired round pick changed')
        if rate > best:
            best, selected = rate, [turn, index]
        if codes[turn * pair.PAIRS + index]:
            fallback = [turn, index]
    return selected or fallback, best


def partner(key, item, ctrl):
    root = base.CONTROL/'python'/key
    require(pair.read(base.CONTROL/'sealed.json')['tasks'][key] == ctrl
            and base.fingerprint(root) == ctrl['files'], 'Changed paired trajectory')
    codes = base.pool_codes(key, item, ctrl['turns'])
    choice = pair.read(root/'choice.json')
    require(list(map(base.digest, codes)) == ctrl['pool']
            and len(choice['history']) == ctrl['turns'], 'Changed native pool')
    turn, index = divmod(ctrl['native'], pair.PAIRS)
    selected, best = _winner(choice['history'], codes)
    require(selected == choice['selected'] == [turn, index] and best == choice['best']
            and choice['design'] == ctrl['pool'][ctrl['native']] == pair.sha(root/'Design.sv'),
            'Native paired winner changed')
    folder = root/f'turn_{turn}'
    answer = pair.read(folder/f'r{index}.json')
    prompt = answer['payload']['messages'][0]['content']
    seed = pair.SEED + pair.PAIRS * (pair.TURNS + turn) + index
    response = base.validate(answer, base.payload('P', prompt, seed))
    reference = pair.prompts.extract_python(response)
    checked = pair.read(folder/str(index)/'check.json')
    require(checked['reference'] == base.digest(reference)
            and checked['verilog'] == choice['design'], 'Wrong paired Python or RTL')
    signal = pair.sim.stimuli(item['header'], pair.SEED + turn)
    outcome = checked['outcome']
    rate = outcome['match_rate']
    require(len(signal.rows) - signal.offset == outcome['num_tests'] == pair.sim.NUM_TESTS
            and rate == choice['history'][turn]['rates'][index], 'Invalid paired rate')
    result = Partner(reference, signal, pair.sim.python(reference, signal), rate)
    require(result.agreement(codes[ctrl['native']]) == rate, 'Cannot reproduce paired rate')
    return result
