"""Frozen matched Python partner for every native V+P outcome, including abstentions."""
from dataclasses import dataclass
from hashlib import sha256

from cegis_partner import Partner, _winner
import select_base as base
from select_base import pair, require


@dataclass(frozen=True)
class Unavailable:
    """A failed baseline pair supplies neither a vote nor a regression target."""
    original = None

    def observe(self, witness):
        return None

    def agreement(self, code):
        return None


def _selection(ctrl, choice, codes):
    history = choice['history']
    require(len(history) == ctrl['turns'] and len(codes) == len(history) * pair.PAIRS
            and list(map(base.digest, codes)) == ctrl['pool'], 'Changed native pool')
    selected, best = _winner(history, codes)
    native = selected[0] * pair.PAIRS + selected[1] if selected else 0
    require(selected == choice['selected'] and best == choice['best']
            and ctrl['native'] == native and choice['design'] == ctrl['pool'][native],
            'Native paired selection changed')
    return selected


def _rate(outcome, row, index, native, reference):
    """A true zero can win the fallback. It is distinct from a failed check."""
    rate = outcome['match_rate']
    errors = [k for k in ('sv_error','py_error','meta_error') if outcome.get(k)]
    require(0 <= rate <= 1 and rate == row['rates'][index]
            and row['errors'][index] == next(iter(errors), None), 'Invalid paired outcome')
    if not native or not reference:
        require(errors == ['meta_error'] and rate == 0, 'Missing program with valid check')
        return None
    require(outcome['num_tests'] == pair.sim.NUM_TESTS and 'meta_error' not in errors,
            'Invalid paired stimulus count')
    if errors:
        require(rate == 0, 'Failed paired evaluation with nonzero rate')
        return None
    total, misses = outcome['total_checks'], outcome['mismatched']
    require(total > 0 and 0 <= misses <= total and rate == 1 - misses/total,
            'Incorrect paired comparison')
    return rate


def partner(key, item, ctrl):
    """Resolve the original winning pair. Only valid pairs are re-simulated."""
    root = base.CONTROL/'python'/key
    require(pair.read(base.CONTROL/'sealed.json')['tasks'][key] == ctrl
            and base.fingerprint(root) == ctrl['files'], 'Changed paired trajectory')
    codes = base.pool_codes(key, item, ctrl['turns'])
    choice = pair.read(root/'choice.json')
    selected = _selection(ctrl, choice, codes)
    design = root/'Design.sv'
    if selected is None:
        require(not design.exists() and choice['design'] is None, 'Unexpected native design')
        return Unavailable()
    turn, index = selected
    require(choice['design'] == pair.sha(design), 'Changed native design')
    folder = root/f'turn_{turn}'
    answer = pair.read(folder/f'r{index}.json')
    prompt = answer['payload']['messages'][0]['content']
    seed = pair.SEED + pair.PAIRS * (pair.TURNS + turn) + index
    response = base.validate(answer, base.payload('P', prompt, seed))
    reference = pair.prompts.extract_python(response)
    checked = pair.read(folder/str(index)/'check.json')
    # evaluate_pair hashes even an empty extracted program; the pool uses None.
    require(checked['reference'] == sha256(reference.encode()).hexdigest()
            and checked['verilog'] == choice['design'], 'Wrong paired Python or RTL')
    native = codes[ctrl['native']]
    rate = _rate(checked['outcome'], choice['history'][turn], index, native, reference)
    if rate is None:
        return Unavailable()
    signal = pair.sim.stimuli(item['header'], pair.SEED + turn)
    require(len(signal.rows) - signal.offset == pair.sim.NUM_TESTS
            and checked['outcome']['total_checks'] == pair.sim.NUM_TESTS * len(signal.outputs),
            'Changed paired stimulus dimensions')
    result = Partner(reference, signal, pair.sim.python(reference, signal), rate)
    require(result.agreement(native) == rate, 'Cannot reproduce paired rate')
    return result
